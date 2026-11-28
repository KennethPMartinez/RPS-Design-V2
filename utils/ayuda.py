"""Ayuda de controles: fuente ÚNICA de los tips de la interfaz y del capítulo 14 de la Guía técnica.

Los tips se migraron a la guía (decisión del 28-nov-2026): en la app cada control conserva solo una frase corta
que remite a su sección (`tooltip`), y `docs/fuentes_guia/generar_guia.py` imprime el texto completo (`Tip.guia`)
agrupado por sección. Para cambiar un tip se edita AQUÍ; los .ui/.py de Designer llevan la misma frase corta
(lo verifica `tests/test_ayuda.py`) y `aplicar` la vuelve a poner en tiempo de ejecución.

Sin Qt en el nivel del módulo: lo importa el generador de la guía.
"""
from __future__ import annotations

from dataclasses import dataclass

SECCIONES = {
    "14.1": "Ajustes",
    "14.2": "Editor de regímenes · régimen dinámico / contacto",
    "14.3": "Ventana de sistema",
    "14.4": "Selector de color",
}


@dataclass(frozen=True)
class Tip:
    clave: str          # objectName del control (o identificador si no es un widget con nombre)
    seccion: str        # clave de SECCIONES
    control: str        # nombre visible en la guía
    corto: str          # frase que queda en la app
    guia: str           # texto completo en la guía (admite el marcado de reportlab: <b>, <i>)
    en_app: bool = True  # False: solo se documenta (p. ej. el selector de color, que no se modifica)


