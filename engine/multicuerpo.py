# -*- coding: utf-8 -*-
"""
engine/multicuerpo.py

SIMULACIÓN MULTICUERPO PLANA CON CONTACTO REAL (lote 12). Sin Qt. Reemplaza, cuando se elige
«Integración temporal multicuerpo», al modelo reducido de `engine/dinamica_contacto.py` (deflexión
pequeña sobre la cinemática): aquí NO hay ninguna restricción cinemática entre cuerpos.

Cuerpos (cada uno con x, y, φ absolutos en el mundo):
  · Epi/Hipo «Fijo»     : piñón (entrada) y engranaje (salida), cada uno en su rodamiento elástico.
  · Epi/Hipo «Orbitar»  : engranaje FIJO, brazo (salida) en su rodamiento, piñón (entrada) apoyado en el brazo.
  · Trocoidal «Fijo»    : piñón (entrada) en su rodamiento, cremallera (salida) en una guía lineal elástica.
  · Trocoidal «Trasladar»: cremallera FIJA, carro (salida) en su guía, piñón (entrada) apoyado en el carro.
  · Planetario          : sol, brazo y anular (el bloqueado es fijo; los otros en su rodamiento) y N
                          planetas, cada uno apoyado en el brazo.
  · Rodillos            : cada rodillo es un cuerpo con giro propio ψ (inercia y fricción de pasador)
                          montado en su piñón/planeta. RODADURA: la fricción del contacto lo hace girar.

Fuerzas:
  contacto   F_n = max(0, k·δ + c·δ̇) con δ = −g la penetración REAL entre el rodillo y el perfil, detectada
             en la configuración real de los dos cuerpos con el detector exacto (`PerfilDentado`);
             fricción de Coulomb regularizada F_t = −μ·F_n·tanh(v_t / v_reg) con v_t el deslizamiento en el
             punto de contacto (incluye el giro del rodillo).
  pasador    T = −c_v·ω_rel − μ_p·r_p·|F|·tanh(ω_rel/ω_reg) entre el rodillo y su portador.
  apoyos     rodamientos: resorte isótropo k_b con amortiguamiento ζ; guías: rigidez en y y en giro.
  motor      Stepper: par electromagnético T = −T_d(ω)·sin(N_r·(θ − θ_cmd)) − c·(ω − ω_cmd), N_r = 50
             (1,8°/paso): pierde pasos por sí solo si el desfase supera un paso completo.
             AC / Custom: servo PID de posición sobre θ_cmd saturado por la curva T_d(ω).
  carga      par (o fuerza) prescrito en la salida o en la entrada, con la convención del estudio.

Integración: Newmark implícito (γ = 0.6, β = 0.3025) con Newton por paso. La detección exacta se hace en la
configuración predicha y el contacto se linealiza dentro del paso (normal y punto congelados); si al final
del paso la brecha real difiere de la linealizada, se repite el paso con la nueva linealización.
Unidades internas: mm, N, s, rad; masas N·s²/mm (kg/1000), inercias N·mm·s² (kg·mm²/1000).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

from engine import contacto_fisico as cf
from engine import math_utils as mu
from engine.accionamiento import STEPPER

GAMMA, BETA = 0.6, 0.3025
NR_STEPPER = 50                     # dientes de rotor de un stepper híbrido de 1,8°
DENS_7075 = 2.81e-6                 # kg/mm³
DENS_ACERO = 7.85e-6
E_ACERO, NU_ACERO = 206e3, 0.30     # MPa
E_7075, NU_7075 = 71.7e3, 0.33
C_ISO = 14.0                        # N/(mm·µm), rigidez de engrane por ancho, acero–acero (ISO 6336)
V_REG = 0.05                        # mm/s, regularización de la fricción de Coulomb
W_REG = 0.05                        # rad/s, ídem en el pasador
SINCRONIZADO, SATURADO = "Sincronizado", "Saturado"
MARGEN_REGISTRO = 0.5
DT_MIN, DT_MAX = 2.5e-4, 2e-3          # paso automático
PASADAS_DETECCION = 4              # refinamiento del punto más cercano (error de brecha < 1e-9 mm)
TOL_LINEAL_MM = 5e-4              # corrección sin re-detección (error de brecha ~ Δ²/2r < 1e-7 mm)
TRAZA = None
DEPURAR = None                      # callable(n, t, u, v, info, it, conv, D) para diagnóstico


def rigidez_estimada(largo_mm: float) -> float:
    """k (N/mm) por ISO 6336 escalada al par acero (rodillo) – 7075 (engranaje) y al ancho del rodillo."""
    er = 2 * E_ACERO * E_7075 / (E_ACERO + E_7075)
    return C_ISO * 1000.0 * max(largo_mm, 0.1) * er / E_ACERO


# ======================================================================
# Modelo
# ======================================================================
@dataclass
class Cuerpo:
    nombre: str
    componente: str
    rol: str                        # entrada | salida | fijo | libre
    m: float                        # N·s²/mm
    I: float                        # N·mm·s²
    apoyo: dict | None = None       # {"tipo": "rodamiento", "padre": idx | None, "local": (x, y)} | {"tipo": "guia"}
    lineal: bool = False            # la coordenada de salida es x (cremallera / carro)
    k: float = 0.0
    c: float = 0.0
    k_giro: float = 0.0             # guía: rigidez al giro
    c_giro: float = 0.0


@dataclass
class Juego:                        # rodillos de un piñón / planeta
    cuerpo: int
    lx: np.ndarray
    ly: np.ndarray
    r: float
    planeta: int
    J: float                        # inercia de giro de cada rodillo (N·mm·s²)
    m: float                        # masa de cada rodillo (N·s²/mm)


@dataclass
class Engrane:                      # perfil dentado montado en un cuerpo
    cuerpo: int
    perfil: cf.PerfilDentado
    nombre: str
    Zg: int
    juegos: list
    lineal: bool = False
    banda: tuple = (0.0, np.inf)    # radios (o y) donde puede haber contacto
    x_lim: tuple = (-np.inf, np.inf)


@dataclass
class Modelo:
    sistema: str
    cuerpos: list
    juegos: list
    engranes: list
    poses_ref: object               # θ° -> (nb, 3)
    i_entrada: int
    s_entrada: float                # θ = s·φ_entrada (+ cte)
    i_salida: int
    lineal_salida: bool
    hipotesis: list = field(default_factory=list)


def _disco(R, t, dens):
    m = dens * math.pi * R * R * t
    return m, 0.5 * m * R * R


def _poligono(x, y, t, dens):
    """(masa kg, J kg·mm² respecto al origen) de una placa plana de contorno (x, y)."""
    x = np.asarray(x, float); y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if x.size < 3:
        return 0.0, 0.0
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    c = x * y1 - x1 * y
    A = abs(np.sum(c)) / 2.0
    Iz = abs(np.sum(c * (x * x + x * x1 + x1 * x1 + y * y + y * y1 + y1 * y1)) / 12.0)
    return dens * A * t, dens * Iz * t


def construir_modelo(ad, esc) -> Modelo:
    """Cuerpos, rodillos y engranes del mecanismo del adaptador `ad` (engine.mecanismos_fisicos)."""
    din, ct = esc.dinamica, esc.contacto
    t = max(float(getattr(ct, "largo_rodillo_mm", 4.0)), 0.1)
    hip = [f"masas e inercias no indicadas: placa de 7075 de {t:g} mm (geometría del perfil) y rodillos de acero"]
    kb = float(getattr(din, "rigidez_apoyos_n_mm", 2e4))
    zeta = float(getattr(din, "zeta_apoyos", 0.05))
    cls = type(ad).__name__
    if cls == "AdaptadorPlanetario":
        mod = _modelo_planetario(ad, din, t)
    elif cls == "AdaptadorTrocoidal":
        mod = _modelo_trocoidal(ad, din, t)
    else:
        mod = _modelo_epihipo(ad, din, t)
    # rodillos: masa al portador, giro propio aparte
    for jg in mod.juegos:
        b = mod.cuerpos[jg.cuerpo]
        b.m += jg.m * len(jg.lx)
        b.I += jg.m * float(np.sum(jg.lx ** 2 + jg.ly ** 2))
    for b in mod.cuerpos:
        if b.rol == "fijo" or b.apoyo is None:
            continue
        b.k = kb
        b.c = 2.0 * zeta * math.sqrt(kb * max(b.m, 1e-12))
        if b.apoyo["tipo"] == "guia":
            L = float(b.apoyo.get("largo", 20.0))
            b.k_giro = kb * L * L / 8.0
            b.c_giro = 2.0 * zeta * math.sqrt(b.k_giro * max(b.I, 1e-12))
    mod.hipotesis = hip + [f"apoyos: rodamientos elásticos k = {kb:g} N/mm, ζ = {zeta:g}"] + mod.hipotesis
    return mod


def _rodillos(motor, lx, ly, cuerpo, planeta, t):
    r = float(motor.radio_rodillo)
    m = DENS_ACERO * math.pi * r * r * t
    return Juego(cuerpo, np.asarray(lx, float), np.asarray(ly, float), r, planeta, 0.5 * m * r * r / 1000.0, m / 1000.0)


def _banda(perfil):
    rr = np.hypot(perfil.ox, perfil.oy)
    return (float(rr.min()) - 2.5 * perfil.r, float(rr.max()) + 2.5 * perfil.r)


def _modelo_epihipo(ad, din, t):
    mo, res, alt = ad.motor, ad.res, ad.alterno
    prrp, r = float(mo.rodillo.prrp), float(mo.radio_rodillo)
    m_p, I_p = _disco(prrp + r, t, DENS_7075)
    m_g, I_g = _poligono(res.patron_x, res.patron_y, t, DENS_7075)
    if mo.contexto.perfil_interior:              # anular: corona exterior de 2 diámetros de rodillo
        rr = np.hypot(res.patron_x, res.patron_y)
        Ro, Ri = float(np.nanmax(rr)) + 4 * r, float(np.nanmin(rr))
        m_g = DENS_7075 * math.pi * (Ro * Ro - Ri * Ri) * t
        I_g = 0.5 * m_g * (Ro * Ro + Ri * Ri)
    I_in = din.inercia_entrada_kg_mm2 if din.inercia_entrada_kg_mm2 > 0 else I_p
    nom_g = ad.perfil.nombre
    if not alt:
        I_out = din.inercia_salida if din.inercia_salida > 0 else I_g
        cuerpos = [Cuerpo("Piñón", "Piñón", "entrada", m_p / 1000, I_in / 1000, {"tipo": "rodamiento", "padre": None}),
                   Cuerpo(nom_g, nom_g, "salida", m_g / 1000, I_out / 1000, {"tipo": "rodamiento", "padre": None})]
        i_pin, i_gear, i_out = 0, 1, 1
    else:
        cd = float(mo.distancia_centros_pinon)
        m_a = DENS_7075 * cd * 0.3 * cd * t
        I_a = m_a * cd * cd / 3.0
        I_out = din.inercia_salida if din.inercia_salida > 0 else I_a
        cuerpos = [Cuerpo(nom_g, nom_g, "fijo", m_g / 1000, I_g / 1000),
                   Cuerpo("Brazo", ad.salida, "salida", m_a / 1000, I_out / 1000, {"tipo": "rodamiento", "padre": None}),
                   Cuerpo("Piñón", "Piñón", "entrada", m_p / 1000, I_in / 1000,
                          {"tipo": "rodamiento", "padre": 1, "local": (cd, 0.0)})]
        i_pin, i_gear, i_out = 2, 0, 1

    def poses(th):
        e = ad._estado(th)
        P = np.zeros((len(cuerpos), 3))
        P[i_pin] = (e.centro_pinon[0], e.centro_pinon[1], e.angulo_pinon_rad)
        if alt:
            P[1] = (0.0, 0.0, e.angulo_relativo_generatriz_rad)
        else:
            P[i_gear] = (0.0, 0.0, e.angulo_patron_rad)
        return P
    P0 = poses(0.0)
    if alt:                                  # punto de apoyo del piñón en el marco del brazo
        a = P0[1, 2]
        cuerpos[2].apoyo["local"] = tuple(mu.rotar(P0[2, 0], P0[2, 1], -a))
    jg = [_rodillos(mo, ad.lx, ad.ly, i_pin, 0, t)]
    eng = [Engrane(i_gear, ad.perfil, nom_g, int(mo.parametros.numero_dientes), [0], banda=_banda(ad.perfil))]
    return Modelo(ad.nombre_sistema, cuerpos, jg, eng, poses, i_pin, 1.0, i_out, False)


def _modelo_trocoidal(ad, din, t):
    mo, alt = ad.motor, ad.alterno
    prrp, r, L = float(mo.rodillo.prrp), float(mo.radio_rodillo), float(ad.L)
    m_p, I_p = _disco(prrp + r, t, DENS_7075)
    h = 4.0 * r + 2.0
    m_r = DENS_7075 * L * h * t
    I_r = m_r * (L * L + h * h) / 12.0
    I_in = din.inercia_entrada_kg_mm2 if din.inercia_entrada_kg_mm2 > 0 else I_p
    if not alt:
        m_out = din.inercia_salida if din.inercia_salida > 0 else m_r
        cuerpos = [Cuerpo("Piñón", "Piñón", "entrada", m_p / 1000, I_in / 1000, {"tipo": "rodamiento", "padre": None}),
                   Cuerpo("Cremallera", "Cremallera", "salida", m_out / 1000, I_r / 1000, {"tipo": "guia", "largo": L},
                          lineal=True)]
        i_pin, i_rack, i_out = 0, 1, 1
    else:
        m_c = din.inercia_salida if din.inercia_salida > 0 else m_p
        cuerpos = [Cuerpo("Cremallera", "Cremallera", "fijo", m_r / 1000, I_r / 1000),
                   Cuerpo("Carro", ad.salida, "salida", m_c / 1000, I_p / 1000, {"tipo": "guia", "largo": 4 * prrp},
                          lineal=True),
                   Cuerpo("Piñón", "Piñón", "entrada", m_p / 1000, I_in / 1000,
                          {"tipo": "rodamiento", "padre": 1, "local": (0.0, 0.0)})]
        i_pin, i_rack, i_out = 2, 0, 1

    def poses(th):
        e = ad._estado(th)
        P = np.zeros((len(cuerpos), 3))
        P[i_pin] = (e.centro_pinon[0], e.centro_pinon[1], e.angulo_pinon_rad)
        if alt:
            P[1] = (e.centro_pinon[0], e.centro_pinon[1], 0.0)
        else:
            P[i_rack] = (e.traslacion_patron[0], 0.0, 0.0)
        return P
    jg = [_rodillos(mo, ad.lx, ad.ly, i_pin, 0, t)]
    oy = ad.perfil.oy
    eng = [Engrane(i_rack, ad.perfil, "Cremallera", 0, [0], lineal=True,
                   banda=(float(np.min(oy)) - 2.5 * r, float(np.max(oy)) + 2.5 * r),
                   x_lim=(-ad.perfil.paso, L + ad.perfil.paso))]
    return Modelo("Trocoidal", cuerpos, jg, eng, poses, i_pin, -1.0, i_out, True,
                  [f"cremallera: barra de {L:g} × {h:g} mm en guía lineal (libre en x)"])


def _modelo_planetario(ad, din, t):
    from config.data_structures import Componente
    e = ad.e
    r = float(e.sol.radio_rodillo)
    rol = {}
    for c in (Componente.SOL, Componente.BRAZO, Componente.ANULAR):
        rol[c] = "entrada" if c == ad.c_entrada else "fijo" if c == ad.c_bloq else "salida"
    m_s, I_s = _poligono(e.res_sol.patron_x, e.res_sol.patron_y, t, DENS_7075)
    ra = np.hypot(e.res_anular.patron_x, e.res_anular.patron_y)
    Ro, Ri = float(np.nanmax(ra)) + 4 * r, float(np.nanmin(ra))
    m_a = DENS_7075 * math.pi * (Ro * Ro - Ri * Ri) * t
    I_a = 0.5 * m_a * (Ro * Ro + Ri * Ri)
    m_c, I_c = _disco(e.cd, t, DENS_7075)
    m_c, I_c = 0.5 * m_c, 0.5 * I_c                     # brazo aligerado (mitad del disco)
    m_p, I_p = _disco(e.prrp + r, t, DENS_7075)
    base = {Componente.SOL: (m_s, I_s), Componente.BRAZO: (m_c, I_c), Componente.ANULAR: (m_a, I_a)}
    cuerpos = []
    for c in (Componente.SOL, Componente.BRAZO, Componente.ANULAR):
        m_, I_ = base[c]
        if rol[c] == "entrada" and din.inercia_entrada_kg_mm2 > 0:
            I_ = din.inercia_entrada_kg_mm2
        if rol[c] == "salida" and din.inercia_salida > 0:
            I_ = din.inercia_salida
        ap = None if rol[c] == "fijo" else {"tipo": "rodamiento", "padre": None}
        cuerpos.append(Cuerpo(c.value, c.value, rol[c], m_ / 1000, I_ / 1000, ap))
    I_pl = din.inercia_planeta_kg_mm2 if din.inercia_planeta_kg_mm2 > 0 else I_p
    for i in range(e.N):
        cuerpos.append(Cuerpo(f"Planeta {i + 1}", f"Planeta {i + 1}", "libre", m_p / 1000, I_pl / 1000,
                              {"tipo": "rodamiento", "padre": 1, "local": (0.0, 0.0)}))

    def poses(th):
        s = e.estado(math.radians(th))
        P = np.zeros((3 + e.N, 3))
        P[0, 2], P[1, 2], P[2, 2] = s.fi_sol, s.fi_brazo, s.fi_anular
        P[3:, 0], P[3:, 1], P[3:, 2] = s.centros[:, 0], s.centros[:, 1], s.psi
        return P
    P0 = poses(0.0)
    for i in range(e.N):
        cuerpos[3 + i].apoyo["local"] = tuple(mu.rotar(P0[3 + i, 0], P0[3 + i, 1], -P0[1, 2]))
    lx, ly = np.asarray(e.res_sol.pinon_centros_x), np.asarray(e.res_sol.pinon_centros_y)
    jg = [_rodillos(e.sol, lx, ly, 3 + i, i, t) for i in range(e.N)]
    idx = {Componente.SOL: 0, Componente.BRAZO: 1, Componente.ANULAR: 2}
    eng = [Engrane(0, ad.p_sol, "Sol", e.Zs, list(range(e.N)), banda=_banda(ad.p_sol)),
           Engrane(2, ad.p_anu, "Anular", e.Za, list(range(e.N)), banda=_banda(ad.p_anu))]
    return Modelo("Planetario", cuerpos, jg, eng, poses, idx[ad.c_entrada], 1.0, idx[ad.c_salida], False,
                  ["brazo: medio disco de radio cd; planetas apoyados en el brazo"])


# ======================================================================
# Ensamblaje de fuerzas
# ======================================================================
class Sistema:
    """Grados de libertad, masas y fuerzas del modelo."""

    def __init__(self, mod: Modelo, esc):
        self.mod = mod
        ct, din = esc.contacto, esc.dinamica
        nb = len(mod.cuerpos)
        self.nb = nb
        self.idx = -np.ones((nb, 3), int)
        M = []
        n = 0
        for i, b in enumerate(mod.cuerpos):
            if b.rol == "fijo":
                continue
            libres = (0, 1, 2)
            for j in libres:
                self.idx[i, j] = n
                M.append(b.m if j < 2 else b.I)
                n += 1
        self.n_cuerpo = n
        # rodillos
        self.rod_juego, self.rod_k, self.rod_dof = [], [], []
        for jj, jg in enumerate(mod.juegos):
            for k in range(len(jg.lx)):
                self.rod_juego.append(jj); self.rod_k.append(k); self.rod_dof.append(n)
                M.append(jg.J)
                n += 1
        self.rod_juego = np.asarray(self.rod_juego, int)
        self.rod_k = np.asarray(self.rod_k, int)
        self.rod_dof = np.asarray(self.rod_dof, int)
        self.n = n
        self.M = np.asarray(M, float)
        self.k = float(ct.rigidez_n_mm)
        self.c_n = float(max(0.0, ct.amortiguamiento_n_s_mm))
        fr = bool(getattr(ct, "friccion", True))
        self.mu = float(getattr(ct, "mu_contacto", 0.05)) if fr else 0.0
        self.mu_p = float(getattr(ct, "mu_pasador", 0.003)) if fr else 0.0
        d_p = float(getattr(ct, "diametro_pasador_mm", 0.0))
        r0 = mod.juegos[0].r if mod.juegos else 1.0
        self.r_p = 0.5 * (d_p if d_p > 0 else r0)          # radio del pasador (0 = medio radio de rodillo)
        self.c_v = 1e-7
        self.P_fija = None
        # dueño de cada rodillo: dof de giro del portador
        self.rod_owner = np.array([mod.juegos[j].cuerpo for j in self.rod_juego], int)
        self.rod_owner_phi = self.idx[self.rod_owner, 2] if len(self.rod_owner) else np.zeros(0, int)

    # -- poses ---------------------------------------------------------------------------------------
    def poses(self, u):
        P = self.P_fija.copy()
        m = self.idx >= 0
        P[m] = u[self.idx[m]]
        return P

    def estado_de_poses(self, P, V=None):
        u = np.zeros(self.n)
        m = self.idx >= 0
        u[self.idx[m]] = P[m]
        if V is None:
            return u
        v = np.zeros(self.n)
        v[self.idx[m]] = V[m]
        return u, v

    def centros_rodillos(self, P):
        """(nr, 2) centros de todos los rodillos en el mundo."""
        out = []
        for jg in self.mod.juegos:
            x, y, f = P[jg.cuerpo]
            c, s = math.cos(f), math.sin(f)
            out.append(np.column_stack((x + c * jg.lx - s * jg.ly, y + s * jg.lx + c * jg.ly)))
        return np.vstack(out) if out else np.zeros((0, 2))

    def _jac_punto(self, b, wx, wy, P):
        """(nc, 2, n) jacobiano de puntos del cuerpo b en el mundo (linealizado)."""
        nc = np.size(wx)
        J = np.zeros((nc, 2, self.n))
        ix, iy, ip = self.idx[b]
        if ix >= 0:
            J[:, 0, ix] = 1.0
            J[:, 1, iy] = 1.0
            J[:, 0, ip] = -(wy - P[b, 1])
            J[:, 1, ip] = wx - P[b, 0]
        return J

    # -- detección -----------------------------------------------------------------------------------
    def detectar(self, P):
        """Contactos candidatos en la configuración P (exactos). Devuelve dict de arrays o None."""
        C = self.centros_rodillos(P)
        filas = []
        base = 0
        offs = np.cumsum([0] + [len(j.lx) for j in self.mod.juegos])
        for ie, eg in enumerate(self.mod.engranes):
            bx, by, bf = P[eg.cuerpo]
            ids = np.concatenate([np.arange(offs[j], offs[j + 1]) for j in eg.juegos])
            wx, wy = C[ids, 0], C[ids, 1]
            lx, ly = mu.rotar(wx - bx, wy - by, -bf)
            lx, ly = np.asarray(lx, float), np.asarray(ly, float)
            if eg.lineal:
                sel = (ly >= eg.banda[0]) & (ly <= eg.banda[1]) & (lx >= eg.x_lim[0]) & (lx <= eg.x_lim[1])
            else:
                rr = np.hypot(lx, ly)
                sel = (rr >= eg.banda[0]) & (rr <= eg.banda[1])
            if not np.any(sel):
                continue
            ids, lx, ly, wx, wy = ids[sel], lx[sel], ly[sel], wx[sel], wy[sel]
            d = eg.perfil.consultar(lx, ly, PASADAS_DETECCION)
            keep = d["gap"] < MARGEN_REGISTRO * eg.perfil.r
            if eg.lineal:
                xd = d["diente"] * eg.perfil.paso
                keep &= (xd >= -eg.perfil.paso) & (xd <= eg.x_lim[1])
            if not np.any(keep):
                continue
            k = keep
            px, py = mu.rotar(d["px"][k], d["py"][k], bf)
            nx, ny = mu.rotar(d["nx"][k], d["ny"][k], bf)
            filas.append(dict(eng=np.full(int(k.sum()), ie), rod=ids[k], gap=d["gap"][k],
                              px=np.asarray(px, float) + bx, py=np.asarray(py, float) + by,
                              nx=np.asarray(nx, float), ny=np.asarray(ny, float), cx=wx[k], cy=wy[k],
                              diente=d["diente"][k]))
        if not filas:
            return None
        D = {kk: np.concatenate([f[kk] for f in filas]) for kk in filas[0]}
        return self._filas_jacobiano(D, P)

    def _filas_jacobiano(self, D, P):
        nc = len(D["gap"])
        Gn = np.zeros((nc, self.n))
        Gt = np.zeros((nc, self.n))
        tx, ty = -D["ny"], D["nx"]
        for ie, eg in enumerate(self.mod.engranes):
            m = D["eng"] == ie
            if not np.any(m):
                continue
            Jg = self._jac_punto(eg.cuerpo, D["px"][m], D["py"][m], P)
            Gn[m] -= D["nx"][m, None] * Jg[:, 0] + D["ny"][m, None] * Jg[:, 1]
            Gt[m] -= tx[m, None] * Jg[:, 0] + ty[m, None] * Jg[:, 1]
        for jj, jg in enumerate(self.mod.juegos):
            m = self.rod_juego[D["rod"]] == jj
            if not np.any(m):
                continue
            Jc = self._jac_punto(jg.cuerpo, D["cx"][m], D["cy"][m], P)
            Gn[m] += D["nx"][m, None] * Jc[:, 0] + D["ny"][m, None] * Jc[:, 1]
            Gt[m] += tx[m, None] * Jc[:, 0] + ty[m, None] * Jc[:, 1]
        r = np.array([self.mod.juegos[j].r for j in self.rod_juego[D["rod"]]])
        Gt[np.arange(nc), self.rod_dof[D["rod"]]] -= r
        D["Gn"], D["Gt"], D["tx"], D["ty"], D["r"] = Gn, Gt, tx, ty, r
        return D

    # -- fuerzas -------------------------------------------------------------------------------------
    def fuerzas(self, u, v, D, u_lin, extra, cH=0.0, tol_cierre=None, H_apoyos=None):
        """(f, H, info): f fuerzas generalizadas (sin inercia) y H = K + cH·C (rigidez + cH·amortiguamiento
        tangentes). Con `H_apoyos` (precalculada en el paso) no se recalcula la tangente de los apoyos."""
        n = self.n
        f = np.zeros(n)
        H = np.zeros((n, n))
        info = {}
        Fn = Ft = None
        if D is not None:
            Gn, Gt = D["Gn"], D["Gt"]
            gap = D["gap"] + Gn @ (u - u_lin)
            gdot = Gn @ v
            fe = self.k * (-gap) + self.c_n * (-gdot)
            act = (gap < 0) & (fe > 0)
            Fn = np.where(act, fe, 0.0)
            f += Gn.T @ Fn
            Ga = Gn[act] if tol_cierre is None else Gn[act | (gap < tol_cierre)]
            H += (self.k + cH * self.c_n) * (Ga.T @ Ga)
            Ft = np.zeros_like(Fn)
            if self.mu > 0 and np.any(act):
                vs = Gt @ v
                x_ = vs / V_REG
                th = np.tanh(x_)
                Ft = -self.mu * Fn * th
                f += Gt.T @ Ft
                # amortiguamiento SECANTE de la fricción (siempre positivo): Newton robusto con fricción saturada
                grande = np.abs(x_) > 1e-6
                sec = np.where(grande, th / np.where(grande, x_, 1.0), 1.0)
                w = cH * self.mu * Fn * sec / V_REG
                H += (Gt * w[:, None]).T @ Gt
                # dependencia de F_t con F_n (tangente consistente, no simétrica)
                cf_ = np.where(act, self.mu * th * (self.k + cH * self.c_n), 0.0)
                H -= (Gt * cf_[:, None]).T @ Gn
            info.update(gap=gap, Fn=Fn, Ft=Ft, act=act)
        # pasadores
        nr = len(self.rod_dof)
        if nr:
            Fpin = np.zeros(nr)
            if Fn is not None:
                np.add.at(Fpin, D["rod"], np.hypot(Fn, Ft))
            wo = self.rod_owner_phi >= 0
            wrel = v[self.rod_dof] - np.where(wo, v[np.maximum(self.rod_owner_phi, 0)], 0.0)
            th = np.tanh(wrel / W_REG)
            T = -self.c_v * wrel - self.mu_p * self.r_p * Fpin * th
            cc = cH * (self.c_v + self.mu_p * self.r_p * Fpin * (1 - th * th) / W_REG)
            f[self.rod_dof] += T
            H[self.rod_dof, self.rod_dof] += cc
            if np.any(wo):
                o, r_ = self.rod_owner_phi[wo], self.rod_dof[wo]
                np.add.at(f, o, -T[wo])
                np.add.at(H, (o, o), cc[wo])
                np.add.at(H, (r_, o), -cc[wo])
                np.add.at(H, (o, r_), -cc[wo])
        # apoyos
        P = self.poses(u)
        Hs = np.zeros((n, n)) if H_apoyos is None else None
        for i, b in enumerate(self.mod.cuerpos):
            if b.apoyo is None or b.rol == "fijo":
                continue
            ix, iy, ip = self.idx[i]
            if b.apoyo["tipo"] == "guia":
                y0, f0 = self.P_ref0[i, 1], self.P_ref0[i, 2]
                for d, e, kk, cc_ in ((iy, u[iy] - y0, b.k, b.c), (ip, u[ip] - f0, b.k_giro, b.c_giro)):
                    f[d] -= kk * e + cc_ * v[d]
                    if Hs is not None:
                        Hs[d, d] += kk + cH * cc_
                continue
            pa = b.apoyo.get("padre")
            if pa is None:
                ax, ay = self.P_ref0[i, 0], self.P_ref0[i, 1]
                Fx = b.k * (u[ix] - ax) + b.c * v[ix]
                Fy = b.k * (u[iy] - ay) + b.c * v[iy]
                f[ix] -= Fx; f[iy] -= Fy
                if Hs is not None:
                    Hs[ix, ix] += b.k + cH * b.c; Hs[iy, iy] += b.k + cH * b.c
                continue
            lx, ly = b.apoyo["local"]
            px_, py_, pf = P[pa]
            c_, s_ = math.cos(pf), math.sin(pf)
            dx, dy = c_ * lx - s_ * ly, s_ * lx + c_ * ly
            jx, jy, jp = self.idx[pa]
            G = np.zeros((2, n))
            G[0, ix], G[1, iy] = 1.0, 1.0
            if jx >= 0:
                G[0, jx] -= 1.0; G[1, jy] -= 1.0
                G[0, jp] += dy; G[1, jp] -= dx
            e = np.array([u[ix] - px_ - dx, u[iy] - py_ - dy])
            Fs = b.k * e + b.c * (G @ v)
            f -= G.T @ Fs
            if Hs is not None:
                Hs += (b.k + cH * b.c) * (G.T @ G)
        H += Hs if Hs is not None else H_apoyos
        info["H_apoyos"] = Hs if Hs is not None else H_apoyos
        # motor y carga (constantes en el paso salvo su rigidez)
        mo = extra.get("motor")
        if mo is not None:
            d = self.idx[self.mod.i_entrada, 2]
            s = self.mod.s_entrada
            th = s * u[d] + extra["th_off"]
            w = s * v[d]
            T, dTdth, dTdw = mo(th, w)
            f[d] += s * T
            H[d, d] -= s * s * (dTdth + cH * dTdw)
            info["Tm"] = T
        for d, val in extra.get("cargas", ()):
            f[d] += val
        return f, H, info


# ======================================================================
# Accionamiento
# ======================================================================
class Accionamiento:
    def __init__(self, motor, par_disp, J_eq, carga_ref):
        T0, _ = par_disp(0.0)
        self.ideal = T0 is None or T0 <= 0          # sin datos de motor: servo ideal sin límite de par (hipótesis)
        self.stepper = motor.tipo == STEPPER and not self.ideal
        self.par_disp = par_disp
        self.J_eq = max(J_eq, 1e-9)
        wb = 2 * math.pi * 40.0                      # ancho de banda del servo
        self.Kp = self.J_eq * wb * wb
        self.Kd = 2 * 0.9 * self.J_eq * wb
        self.Ki = self.Kp * wb / 10.0
        self.integ = 0.0
        self.Td = 0.0
        self.cmd = (0.0, 0.0, 0.0)
        self.saturado = False
        self.causa = ""
        self.pasos_perdidos = 0

    def preparar(self, th_c, w_c, a_c, w_real):
        if self.ideal:
            self.Td, self.causa, self.cmd = math.inf, "", (th_c, w_c, a_c)
            return
        Td, causa = self.par_disp(abs(math.degrees(w_real)) / 6.0)
        self.Td = 0.0 if Td is None else Td * 1000.0
        self.causa = causa if Td is None else ""
        self.cmd = (th_c, w_c, a_c)

    def __call__(self, th, w):
        th_c, w_c, a_c = self.cmd
        if self.stepper:
            e = th - th_c
            Kst = self.Td * NR_STEPPER
            c = 2 * 0.15 * math.sqrt(max(Kst, 1e-12) * self.J_eq)
            T = -self.Td * math.sin(NR_STEPPER * e) - c * (w - w_c)
            fase = NR_STEPPER * e
            fw = (fase + math.pi) % (2 * math.pi) - math.pi          # fase eléctrica envuelta
            self.saturado = abs(fw) > math.pi / 2 or abs(w - w_c) > max(0.25 * abs(w_c), 0.5)
            self.pasos_perdidos = int(round((fase - fw) / (2 * math.pi))) * 4        # 4 pasos por periodo
            return T, -self.Td * NR_STEPPER * math.cos(NR_STEPPER * e), -c
        e, ed = th_c - th, w_c - w
        T = self.J_eq * a_c + self.Kp * e + self.Kd * ed + self.Ki * self.integ
        if abs(T) > self.Td:
            self.saturado = True
            return math.copysign(self.Td, T), 0.0, 0.0
        self.saturado = False
        return T, -self.Kp, -self.Kd

    def avanzar(self, th, dt):
        if not self.stepper and not self.saturado:
            self.integ += (self.cmd[0] - th) * dt


# ======================================================================
# Integración
# ======================================================================
def simular(ad, lt, esc, sistema="", huella="", progreso=None, cancelado=None):
    from engine.estudio_fisico import Cancelado, ResultadoEstudio, _eventos     # noqa: dependencia circular
    t_inicio = time.perf_counter()
    ct, sol, din, mot = esc.contacto, esc.solucionador, esc.dinamica, esc.motor
    if ct.rigidez_n_mm <= 0:
        ct = type(ct)(**{**ct.__dict__})
        ct.rigidez_n_mm = rigidez_estimada(getattr(ct, "largo_rodillo_mm", 4.0))
        esc = type(esc)(esc.nombre, esc.motor, esc.carga, ct, esc.solucionador, esc.dinamica)
        k_auto = True
    else:
        k_auto = False
    if ct.modelo != cf.MODELO_PENALIZACION:
        raise ValueError("La simulación multicuerpo usa contacto elástico: elija «Penalización elástica unilateral».")
    mod = construir_modelo(ad, esc)
    S = Sistema(mod, esc)
    carga_f = esc.carga.compilada()
    en_entrada = esc.carga.componente == "entrada"
    lin = mod.lineal_salida
    par_disp = mot.funcion_par()

    th0 = float(np.interp(lt.t_ini, lt.t, lt.pos))
    P0 = mod.poses_ref(th0)
    S.P_fija = P0.copy()
    S.P_ref0 = P0.copy()
    h = 1e-3
    dP = (mod.poses_ref(th0 + h) - mod.poses_ref(th0 - h)) / math.radians(2 * h)    # d pose / dθ (rad)
    w0 = math.radians(float(np.interp(lt.t_ini, lt.t, lt.vel)))
    u, v = S.estado_de_poses(P0, dP * w0)
    for jg_i, d in enumerate(S.rod_dof):                     # rodillos: sin giro relativo al inicio
        o = S.rod_owner_phi[jg_i]
        if o >= 0:
            u[d], v[d] = u[o], v[o]
    a = np.zeros(S.n)
    d_in = S.idx[mod.i_entrada, 2]
    d_out = S.idx[mod.i_salida, 0 if lin else 2]
    th_off = math.radians(th0) - mod.s_entrada * u[d_in]
    # inercia equivalente vista por el motor (para el servo)
    R = dP[:, :]
    J_eq = 0.0
    for i, b in enumerate(mod.cuerpos):
        if b.rol != "fijo":
            J_eq += b.m * (R[i, 0] ** 2 + R[i, 1] ** 2) + b.I * R[i, 2] ** 2
    acc = Accionamiento(mot, par_disp, J_eq, None)

    dur = lt.t_fin - lt.t_ini
    if din.paso_ms > 0:
        dt = din.paso_ms / 1000.0
    else:                                   # automático: ~10 pasos por periodo del lazo motor–rotor
        Td0, _ = par_disp(0.0)
        if acc.stepper and Td0:
            w_m = math.sqrt(Td0 * 1000.0 * NR_STEPPER / max(J_eq, 1e-12))
        else:
            w_m = 2 * math.pi * 40.0
        dt = min(DT_MAX, max(DT_MIN, 2 * math.pi / w_m / 8.0), dur / 400.0)
    n_pasos = int(min(400_000, max(10, math.ceil(dur / dt))))
    dt = dur / n_pasos
    n_cuadros = int(max(2, min(din.cuadros, n_pasos + 1)))
    t_cuadros = np.linspace(lt.t_ini, lt.t_fin, n_cuadros)
    Fesc = max(1.0, S.k * 1e-3)
    tol_f = max(sol.tol_equilibrio_n, 1e-9) * Fesc

    def ref(tt):
        return (math.radians(float(np.interp(tt, lt.t, lt.pos))), math.radians(float(np.interp(tt, lt.t, lt.vel))),
                math.radians(float(np.interp(tt, lt.t, lt.acc))))

    def salida_abs(uu):
        if lin:
            return float(uu[d_out])
        return math.degrees(float(uu[d_out]))

    sal0 = ad.salida_desde_entrada(th0) - salida_abs(u)

    def carga(tt, uu, vv):
        th_deg = math.degrees(mod.s_entrada * uu[d_in] + th_off)
        w_deg = math.degrees(mod.s_entrada * vv[d_in])
        sal = sal0 + salida_abs(uu)
        vs = float(vv[d_out]) if lin else math.degrees(float(vv[d_out]))
        x = {"t": tt, "theta": th_deg if en_entrada else sal, "omega": w_deg if en_entrada else vs}[esc.carga.dependencia]
        return carga_f(x), x

    def cargas_gen(T):
        if not np.isfinite(T):
            return ()
        if en_entrada:
            return ((d_in, -mod.s_entrada * T * 1000.0),)
        return ((d_out, -(T if lin else T * 1000.0)),)

    # ---- equilibrio inicial (estático) ----
    th_c, w_c, a_c = ref(lt.t_ini)
    acc.preparar(th_c, w_c, a_c, v[d_in] * mod.s_entrada)
    T0, x0 = carga(lt.t_ini, u, v)
    extra = {"motor": acc, "th_off": th_off, "cargas": cargas_gen(T0)}
    reg = 1e-6 * np.maximum(S.M, 1e-12) / (dt * dt)
    escala_dof = np.ones(S.n_cuerpo)                  # giros -> mm en el radio del cuerpo
    for i, b in enumerate(mod.cuerpos):
        if S.idx[i, 2] >= 0:
            escala_dof[S.idx[i, 2]] = math.sqrt(b.I / max(b.m, 1e-12))
    for it in range(40):
        D = S.detectar(S.poses(u))
        f, K, info = S.fuerzas(u, np.zeros(S.n), D, u, extra, 0.0, tol_cierre=max(ct.tolerancia_brecha_mm, 1e-4))
        if np.max(np.abs(f), initial=0.0) < tol_f:
            break
        du = np.linalg.solve(K + np.diag(reg), f)
        lim = 0.01 * (mod.juegos[0].r if mod.juegos else 1.0)        # paso máximo (mm o rad·mm)
        mx = np.max(np.abs(du[:S.n_cuerpo]) * escala_dof, initial=0.0)
        if mx > lim:
            du *= lim / mx
        u = u + du
    vcero = v.copy()

    cuadros = []
    eventos_motor = []
    j_cuadro = 0
    detenido = ""
    regimen = SINCRONIZADO
    Tm = float(info.get("Tm", float("nan")))

    def guardar(tc, uu, vv, D, info, estado, it_):
        P = S.poses(uu)
        cuadros.append(dict(t=tc, u=uu.copy(), v=vv.copy(), P=P, D=D, info=info, Tm=Tm / 1000.0,
                            regimen=regimen, estado=estado, it=it_, carga=Tcur, x=xcur,
                            th_ref=ref(tc)[0], Td=acc.Td / 1000.0))

    Tcur, xcur = T0, x0
    D = S.detectar(S.poses(u))
    f, _H, info = S.fuerzas(u, v, D, u, extra)
    guardar(lt.t_ini, u, v, D, info, cf.DETERMINADO, 0)
    j_cuadro = 1
    redetecciones = 0
    cH = GAMMA / (BETA * dt)
    Mdt = S.M / (BETA * dt * dt)
    diag = np.diag_indices(S.n)
    for n in range(1, n_pasos + 1):
        if cancelado is not None and cancelado():
            raise Cancelado()
        tt = lt.t_ini + n * dt
        th_c, w_c, a_c = ref(tt)
        acc.preparar(th_c, w_c, a_c, v[d_in] * mod.s_entrada)
        Tcur, xcur = carga(tt, u, v)
        if not np.isfinite(Tcur):
            detenido = f"t = {tt:.6g} s: carga prescrita no definida en esa abscisa (dominio)"
            break
        extra["cargas"] = cargas_gen(Tcur)
        up = u + dt * v + dt * dt * (0.5 - BETA) * a
        vp = v + dt * (1 - GAMMA) * a
        u_lin = up
        D = S.detectar(S.poses(up))
        un = up.copy()
        conv = False
        it_ = 0
        lam, r_prev, du = 1.0, np.inf, np.zeros(S.n)
        H_ap = None
        for pasada in range(3):
            for it_ in range(1, sol.max_iteraciones + 1):
                an = (un - up) / (BETA * dt * dt)
                vn = vp + dt * GAMMA * an
                f, H, info = S.fuerzas(un, vn, D, u_lin, extra, cH, H_apoyos=H_ap)
                H_ap = info["H_apoyos"]
                res = S.M * an - f
                rn = float(np.max(np.abs(res)))
                if it_ > 1 and rn > r_prev and lam > 0.03:       # búsqueda lineal hacia atrás
                    lam *= 0.5
                    du = du * 0.5
                    un = un - du
                    continue
                lam, r_prev = 1.0, rn
                if TRAZA is not None:
                    TRAZA(tt, it_, res, un, info)
                if np.max(np.abs(res)) <= tol_f:
                    conv = True
                    break
                H[diag] += Mdt
                try:
                    du = np.linalg.solve(H, -res)
                except np.linalg.LinAlgError:
                    du = np.linalg.lstsq(H, -res, rcond=None)[0]
                un = un + du
                if np.max(np.abs(du)) < 1e-11:
                    conv = True
                    break
            # verificación de la linealización del contacto (brecha exacta vs linealizada): solo si la
            # corrección de Newton respecto a la configuración predicha no es despreciable
            corr = float(np.max(np.abs(un - u_lin)[:S.n_cuerpo] * escala_dof, initial=0.0))
            if corr < TOL_LINEAL_MM:
                break
            D2 = S.detectar(S.poses(un))
            if _linealizacion_ok(D, info.get("gap"), D2):
                break
            D, u_lin = D2, un.copy()
            redetecciones += 1
        an = (un - up) / (BETA * dt * dt)
        vn = vp + dt * GAMMA * an
        if DEPURAR is not None:
            DEPURAR(n, tt, un, vn, info, it_, conv, D)
        u, v, a = un, vn, an
        acc.avanzar(mod.s_entrada * u[d_in] + th_off, dt)
        Tm = float(info.get("Tm", float("nan")))
        nuevo = SATURADO if acc.saturado else SINCRONIZADO
        if nuevo != regimen:
            if nuevo == SATURADO:
                eventos_motor.append((tt, ad.nombre_sistema, "Pérdida de sincronismo",
                                      ("desfase > 1/4 de diente de rotor (paso)" if acc.stepper else
                                       f"par requerido > disponible {acc.Td / 1000:.4g} N·m")))
            else:
                eventos_motor.append((tt, ad.nombre_sistema, "Re-enganche",
                                      f"desfase {math.degrees(mod.s_entrada * u[d_in] + th_off - th_c):.4g}° "
                                      "respecto al perfil" + (f" ({acc.pasos_perdidos} pasos perdidos)"
                                                              if acc.stepper else "")))
            regimen = nuevo
        if not conv and sol.parar_no_convergencia:
            detenido = f"t = {tt:.6g} s: sin convergencia del paso de integración"
            break
        if not np.all(np.isfinite(u)):
            detenido = f"t = {tt:.6g} s: estado no finito (inestabilidad numérica; reduzca el paso)"
            break
        while j_cuadro < n_cuadros and t_cuadros[j_cuadro] <= tt + 1e-12:
            guardar(t_cuadros[j_cuadro], u, v, D, info,
                    cf.DETERMINADO if conv else cf.NO_CONVERGIDO, it_)
            j_cuadro += 1
        if progreso is not None and n % 200 == 0:
            progreso(int(100 * n / n_pasos), 100)

    r = _resultado(ad, mod, S, cuadros, lt, esc, sistema, huella, lin, d_in, d_out, th_off, sal0,
                   par_disp, mot)
    r.eventos = _eventos(r, ad, esc) + eventos_motor
    if detenido:
        r.eventos.append((r.t[-1] if r.t else 0.0, ad.nombre_sistema, "Integración detenida", detenido))
    r.eventos.sort(key=lambda e: e[0])
    hip = list(mod.hipotesis)
    if k_auto:
        hip.insert(0, f"rigidez de contacto no indicada: estimada {ct.rigidez_n_mm:.4g} N/mm (ISO 6336, acero–7075, "
                      f"ancho = largo del rodillo)")
    hip += [f"contacto: penalización k = {ct.rigidez_n_mm:.4g} N/mm, c = {S.c_n:g} N·s/mm",
            f"fricción de Coulomb regularizada μ = {S.mu:g} (v_reg = {V_REG} mm/s); pasador μ_p = {S.mu_p:g}, "
            f"r_p = {S.r_p:.3g} mm",
            ("motor sin curva de par definida: servo ideal de posición (sigue el perfil, sin límite de par)" if acc.ideal
             else "motor paso a paso: par electromagnético −T_d(ω)·sin(50·Δθ) con T_d de la curva de par"
             if acc.stepper else "motor: servo PID de posición (40 Hz) saturado por la curva de par"),
            *mot.descripcion_hipotesis()]
    r.meta.update({
        "modo": "multicuerpo", "sistema": sistema, "salida": ad.salida, "entrada": ad.entrada,
        "cuerpos": [b.nombre for b in mod.cuerpos], "componentes_cuerpo": [b.componente for b in mod.cuerpos],
        "roles": [b.rol for b in mod.cuerpos],
        "grados_libertad": int(S.n), "rodillos": int(len(S.rod_dof)),
        "integrador": f"Newmark implícito γ={GAMMA}, β={BETA}", "paso_s": dt, "pasos": n_pasos,
        "cuadros": len(r.t), "muestras": len(r.t), "duracion_medida_s": time.perf_counter() - t_inicio,
        "redetecciones": redetecciones, "pasos_perdidos": int(acc.pasos_perdidos) if acc.stepper else None, "rigidez_N_mm": ct.rigidez_n_mm, "rigidez_estimada": k_auto,
        "detenido": detenido, "hipotesis": hip, "escenario": esc.to_dict(),
        "traslacion": [x.nombre for x in ad.componentes() if x.tipo == "traslación"],
        "unidades": {"salida": "mm" if lin else "deg", "v_salida": "mm_s" if lin else "deg_s",
                     "carga": "N" if lin and not en_entrada else "N_m", "holgura": "mm" if lin else "rad"},
        "convenciones": "q = desviación de cada cuerpo (dx, dy en mm, dφ en rad) respecto a la cinemática ideal "
                        "del θ real; n: del engranaje al rodillo; F sobre el rodillo = Fn·n + Ft·t",
        "coordenadas_deflexion": [f"{b.nombre}·{c}" for b in mod.cuerpos for c in ("dx", "dy", "dφ")],
    })
    if progreso is not None:
        progreso(100, 100)
    return r


def _linealizacion_ok(D, g_lin, D2) -> bool:
    """¿La brecha linealizada del paso coincide con la exacta al final del paso (contactos que penetran)?"""
    if D2 is None:
        return D is None or g_lin is None or not np.any(g_lin < 0)
    pen = D2["gap"] < 0
    if not np.any(pen):
        return D is None or g_lin is None or not np.any(g_lin < 0)
    if D is None or g_lin is None:
        return False
    lin = {(int(e), int(k)): g for e, k, g in zip(D["eng"], D["rod"], g_lin)}
    for e, k, g in zip(D2["eng"][pen], D2["rod"][pen], D2["gap"][pen]):
        gl = lin.get((int(e), int(k)))
        if gl is None or abs(gl - g) > 2e-6 + 1e-3 * abs(g):
            return False
    return True


def _resultado(ad, mod, S, cuadros, lt, esc, sistema, huella, lin, d_in, d_out, th_off, sal0, par_disp, mot):
    from engine.estudio_fisico import ResultadoEstudio
    r = ResultadoEstudio(sistema=sistema, huella=huella)
    comps = [x.nombre for x in ad.componentes()]
    r.momentos = {kk: [] for kk in comps}
    tras = {x.nombre for x in ad.componentes() if x.tipo == "traslación"}
    tol = esc.contacto.tolerancia_brecha_mm
    nb = len(mod.cuerpos)
    for cd in cuadros:
        u, v, P, D, info = cd["u"], cd["v"], cd["P"], cd["D"], cd["info"]
        th_rad = mod.s_entrada * u[d_in] + th_off
        th_deg = math.degrees(th_rad)
        w_in = math.degrees(mod.s_entrada * v[d_in])
        Pref = mod.poses_ref(th_deg)
        q = (P - Pref).ravel()
        reg = []
        mom = np.zeros(nb)               # momento (o fuerza x en traslación) de los contactos sobre cada cuerpo
        n_act = 0
        dmax = 0.0
        if D is not None:
            gap = info["gap"] if "gap" in info and len(info["gap"]) == len(D["gap"]) else D["gap"]
            Fn = np.where(gap < 0, S.k * (-gap), 0.0)
            if "Fn" in info and len(info["Fn"]) == len(gap):
                Fn = info["Fn"]
                Ft = info["Ft"]
            else:
                Ft = np.zeros_like(Fn)
            fx = Fn * D["nx"] + Ft * D["tx"]
            fy = Fn * D["ny"] + Ft * D["ty"]
            vs = D["Gt"] @ v
            for i in range(len(gap)):
                eg = mod.engranes[D["eng"][i]]
                kr = int(D["rod"][i])
                jg = mod.juegos[S.rod_juego[kr]]
                k_local = int(S.rod_k[kr])
                dj = int(D["diente"][i]) % eg.Zg if eg.Zg else int(D["diente"][i])
                bo, bg = mod.cuerpos[jg.cuerpo], mod.cuerpos[eg.cuerpo]
                # momentos sobre el portador (fuerza en el punto de contacto) y sobre el engranaje
                po = P[jg.cuerpo]; pg = P[eg.cuerpo]
                if bo.lineal:
                    mom[jg.cuerpo] += fx[i]
                else:
                    mom[jg.cuerpo] += (D["px"][i] - po[0]) * fy[i] - (D["py"][i] - po[1]) * fx[i]
                if bg.lineal or eg.lineal:
                    mom[eg.cuerpo] += -fx[i]
                else:
                    mom[eg.cuerpo] += -((D["px"][i] - pg[0]) * fy[i] - (D["py"][i] - pg[1]) * fx[i])
                activo = bool(Fn[i] > 0 or gap[i] <= tol)
                n_act += int(Fn[i] > 0)
                dmax = max(dmax, -float(gap[i]))
                if not (esc.contacto.registrar_todos or activo):
                    continue
                pl = jg.planeta
                clave = (f"{eg.nombre}·P{pl + 1}·R{k_local}·D{dj}" if sistema == "PLANETARIO" or mod.sistema == "Planetario"
                         else f"R{k_local}·D{dj}")
                rx, ry = D["px"][i] - pg[0], D["py"][i] - pg[1]
                rn = math.hypot(rx, ry) or 1.0
                ex, ey = (0.0, 1.0) if eg.lineal else (rx / rn, ry / rn)
                Fr = -fx[i] * ex - fy[i] * ey
                Ftg = -fx[i] * (-ey) - fy[i] * ex
                J0 = float(D["Gn"][i, d_out]) if d_out >= 0 else 0.0
                reg.append(dict(clave=clave, engranaje=eg.nombre, planeta=int(pl), rodillo=k_local, diente=dj,
                                gap=float(gap[i]), Fn=float(Fn[i]), Fr=float(Fr), Ft=float(Ftg),
                                Ffric=float(Ft[i]), deslizamiento=float(vs[i]),
                                px=float(D["px"][i]), py=float(D["py"][i]), nx=float(D["nx"][i]),
                                ny=float(D["ny"][i]), fx=float(fx[i]), fy=float(fy[i]), J0=J0, activo=activo))
        # el brazo / carro recibe las reacciones de los apoyos de sus hijos
        for i, b in enumerate(mod.cuerpos):
            ap = b.apoyo
            if not ap or ap.get("padre") is None:
                continue
            pa = ap["padre"]
            lx, ly = ap["local"]
            px_, py_, pf = P[pa]
            c_, s_ = math.cos(pf), math.sin(pf)
            ax, ay = px_ + c_ * lx - s_ * ly, py_ + s_ * lx + c_ * ly
            Fx, Fy = b.k * (P[i, 0] - ax), b.k * (P[i, 1] - ay)       # fuerza del apoyo sobre el padre
            if mod.cuerpos[pa].lineal:
                mom[pa] += Fx
            else:
                mom[pa] += (ax - px_) * Fy - (ay - py_) * Fx
        momc = {}
        for i, b in enumerate(mod.cuerpos):
            momc[b.componente] = mom[i] * (1.0 if b.componente in tras or b.lineal else 1e-3)
        r.t.append(float(cd["t"])); r.theta_in.append(th_deg); r.omega_in.append(w_in)
        r.alfa_in.append(float(np.interp(cd["t"], lt.t, lt.acc)))
        r.salida.append(sal0 + (float(u[d_out]) if lin else math.degrees(float(u[d_out]))))
        r.v_salida.append(float(v[d_out]) if lin else math.degrees(float(v[d_out])))
        r.carga.append(float(cd["carga"])); r.abscisa_carga.append(float(cd["x"]))
        r.par_motor.append(float(cd["Tm"])); r.par_motor_origen.append("multicuerpo")
        r.par_transmitido.append(momc.get(ad.salida, float("nan")))
        for kk in comps:
            r.momentos[kk].append(momc.get(kk, float("nan")))
        r.estado.append(cd["estado"]); r.mensaje.append("" if cd["regimen"] == SINCRONIZADO else "motor saturado")
        r.residuo.append(float("nan")); r.iteraciones.append(int(cd["it"]))
        r.delta_max.append(max(0.0, dmax)); r.penetracion.append(max(0.0, dmax))
        r.holgura.append(float("nan")); r.n_activos.append(n_act)
        r.contactos.append(reg); r.q.append([float(x) for x in q])
        r.theta_ref.append(math.degrees(cd["th_ref"])); r.regimen_motor.append(cd["regimen"])
    r.capacidad = ["Viable" if x == SINCRONIZADO else "No viable" for x in r.regimen_motor]
    disp = []
    for w in r.omega_in:
        Td, _ = par_disp(abs(w) / 6.0)
        disp.append(float("nan") if Td is None else Td)
    r.par_disponible = disp
    r.causa_capacidad = ["" if x == SINCRONIZADO else "par requerido > disponible (saturación)" for x in r.regimen_motor]
    return r
