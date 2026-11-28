"""Diagnóstico de V-Sync a partir de los intercambios de buffer MEDIDOS (sin Qt; probado en tests).

Regla de la guía de integración: no informar «V-Sync activo» sin instrumentar la presentación de fotogramas.
La única prueba que distingue V-Sync de un simple tope de temporizador es pedir MÁS fotogramas que la
frecuencia del monitor y comprobar que los intercambios (frameSwapped) quedan clavados en esa frecuencia.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median

MUESTRAS_MIN = 60          # intercambios necesarios antes de dar un veredicto
PAUSA_S = 0.25             # intervalos mayores son pausas o ventana oculta: no se cuentan
TOL_FRECUENCIA = 0.10      # ±10 % alrededor de la frecuencia del monitor
MARGEN_PEDIDO = 1.15       # el límite de FPS debe superar al monitor en 15 % para poder comprobar
FRACCION_ESTABLE = 0.70    # fracción mínima de intervalos dentro de ±20 % del periodo del monitor

# Estados (claves estables para tests y para decidir el estilo de la etiqueta)
OCULTO = "oculto"
REINICIO = "reinicio"
REQUIERE_OPENGL = "requiere_opengl"
MIDIENDO = "midiendo"
NO_COMPROBABLE = "no_comprobable"
INACTIVO = "inactivo"
ACTIVO = "activo"


@dataclass(frozen=True)
class Diagnostico:
    estado: str
    texto: str
    fps_medido: float | None = None


def limpiar(intervalos_s) -> list[float]:
    return [d for d in intervalos_s if 0.0 < d <= PAUSA_S]


def diagnosticar(solicitado: bool, en_vigor: bool, opengl: bool, intervalos_s, hz_monitor: float | None,
                 fps_pedido: float | None) -> Diagnostico:
    """solicitado: preferencia guardada · en_vigor: lo que se configuró al arrancar (swap interval) ·
    opengl: la vista usa un viewport OpenGL · intervalos_s: tiempos entre frameSwapped ·
    fps_pedido: tope del temporizador (None = sin límite)."""
    if solicitado != en_vigor:
        return Diagnostico(REINICIO, "V-Sync: el cambio se aplica al reiniciar la aplicación")
    if not solicitado:
        return Diagnostico(OCULTO, "")
    if not opengl:
        return Diagnostico(REQUIERE_OPENGL, "V-Sync solicitado · requiere render OpenGL (Ajustes → Simulación)")
    d = limpiar(intervalos_s)
    if len(d) < MUESTRAS_MIN:
        return Diagnostico(MIDIENDO, "V-Sync solicitado · midiendo (reproduzca la simulación)")
    fps = 1.0 / median(d)
    if not hz_monitor or hz_monitor <= 0:
        return Diagnostico(NO_COMPROBABLE, f"V-Sync solicitado · sin confirmar: frecuencia del monitor desconocida "
                                           f"({fps:.0f} FPS medidos)", fps)
    if fps > hz_monitor * (1 + TOL_FRECUENCIA):
        return Diagnostico(INACTIVO, f"V-Sync NO activo: {fps:.0f} FPS > {hz_monitor:.0f} Hz del monitor "
                                     f"(el controlador ignoró la petición)", fps)
    if fps_pedido is not None and fps_pedido < hz_monitor * MARGEN_PEDIDO:
        return Diagnostico(NO_COMPROBABLE, f"V-Sync solicitado · sin confirmar con el límite de {fps_pedido:.0f} FPS; "
                                           f"elija «Sin límite» o más FPS que el monitor ({hz_monitor:.0f} Hz)", fps)
    periodo = 1.0 / hz_monitor
    estables = sum(1 for x in d if abs(x - periodo) <= 0.2 * periodo) / len(d)
    if abs(fps - hz_monitor) <= hz_monitor * TOL_FRECUENCIA and estables >= FRACCION_ESTABLE:
        return Diagnostico(ACTIVO, f"V-Sync activo (medido: {fps:.0f} FPS a {hz_monitor:.0f} Hz)", fps)
    return Diagnostico(NO_COMPROBABLE, f"V-Sync solicitado · sin confirmar: la escena dibuja a {fps:.0f} FPS, "
                                       f"por debajo de {hz_monitor:.0f} Hz", fps)
