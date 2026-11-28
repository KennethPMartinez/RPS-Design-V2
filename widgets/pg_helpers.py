# -*- coding: utf-8 -*-
"""
widgets/pg_helpers.py

Utilidades compartidas por las ventanas de V2:
  - configurar_pyqtgraph(): opciones globales ANTES de crear cualquier widget de pg.
  - configurar_menu_plot(): menú contextual propio en español (ver widgets/plot_menu.py).
  - reemplazar_widget() / embeber_en_contenedor(): sustituir placeholders de Qt Designer.
  - AngleControl (dial + spinbox, ángulo acumulado) y ControlLineal (slider + spinbox, X en mm).
  - InspectorCurvas: cursor de inspección.
"""
from __future__ import annotations

import weakref

import numpy as np
import pyqtgraph as pg
from utils.formato_numerico import fmt
from PySide6 import QtCore, QtGui, QtWidgets

from widgets.plot_menu import MenuGrafica

COLORES_TEMA = {True: {"bg": (28, 28, 33), "fg": (210, 210, 210)},
                False: {"bg": (255, 255, 255), "fg": (30, 30, 30)}}
_PLOTS: "weakref.WeakSet" = weakref.WeakSet()   # todos los PlotWidget vivos (tema / OpenGL en caliente)


def configurar_pyqtgraph(usar_opengl: bool = False, oscuro: bool = True) -> None:
    c = COLORES_TEMA[oscuro]
    pg.setConfigOptions(antialias=True, useOpenGL=usar_opengl, enableExperimental=False,
                        background=c["bg"], foreground=c["fg"])


def configurar_menu_plot(plot: pg.PlotWidget, titulo: str, geometrica: bool = False,
                         transformadas: bool = False, indicadores: bool = False) -> pg.PlotWidget:
    """Instala el menú contextual en español (`plot._menu`). `transformadas=True` añade el submenú
    Transformadas (solo la línea de tiempo). `geometrica` se conserva por compatibilidad."""
    plot._menu = MenuGrafica(plot, titulo, transformadas, indicadores)
    _PLOTS.add(plot)
    try:        # tema de Ajustes también para gráficas creadas después del arranque
        from ui.ajustes_runtime import runtime
        runtime.tema_a_plot(plot)
    except Exception:
        pass
    return plot


def desactivar_clic_leyenda(legend) -> None:
    """Por defecto, clic en una muestra de la leyenda oculta/muestra su curva: para eso están
    los checkbox de la UI, así que se anula."""
    for muestra, _ in legend.items:
        muestra.mouseClickEvent = lambda ev: None


def color_tecnico(rol: str, defecto: str = "#4EA0F0"):
    """Color técnico del tema vigente (Ajustes → Apariencia) como tupla RGB."""
    try:
        from ui.ajustes_runtime import runtime
        css = runtime.estado.apariencia.tecnicos_colores.get(rol, defecto)
    except Exception:
        css = defecto
    c = QtGui.QColor(css)
    if not c.isValid():
        c = QtGui.QColor(defecto)
    return (c.red(), c.green(), c.blue())


def plots_vivos() -> list:
    """PlotWidget registrados cuyo objeto C++ sigue existiendo. El WeakSet puede conservar envoltorios de
    gráficas de ventanas ya destruidas (p. ej. el editor, WA_DeleteOnClose): tocarlos lanza RuntimeError."""
    try:
        import shiboken6
        vivo = shiboken6.isValid
    except Exception:          # pragma: no cover
        vivo = lambda _o: True
    out = []
    for p in list(_PLOTS):
        if vivo(p):
            out.append(p)
        else:
            _PLOTS.discard(p)
    return out


def retemar_plots(oscuro: bool) -> None:
    c = COLORES_TEMA[oscuro]
    pg.setConfigOptions(background=c["bg"], foreground=c["fg"])
    for p in plots_vivos():
        try:
            p.setBackground(c["bg"])
            pi = p.getPlotItem()
            for ax in ("left", "bottom", "top", "right"):
                a = pi.getAxis(ax)
                a.setPen(pg.mkPen(c["fg"])); a.setTextPen(pg.mkPen(c["fg"]))
            if hasattr(p, "set_tema"):
                p.set_tema(oscuro)
        except RuntimeError:        # widget C++ ya destruido
            pass