TIPS: tuple[Tip, ...] = (
    # ------------------------------------------------------------------ 14.1 Ajustes
    Tip("chkVSync", "14.1", "Solicitar sincronización vertical (V-Sync)",
        "Sincroniza los fotogramas con el monitor (requiere OpenGL y reiniciar).",
        "Pide al controlador de video que cada intercambio de buffers espere al refresco del monitor (swap "
        "interval = 1), lo que elimina el «tearing». Se configura al arrancar la aplicación, antes de crear las "
        "ventanas, por eso un cambio <b>se aplica al reiniciar</b>. Solo afecta a las gráficas con render "
        "<b>OpenGL</b>; con render Software no hay intercambio de buffers que sincronizar. El controlador puede "
        "ignorar la petición (p. ej. si su panel de control fuerza V-Sync apagado), así que la aplicación "
        "<b>no lo da por activo</b>: lo mide (ver «Estado de V-Sync»)."),
    Tip("estadoVSync", "14.1", "Estado de V-Sync (barra de estado de la ventana de sistema)",
        "Estado de V-Sync medido en los intercambios de buffer.",
        "Aparece solo si se solicitó V-Sync. Mide el tiempo entre intercambios de buffer reales de la vista "
        "OpenGL mientras se reproduce la simulación y lo compara con la frecuencia del monitor. Para poder "
        "confirmarlo, el límite de FPS debe superar la frecuencia del monitor (p. ej. «Sin límite»): si aun así "
        "los fotogramas quedan fijados a la frecuencia del monitor, se muestra <b>«V-Sync activo (medido)»</b>; "
        "si los supera, <b>«V-Sync NO activo»</b> (el controlador ignoró la petición). Con un límite de FPS igual "
        "o inferior al monitor, o si la escena dibuja más lento que el monitor, queda «sin confirmar», porque un "
        "temporizador por sí solo produce la misma cadencia. Otros estados: «midiendo», «requiere render OpenGL» "
        "y «el cambio se aplica al reiniciar»."),
    Tip("chkSimulacionPorContacto", "14.1", "Habilitar análisis basado en contacto",
        "Preferencia global; los datos físicos van en el editor de regímenes.",
        "Preferencia global del proyecto: habilita el régimen dinámico / contacto (mayor costo de cálculo). Los "
        "parámetros físicos (motor, cargas, inercias, rigidez, método) se configuran en el editor de regímenes, "
        "pestaña «Régimen dinámico / contacto» (§5)."),
    Tip("btnAbrirEditorRegimenes", "14.1", "Abrir editor de regímenes…",
        "El editor se abre desde una ventana de sistema.",
        "El editor de regímenes se abre desde cada ventana de sistema con «Editar línea de tiempo», porque "
        "necesita el sistema y su geometría. En Ajustes este botón permanece deshabilitado."),
    Tip("spinCRFVideo", "14.1", "Calidad de video (CRF)",
        "Calidad de video: menor = más calidad y más peso.",
        "CRF (factor de calidad constante) del codificador: un valor menor da más calidad y archivos más "
        "pesados. Rangos habituales: H.264 ≈ 18–28; VP9 ≈ 25–35."),
    Tip("lblColorTecnicoAyuda", "14.1", "Colores técnicos",
        "Cambian el estilo de los elementos mecánicos, no su visibilidad.",
        "Los colores y trazos técnicos se aplican a los elementos mecánicos (perfil, piñón, rodillos, camino…) "
        "en todas las vistas donde estén presentes, sin cambiar su visibilidad: lo que se muestra u oculta se "
        "controla con «Mostrar/Ocultar» de cada ventana."),
    # ------------------------------------------------------------------ 14.2 Editor · régimen dinámico
    Tip("btnGuardarEscenario", "14.2", "Guardar escenario…",
        "Guarda el escenario.",
        "Guarda el escenario: asociado al preset, como personalizado o como uno nuevo."),
    Tip("btnRestaurarEscenario", "14.2", "Restablecer",
        "Descarta los cambios sin guardar.",
        "Descarta los cambios sin guardar del escenario seleccionado y vuelve a su última versión guardada."),
    Tip("spinPotenciaNominal", "14.2", "Potencia nominal",
        "Capacidad continua, no potencia entregada.",
        "Capacidad de régimen continuo del motor (no es la potencia entregada en el estudio). Stepper: máximo "
        "T·ω de su curva de par; AC: potencia de placa."),
    Tip("lblAyudaCarga", "14.2", "Ley de carga externa",
        "Ley de carga y su dominio.",
        "<b>Constante</b>: valor constante en toda la trayectoria. <b>Sinusoidal</b>: T = offset + "
        "A·sin(2π·f·x + fase), definida para toda abscisa. <b>Polinómica</b>: T = Σ a<sub>i</sub>·x<sup>i</sup> "
        "(fila i de la tabla = coeficiente a<sub>i</sub>), definida para toda abscisa. <b>Tabulares</b> (lista de "
        "puntos, interpolación, spline): definidas entre el primer y el último punto; fuera de ese dominio la "
        "carga es <b>INDETERMINADA</b>, salvo que se declare un periodo. x es la abscisa elegida (ángulo, "
        "posición o tiempo). Signo: un valor positivo es par (o fuerza) <b>resistente</b>, opuesto al sentido "
        "positivo del componente donde se aplica (eje de entrada o componente de salida)."),
    Tip("chkIncluirFriccion", "14.2", "Fricción tangencial y rodadura de los rodillos (multicuerpo)",
        "Fricción de Coulomb y giro de cada rodillo (solo multicuerpo).",
        "Fricción de Coulomb regularizada en cada contacto rodillo–diente: la fricción hace girar a cada rodillo "
        "sobre su pasador, con su inercia y la fricción del pasador (μ_p). Solo la simulación multicuerpo la usa."),
    Tip("comboMetodoSolucion", "14.2", "Método de solución",
        "Multicuerpo, dinámica reducida o equilibrio cuasiestático.",
        "<b>Simulación multicuerpo</b>: cada cuerpo (piñón, engranaje, brazo, planetas, rodillos) tiene x, y, φ "
        "propios sobre apoyos elásticos; SOLO los contactos reales rodillo–diente los vinculan. El motor sigue el "
        "perfil mientras su par alcance (puede perder pasos). <b>Dinámica reducida</b>: deflexión pequeña sobre la "
        "cinemática ideal (lote 10), más rápida. <b>Equilibrio cuasiestático</b>: fuerzas por posición sobre la "
        "trayectoria prescrita."),
    Tip("spinAmortiguamientoNormal", "14.2", "Amortiguamiento normal",
        "Amortiguamiento c de F = k·δ + c·δ̇ (solo penalización).",
        "Solo con el modelo de penalización: F = k·δ + c·δ̇, con δ̇ calculada a partir de las velocidades "
        "relativas PRESCRITAS. En reposo (ω = 0) no actúa. En el equilibrio cuasiestático no representa dinámica "
        "transitoria (no hay inercias)."),
    Tip("spinRigidezNormal", "14.2", "Rigidez normal",
        "Rigidez normal por contacto; 0 = no definida (el multicuerpo la estima).",
        "Rigidez normal equivalente por contacto (rodillo + pasador + diente en serie). 0 = no definida: el "
        "cuasiestático usa el análisis rígido y el multicuerpo la ESTIMA por ISO 6336 (acero–7075, ancho = largo "
        "del rodillo). La ayuda del control muestra el valor estimado con el largo actual."),
    # ------------------------------------------------------------------ 14.3 Ventana de sistema
    Tip("lblEstadoSolucionador", "14.3", "Estado del estudio físico",
        "Estado del estudio físico; se ejecuta desde el editor de regímenes.",
        "Muestra el estado del estudio del régimen de contacto (sin estudio, vigente, desactualizado, calculando, "
        "error…). El estudio se configura y ejecuta desde el editor de regímenes; con la simulación por contacto "
        "activa, ▶ en modo Automático lo calcula si no hay uno vigente. Al pasar el ratón se ve el detalle del "
        "estado actual."),
    Tip("btnVerResultados", "14.3", "Ver resultados",
        "Consulta el estudio físico vigente.",
        "Abre el estudio físico válido y permite inspeccionarlo sobre la geometría (fuerzas y contactos en el "
        "instante elegido). Solo se habilita si hay un estudio vigente."),
    Tip("vectores_fuerza", "14.3", "Mostrar/Ocultar · Vectores de fuerza",
        "Flechas de la fuerza de contacto; requiere simulación por contacto.",
        "Dibuja flechas de la fuerza de contacto sobre cada rodillo, a escala fija para todo el estudio (las "
        "despreciables no se dibujan). Requiere «Simulación por contacto» activa en Ajustes."),
    # ------------------------------------------------------------------ 14.4 Selector de color
    Tip("selectorCMYK", "14.4", "Modo CMYK",
        "CMYK se convierte matemáticamente desde RGB.",
        "Los valores CMYK se convierten matemáticamente desde RGB; no sustituyen un perfil ICC de impresión.",
        en_app=False),
)

