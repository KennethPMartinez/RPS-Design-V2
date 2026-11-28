"""V-Sync real: intervalo de intercambio de buffers OpenGL + verificación medida.

- `configurar_formato_por_defecto` se llama en `main.py` ANTES de crear QApplication: fija el swap interval
  (1 = sincronizar con el monitor, 0 = no) del formato por defecto, que heredan los viewports OpenGL de pyqtgraph.
  Qt no permite cambiarlo en contextos ya creados, así que un cambio en Ajustes se aplica al reiniciar.
- `MonitorVSync` escucha `QOpenGLWidget.frameSwapped` de la vista y, con `vsync_diagnostico`, solo informa
  «activo» si los intercambios medidos quedan fijados a la frecuencia del monitor (regla de la guía).
"""
from __future__ import annotations

import time
from collections import deque

from PySide6 import QtCore, QtGui, QtWidgets

from simulation import vsync_diagnostico as vd

EN_VIGOR: bool | None = None      # swap interval configurado en este arranque (None = no se configuró)


def configurar_formato_por_defecto(solicitado: bool) -> None:
    global EN_VIGOR
    fmt = QtGui.QSurfaceFormat.defaultFormat()
    fmt.setSwapInterval(1 if solicitado else 0)
    QtGui.QSurfaceFormat.setDefaultFormat(fmt)
    EN_VIGOR = bool(solicitado)


def en_vigor(solicitado: bool) -> bool:
    """Lo configurado al arrancar. Si main.py no lo configuró (tests, scripts) no hay nada que reiniciar:
    se devuelve la propia preferencia (el formato por defecto de Qt ya trae swap interval = 1)."""
    return EN_VIGOR if EN_VIGOR is not None else bool(solicitado)


def leer_preferencia_guardada() -> bool:
    """Lee la preferencia SIN QApplication (QSettings solo necesita QtCore); ante cualquier error, False."""
    try:
        from config.settings_store import SettingsStore
        return bool(SettingsStore().load().simulacion.vsync_solicitado)
    except Exception as e:      # configuración ilegible: se arranca sin V-Sync, como el resto de valores por defecto
        print(f"[vsync] no se pudo leer la preferencia: {e}")
        return False


class MonitorVSync(QtCore.QObject):
    """Mide los intercambios de buffer del viewport OpenGL de `vista` y emite el diagnóstico."""
    cambiado = QtCore.Signal(object)          # vd.Diagnostico

    def __init__(self, vista: QtWidgets.QGraphicsView, ventana: QtWidgets.QWidget, fps_pedido, solicitado):
        """fps_pedido(): tope del temporizador o None · solicitado(): preferencia guardada (ambos callables)."""
        super().__init__(ventana)
        self._vista, self._ventana = vista, ventana
        self._fps_pedido, self._solicitado = fps_pedido, solicitado
        self._viewport = None
        self._t_prev = None
        self._intervalos = deque(maxlen=240)
        self.diagnostico = vd.Diagnostico(vd.OCULTO, "")
        self._timer = QtCore.QTimer(self, interval=1000)
        self._timer.timeout.connect(self.actualizar)
        self._timer.start()
        self.actualizar()

    def _enganchar(self):
        try:
            vp = self._vista.viewport()
        except RuntimeError:            # vista destruida
            self._timer.stop()
            return None
        if vp is not self._viewport:    # OpenGL activado/desactivado: pyqtgraph sustituye el viewport
            self._viewport = vp
            self._intervalos.clear()
            self._t_prev = None
            if isinstance(vp, _clase_qopenglwidget()):
                vp.frameSwapped.connect(self._intercambio)
        return vp

    def _intercambio(self):
        ahora = time.perf_counter()
        if self._t_prev is not None:
            self._intervalos.append(ahora - self._t_prev)
        self._t_prev = ahora

    def reiniciar_medida(self):
        """Tras cambiar FPS u OpenGL: los intervalos anteriores ya no describen la configuración nueva."""
        self._intervalos.clear()
        self._t_prev = None
        self.actualizar()

    def actualizar(self):
        vp = self._enganchar()
        if vp is None:
            return
        from simulation.frame_scheduler import fps_monitor
        try:
            pedido = self._fps_pedido()
        except Exception:
            pedido = None
        hz = fps_monitor(self._ventana, default=0) or None
        solicitado = bool(self._solicitado())
        d = vd.diagnosticar(solicitado, en_vigor(solicitado), isinstance(vp, _clase_qopenglwidget()),
                            list(self._intervalos), hz, pedido)
        if d != self.diagnostico:
            self.diagnostico = d
            self.cambiado.emit(d)


def _clase_qopenglwidget():
    """Import diferido: QtOpenGLWidgets carga libGL; sin él, ninguna vista puede ser OpenGL."""
    try:
        from PySide6.QtOpenGLWidgets import QOpenGLWidget
        return QOpenGLWidget
    except ImportError:
        return type("SinOpenGL", (), {})