ULTIMO_ERROR_OPENGL = ""


def cambiar_viewport(plot, activo: bool) -> None:
    """`plot.useOpenGL(activo)` sin dejar estado OpenGL huérfano en las curvas.

    pyqtgraph ≥ 0.14 dibuja cada PlotCurveItem con OpenGL cuando el viewport es OpenGL y guarda ese estado
    (`glstate`: VAO, VBO, shader) como HIJO del viewport. Al cambiar de viewport, Qt destruye el viejo y sus
    hijos, pero la curva conserva la referencia: cada repintado lanza «Internal C++ object (OpenGLState /
    QOpenGLVertexArrayObject) already deleted», pyqtgraph imprime la traza en cada fotograma (~0,3 FPS) y las
    etiquetas se dibujan con el estado del pintor a medias. Se suelta el estado ANTES de cambiar (el primer
    repintado ocurre dentro de setViewport) para que la curva lo cree de nuevo sobre el viewport vigente."""
    escena = plot.scene()
    for item in (escena.items() if escena is not None else ()):
        gl = getattr(item, "glstate", None)
        if gl is None:
            continue
        try:
            item.sigPlotChanged.disconnect(gl.verticesChanged)
        except (RuntimeError, TypeError):      # ya desconectado o estado destruido
            pass
        item.glstate = None
    plot.useOpenGL(activo)


def aplicar_opengl(activo: bool, parent=None) -> bool:
    """Cambia el viewport de TODAS las gráficas abiertas a/desde OpenGL sin reiniciar, con
    barra de progreso. Los plots que se creen después heredan la opción global."""
    global ULTIMO_ERROR_OPENGL
    ULTIMO_ERROR_OPENGL = ""
    if activo:      # sin contexto OpenGL válido el viewport queda en blanco: no se cambia nada
        ctx = QtGui.QOpenGLContext()
        if not ctx.create():
            ULTIMO_ERROR_OPENGL = "el controlador de video no entregó un contexto OpenGL (actualice el driver)"
            print("[pg_helpers] OpenGL no disponible en este equipo; se mantiene el render por software.")
            return False
    pg.setConfigOptions(useOpenGL=activo)
    plots = plots_vivos()
    dlg = QtWidgets.QProgressDialog("Cambiando el render de las gráficas…", None, 0, max(1, len(plots)), parent)
    dlg.setWindowTitle("OpenGL" if activo else "Render por software")
    dlg.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0); dlg.setCancelButton(None)
    ok = True
    for i, p in enumerate(plots):
        dlg.setLabelText(f"Cambiando el render de las gráficas… ({i + 1}/{len(plots)})")
        dlg.setValue(i)
        QtWidgets.QApplication.processEvents()
        try:
            cambiar_viewport(p, activo)
            p.getPlotItem().update()
            for hijo in p.findChildren(QtWidgets.QLabel):   # HUD y etiquetas superpuestas: sobre el viewport nuevo
                hijo.raise_()
        except RuntimeError as e:   # gráfica destruida entre la lista y el cambio: se ignora
            print(f"[pg_helpers] gráfica ya destruida, se omite: {e}")
        except Exception as e:      # driver sin soporte, etc.
            print(f"[pg_helpers] useOpenGL({activo}) falló: {e}")
            ULTIMO_ERROR_OPENGL = f"{type(e).__name__}: {e}"
            ok = False
    dlg.setValue(max(1, len(plots)))
    dlg.close()
    if not ok and activo:           # no dejar unas gráficas en OpenGL y otras no
        pg.setConfigOptions(useOpenGL=False)
        for p in plots_vivos():
            try:
                cambiar_viewport(p, False)
            except Exception:
                pass
    return ok