_POR_CLAVE = {t.clave: t for t in TIPS}


def tip(clave: str) -> Tip:
    return _POR_CLAVE[clave]


def remision(seccion: str) -> str:
    return f"Ver Guía técnica §{seccion}."


def tooltip(clave: str, extra: str = "") -> str:
    """Frase corta (+ un dato de estado opcional) + remisión a la guía: lo único que muestra la app."""
    t = _POR_CLAVE[clave]
    return " ".join(x for x in (t.corto, extra, remision(t.seccion)) if x)


def por_seccion() -> dict[str, list[Tip]]:
    out: dict[str, list[Tip]] = {s: [] for s in SECCIONES}
    for t in TIPS:
        out[t.seccion].append(t)
    return out


def aplicar(raiz, alias: dict | None = None, claves=None) -> int:
    """Pone `tooltip(clave)` en los controles de `raiz` (por objectName, o su alias de Designer).
    Los QLabel de ayuda reciben la frase como texto. Devuelve cuántos controles encontró."""
    from PySide6 import QtWidgets
    alias = alias or {}
    n = 0
    for t in TIPS:
        if not t.en_app or (claves is not None and t.clave not in claves):
            continue
        w = raiz.findChild(QtWidgets.QWidget, t.clave)
        if w is None and t.clave in alias:
            w = raiz.findChild(QtWidgets.QWidget, alias[t.clave])
        if w is None:
            continue
        if isinstance(w, QtWidgets.QLabel) and t.clave.startswith("lbl") and "Ayuda" in t.clave:
            w.setText(tooltip(t.clave))
        else:
            w.setToolTip(tooltip(t.clave))
        n += 1
    return n
