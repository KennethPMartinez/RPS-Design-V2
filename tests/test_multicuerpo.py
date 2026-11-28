# -*- coding: utf-8 -*-
"""Simulación multicuerpo con contacto real (lote 12)."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.accionamiento import MODO_CAPACIDAD, ModeloMotor  # noqa: E402
from engine.cargas import CargaExterna  # noqa: E402
from engine.estudio_fisico import (METODO_DINAMICO, METODO_DINAMICO_LOTE10, METODO_REDUCIDO, Escenario,  # noqa: E402
                                   ejecutar_estudio)
from engine.mecanismos_fisicos import adaptador_para  # noqa: E402
from engine.motion_engine import FabricaPresets, LineaTiempo, RegistroLeyes  # noqa: E402
from engine import multicuerpo as mb  # noqa: E402
from engine.presets_fisicos import motor_pk244  # noqa: E402
from tests.test_contacto_fisico import mecanismos  # noqa: E402


def lt90():
    return LineaTiempo.construir(FabricaPresets.crear("Giro de 90°"), RegistroLeyes())


def esc(T=0.05, paso_ms=2.0, k=2e4, **kw):
    e = Escenario()
    e.contacto.rigidez_n_mm = k
    e.motor = motor_pk244()
    e.carga = CargaExterna(constante=T)
    e.dinamica.paso_ms = paso_ms
    e.dinamica.cuadros = 120
    for a, v in kw.items():
        obj = e.contacto if hasattr(e.contacto, a) else e.dinamica
        setattr(obj, a, v)
    return e


class Multicuerpo(unittest.TestCase):
    def test_metodo_por_defecto_y_compatibilidad(self):
        self.assertEqual(Escenario().solucionador.metodo, METODO_DINAMICO)
        d = Escenario().to_dict()
        d["solucionador"]["metodo"] = METODO_DINAMICO_LOTE10           # proyectos del lote 10/11
        self.assertEqual(Escenario.from_dict(d).solucionador.metodo, METODO_DINAMICO)
        d["solucionador"]["metodo"] = METODO_REDUCIDO
        self.assertEqual(Escenario.from_dict(d).solucionador.metodo, METODO_REDUCIDO)

    def test_par_motor_y_relacion_en_los_mecanismos(self):
        """Sin restricción cinemática: la salida llega a donde la cinemática dice y T_m = T·rel (± inercias)."""
        lt = lt90()
        for sis, m, alt in mecanismos()[:6]:
            a = adaptador_para(sis, m, None, alt)
            r = ejecutar_estudio(a, lt, esc(), sis)
            self.assertEqual(r.meta["modo"], "multicuerpo")
            self.assertFalse(r.meta["detenido"], sis)
            rel = a.relacion(10.0) * (180.0 / np.pi / 1000.0 if a.lineal_salida else 1.0)   # N -> N·m
            np.testing.assert_allclose(np.nanmedian(r.arr("par_motor")), 0.05 * rel, rtol=0.03, atol=2e-5,
                                       err_msg=f"{sis} {alt}")
            ref = a.salida_desde_entrada(r.theta_in[-1])
            self.assertLess(abs(r.salida[-1] - ref), 0.05, f"{sis} {alt}")   # solo deflexión elástica
            self.assertTrue(all(n >= 1 for n in r.n_activos), sis)

    def test_planetario_planetas_libres_sobre_el_brazo(self):
        sis, m, alt = mecanismos()[6]
        a = adaptador_para(sis, m, None, alt)
        r = ejecutar_estudio(a, lt90(), esc(T=0.5), sis)
        self.assertEqual(r.meta["cuerpos"][:3], ["Sol", "Brazo", "Anular"])
        Q = np.asarray(r.q).reshape(len(r.t), -1, 3)
        plan = Q[:, 3:, :2]                             # desplazamiento del centro de cada planeta
        self.assertGreater(np.abs(plan).max(), 1e-6)    # los planetas se mueven en su rodamiento
        np.testing.assert_allclose(np.nanmedian(r.arr("par_motor")), 0.5 * a.relacion(10.0), rtol=0.03)
        self.assertGreaterEqual(min(r.n_activos), 3)    # cada planeta toca sol y anular

    def test_rodadura_de_los_rodillos(self):
        """Con fricción el rodillo rueda (deslizamiento ≈ 0 en los contactos cargados); sin ella, desliza."""
        sis, m, alt = mecanismos()[0]
        a = adaptador_para(sis, m, None, alt)

        def deslizamiento(e):
            r = ejecutar_estudio(a, lt90(), e, sis)
            v = [abs(c["deslizamiento"]) for f in r.contactos[10:-10] for c in f if c["Fn"] > 0.5]
            return np.median(v)
        con = deslizamiento(esc(T=0.2))
        sin = deslizamiento(esc(T=0.2, friccion=False))
        self.assertLess(con, 0.2 * sin)
        self.assertLess(con, 5 * mb.V_REG)

    def test_par_inercial_de_la_salida(self):
        sis, m, alt = mecanismos()[2]
        a = adaptador_para(sis, m, None, alt)
        lt = lt90()
        I = 20000.0
        r = ejecutar_estudio(a, lt, esc(T=0.0, paso_ms=1.0, inercia_salida=I), sis)
        rel = a.relacion(10.0)
        esperado = I / 1000.0 * rel ** 2 * np.radians(np.interp(r.t, lt.t, lt.acc)) / 1000.0
        err = np.abs(r.arr("par_motor") - esperado)[10:-10]
        self.assertLess(err.max(), 0.1 * np.abs(esperado).max() + 2e-4)

    def test_stepper_pierde_pasos(self):
        sis, m, alt = mecanismos()[0]
        a = adaptador_para(sis, m, None, alt)
        e = esc(T=0.0, inercia_entrada_kg_mm2=2000.0, inercia_salida=20000.0)
        e.motor = ModeloMotor("Stepper", MODO_CAPACIDAD, curva=[[0.0, 0.002], [100.0, 0.002]])
        r = ejecutar_estudio(a, lt90(), e, sis)
        self.assertIn("Saturado", r.regimen_motor)
        self.assertTrue(any(ev[2] == "Pérdida de sincronismo" for ev in r.eventos))
        self.assertGreater(np.abs(r.arr("theta_in") - r.arr("theta_ref")).max(), 1.0)

    def test_rigidez_estimada_si_no_se_indica(self):
        sis, m, alt = mecanismos()[0]
        a = adaptador_para(sis, m, None, alt)
        r = ejecutar_estudio(a, lt90(), esc(k=0.0), sis)
        self.assertTrue(r.meta["rigidez_estimada"])
        self.assertAlmostEqual(r.meta["rigidez_N_mm"], mb.rigidez_estimada(4.0))
        self.assertTrue(any("ISO 6336" in h for h in r.meta["hipotesis"]))


class HUDRelacionReal(unittest.TestCase):
    def test_texto(self):
        from utils.formato_numerico import fmt
        from widgets.hud import texto_relacion_real
        self.assertIn("-4", texto_relacion_real(120.0, -30.0, False, fmt))       # i = ω_ent/ω_sal
        self.assertIn("∞", texto_relacion_real(120.0, 0.0, False, fmt))
        self.assertIn("—", texto_relacion_real(0.0, 0.0, False, fmt))           # entrada quieta: no definida
        self.assertIn("mm/rad", texto_relacion_real(180.0, 10.0, True, fmt))


if __name__ == "__main__":
    unittest.main()