class InspectorCurvas(QtCore.QObject):
    """Cursor de inspección: cruz de líneas punteadas que sigue al ratón; si hay un punto de alguna
    curva visible a <= `umbral_px` píxeles, la cruz se ancla a él y muestra nombre y coordenadas."""

    def __init__(self, plot: pg.PlotWidget, curvas_fn, umbral_px: float = 14.0):
        super().__init__(plot)
        self.plot, self.vb = plot, plot.getPlotItem().vb
        self._curvas_fn, self._umbral = curvas_fn, umbral_px
        pen = pg.mkPen((230, 140, 30), width=1, style=QtCore.Qt.PenStyle.DashLine)
        self.v = pg.InfiniteLine(angle=90, movable=False, pen=pen)
        self.h = pg.InfiniteLine(angle=0, movable=False, pen=pen)
        self.punto = pg.ScatterPlotItem(size=9, pen=None, brush=pg.mkBrush(230, 64, 64))
        self.texto = pg.TextItem(anchor=(0, 1), color=(255, 255, 255), fill=pg.mkBrush(0, 0, 0, 190))
        for it in (self.v, self.h, self.punto, self.texto):
            it._sin_encuadre = True              # "Ver todo" no debe medirlos
            plot.addItem(it, ignoreBounds=True)
            it.setZValue(1000)
        self._ocultar()
        plot._inspector = self
        plot.scene().sigMouseMoved.connect(self._mover)

    def _ocultar(self):
        for it in (self.v, self.h, self.punto, self.texto):
            it.hide()

    def _mover(self, pos):
        if not self.plot.isVisible() or not self.vb.sceneBoundingRect().contains(pos):
            self._ocultar()
            return
        mp = self.vb.mapSceneToView(pos)
        mx, my = mp.x(), mp.y()
        pw, ph = self.vb.viewPixelSize()
        mejor = None
        for c in self._curvas_fn():
            if not c.isVisible():
                continue
            x, y = c.getData()
            if x is None or len(x) == 0:
                continue
            x, y = np.asarray(x, float), np.asarray(y, float)
            d2 = ((x - mx) / pw) ** 2 + ((y - my) / ph) ** 2
            d2[~(np.isfinite(x) & np.isfinite(y))] = np.inf
            i = int(np.argmin(d2))
            if np.isfinite(d2[i]) and (mejor is None or d2[i] < mejor[0]):
                mejor = (d2[i], x[i], y[i], c)
        self.v.show(); self.h.show()
        if mejor is not None and mejor[0] ** 0.5 <= self._umbral:
            _, sx, sy, curva = mejor
            nombre = curva.name() if hasattr(curva, "name") and curva.name() else ""
            self.v.setPos(sx); self.h.setPos(sy)
            self.punto.setData([sx], [sy]); self.punto.show()
            self.texto.setText((f"{nombre}\n" if nombre else "") + f"X: {fmt(sx)}\nY: {fmt(sy)}")
            self.texto.setPos(sx, sy); self.texto.show()
        else:
            self.v.setPos(mx); self.h.setPos(my)
            self.punto.hide()
            self.texto.setText(f"X: {fmt(mx)}\nY: {fmt(my)}"); self.texto.setPos(mx, my); self.texto.show()


def reemplazar_widget(placeholder: QtWidgets.QWidget, nuevo: QtWidgets.QWidget) -> QtWidgets.QWidget:
    """Pone `nuevo` donde estaba `placeholder` (misma fila/columna/span si es grid)."""
    padre = placeholder.parentWidget()
    layout = padre.layout() if padre is not None else None
    if layout is None:  # contenedor sin layout (p. ej. widget_grafica): se le crea uno
        layout = QtWidgets.QVBoxLayout(placeholder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(nuevo)
        return nuevo
    nuevo.setParent(padre)
    idx = layout.indexOf(placeholder)
    if isinstance(layout, QtWidgets.QGridLayout) and idx != -1:
        fila, col, sf, sc = layout.getItemPosition(idx)
        layout.removeWidget(placeholder)
        placeholder.hide(); placeholder.setParent(None); placeholder.deleteLater()
        layout.addWidget(nuevo, fila, col, sf, sc)
    elif idx != -1:
        layout.removeWidget(placeholder)
        placeholder.hide(); placeholder.setParent(None); placeholder.deleteLater()
        layout.insertWidget(idx, nuevo)
    else:
        layout.addWidget(nuevo)
    return nuevo


def embeber_en_contenedor(contenedor: QtWidgets.QWidget, nuevo: QtWidgets.QWidget) -> None:
    """Para QWidgets vacíos tipo 'widget_grafica' que se usan como contenedor."""
    layout = contenedor.layout() or QtWidgets.QVBoxLayout(contenedor)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(nuevo)


class AngleControl(QtCore.QObject):
    """Dial (rango [90, 450] con wrapping, 0° visual arriba) + spinbox [0, 360].

    `acumulado` = vueltas*360 + ángulo del dial (encoder incremental). Emite `cambiado` solo cuando
    el USUARIO mueve dial/spin; `mostrar()` actualiza los widgets sin emitir."""
    cambiado = QtCore.Signal(float)

    def __init__(self, dial, spin, parent=None):
        super().__init__(parent)
        self.dial, self.spin = dial, spin
        self.acumulado = float(spin.value())
        self._previo = self.acumulado % 360.0
        dial.valueChanged.connect(self._desde_dial)
        spin.valueChanged.connect(self._desde_spin)

    def _acumular(self, local: float) -> None:
        delta = local - self._previo
        if delta > 180.0:
            delta -= 360.0
        elif delta < -180.0:
            delta += 360.0
        self.acumulado += delta
        self._previo = local

    def _desde_dial(self, valor_dial: int) -> None:
        local = float(valor_dial - 90)
        self.spin.blockSignals(True); self.spin.setValue(local); self.spin.blockSignals(False)
        self._acumular(local)
        self.cambiado.emit(self.acumulado)

    def _desde_spin(self, valor: float) -> None:
        self.dial.blockSignals(True); self.dial.setValue(90 + int(valor) % 360); self.dial.blockSignals(False)
        self._acumular(float(valor))
        self.cambiado.emit(self.acumulado)

    def mostrar(self, angulo_grados: float) -> None:
        local = angulo_grados % 360.0
        for w, v in ((self.spin, local), (self.dial, 90 + int(local) % 360)):
            w.blockSignals(True); w.setValue(v); w.blockSignals(False)

    def reiniciar(self, angulo_grados: float = 0.0) -> None:
        self.acumulado = float(angulo_grados)
        self._previo = angulo_grados % 360.0
        self.mostrar(angulo_grados)


class ControlLineal(QtCore.QObject):
    """Slider + spinbox para la posición X (mm) del piñón en Trocoidal. Misma interfaz que
    AngleControl: `acumulado` (= X), `cambiado`, `mostrar()` y `reiniciar()`."""
    cambiado = QtCore.Signal(float)
    FACTOR = 100          # el slider es entero: pasos de 0.01 mm

    def __init__(self, slider, spin, parent=None):
        super().__init__(parent)
        self.slider, self.spin = slider, spin
        self.acumulado = float(spin.value())
        slider.valueChanged.connect(self._desde_slider)
        spin.valueChanged.connect(self._desde_spin)

    def set_rango(self, minimo: float, maximo: float) -> None:
        for w in (self.slider, self.spin):
            w.blockSignals(True)
        self.spin.setRange(minimo, maximo)
        self.slider.setRange(int(round(minimo * self.FACTOR)), int(round(maximo * self.FACTOR)))
        for w in (self.slider, self.spin):
            w.blockSignals(False)
        self.acumulado = min(max(self.acumulado, minimo), maximo)
        self.mostrar(self.acumulado)

    def _desde_slider(self, v: int) -> None:
        x = v / self.FACTOR
        self.spin.blockSignals(True); self.spin.setValue(x); self.spin.blockSignals(False)
        self.acumulado = x
        self.cambiado.emit(x)

    def _desde_spin(self, x: float) -> None:
        self.slider.blockSignals(True); self.slider.setValue(int(round(x * self.FACTOR))); self.slider.blockSignals(False)
        self.acumulado = float(x)
        self.cambiado.emit(self.acumulado)

    def mostrar(self, x_mm: float) -> None:
        self.spin.blockSignals(True); self.spin.setValue(x_mm); self.spin.blockSignals(False)
        self.slider.blockSignals(True); self.slider.setValue(int(round(self.spin.value() * self.FACTOR)))
        self.slider.blockSignals(False)

    def reiniciar(self, x_mm: float = 0.0) -> None:
        self.mostrar(x_mm)
        self.acumulado = float(self.spin.value())
