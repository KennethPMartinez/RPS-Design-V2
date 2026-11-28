"""V-Sync (swap interval + diagnóstico medido) y migración de los tips a la Guía técnica (§14)."""
import os
import re
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from simulation import vsync_diagnostico as vd  # noqa: E402
from utils import ayuda  # noqa: E402


def _iguales(fps, n=120):
    return [1.0 / fps] * n


class DiagnosticoVSync(unittest.TestCase):
    """Lógica pura: nunca «activo» sin una medida que lo distinga de un tope de temporizador."""

    def d(self, intervalos, hz=60.0, pedido=None, solicitado=True, en_vigor=True, opengl=True):
        return vd.diagnosticar(solicitado, en_vigor, opengl, intervalos, hz, pedido)

    def test_sin_solicitar_no_se_muestra(self):
        self.assertEqual(self.d([], solicitado=False, en_vigor=False).estado, vd.OCULTO)

    def test_cambio_sin_reiniciar(self):
        self.assertEqual(self.d([], solicitado=True, en_vigor=False).estado, vd.REINICIO)
        self.assertEqual(self.d([], solicitado=False, en_vigor=True).estado, vd.REINICIO)

    def test_render_software(self):
        self.assertEqual(self.d(_iguales(60), opengl=False).estado, vd.REQUIERE_OPENGL)

    def test_pocas_muestras(self):
        self.assertEqual(self.d(_iguales(60, 10)).estado, vd.MIDIENDO)

    def test_pausas_no_cuentan(self):
        self.assertEqual(self.d([1.0] * 200).estado, vd.MIDIENDO)

    def test_activo_solo_si_se_piden_mas_fps_que_el_monitor(self):
        self.assertEqual(self.d(_iguales(60), pedido=None).estado, vd.ACTIVO)          # sin límite, fijado a 60
        self.assertEqual(self.d(_iguales(60), pedido=240).estado, vd.ACTIVO)
        # con el tope igual al monitor, un QTimer daría la misma cadencia: no se puede afirmar
        self.assertEqual(self.d(_iguales(60), pedido=60).estado, vd.NO_COMPROBABLE)

    def test_inactivo_si_supera_al_monitor(self):
        r = self.d(_iguales(300), pedido=None)
        self.assertEqual(r.estado, vd.INACTIVO)
        self.assertAlmostEqual(r.fps_medido, 300, places=3)

    def test_escena_lenta_no_confirma(self):
        self.assertEqual(self.d(_iguales(25), pedido=None).estado, vd.NO_COMPROBABLE)

    def test_cadencia_irregular_no_confirma(self):
        inter = [1 / 60] * 60 + [1 / 30] * 30 + [1 / 120] * 30     # mediana 60, pero solo la mitad estable
        self.assertEqual(self.d(inter, pedido=None).estado, vd.NO_COMPROBABLE)

    def test_monitor_desconocido(self):
        self.assertEqual(self.d(_iguales(60), hz=None).estado, vd.NO_COMPROBABLE)


class RegistroAyuda(unittest.TestCase):
    def test_claves_unicas_y_secciones_validas(self):
        claves = [t.clave for t in ayuda.TIPS]
        self.assertEqual(len(claves), len(set(claves)))
        for t in ayuda.TIPS:
            self.assertIn(t.seccion, ayuda.SECCIONES)
            self.assertTrue(t.corto and t.guia)
            self.assertLessEqual(len(t.corto), 80, t.clave)       # en la app solo queda una frase corta

    def test_tooltip_remite_a_la_guia(self):
        self.assertEqual(ayuda.tooltip("spinRigidezNormal"),
                         "Rigidez normal por contacto; 0 = no definida (el multicuerpo la estima). Ver Guía técnica §14.2.")

    def test_designer_sin_tips_largos_ni_notas_de_desarrollo(self):
        """Todo tooltip de los .ui es una frase del registro (o no existe): nada de «conectar desde Python»."""
        permitidos = {ayuda.tooltip(t.clave) for t in ayuda.TIPS}
        for ui in (ROOT / "ui" / "designer").glob("*.ui"):
            texto = ui.read_text(encoding="utf-8")
            for tip in re.findall(r'<property name="toolTip">\s*<string>([^<]*)</string>', texto):
                self.assertIn(tip, permitidos, f"{ui.name}: {tip}")
            self.assertNotIn("desde Python", texto, ui.name)

    def test_codigo_sin_tips_largos(self):
        """Los setToolTip con texto fijo en ui/ y dialogs/ pasan por el registro (los dinámicos de estado quedan)."""
        for py in [*(ROOT / "ui").glob("*.py"), *(ROOT / "dialogs").glob("*.py")]:
            for linea in py.read_text(encoding="utf-8").splitlines():
                m = re.search(r'setToolTip\("([^"]{90,})', linea)
                self.assertIsNone(m, f"{py.name}: {linea.strip()}")

    def test_la_guia_imprime_el_capitulo(self):
        src = (ROOT / "docs" / "fuentes_guia" / "generar_guia.py").read_text(encoding="utf-8")
        self.assertIn('H1("14. Ayuda de controles")', src)
        self.assertIn("ayuda.por_seccion()", src)


from PySide6 import QtGui, QtWidgets  # noqa: E402

import main as M  # noqa: E402

M.localizar_modulos_ui()
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class QtVSyncYAyuda(unittest.TestCase):
    def test_formato_por_defecto(self):
        from simulation import vsync
        previo = QtGui.QSurfaceFormat.defaultFormat()
        try:
            vsync.configurar_formato_por_defecto(True)
            self.assertEqual(QtGui.QSurfaceFormat.defaultFormat().swapInterval(), 1)
            self.assertTrue(vsync.en_vigor(False))
            vsync.configurar_formato_por_defecto(False)
            self.assertEqual(QtGui.QSurfaceFormat.defaultFormat().swapInterval(), 0)
            self.assertFalse(vsync.en_vigor(True))
        finally:
            QtGui.QSurfaceFormat.setDefaultFormat(previo)
            vsync.EN_VIGOR = None

    def test_leer_preferencia_sin_qapplication_no_falla(self):
        from simulation import vsync
        self.assertIsInstance(vsync.leer_preferencia_guardada(), bool)

    def test_ajustes_habilita_vsync_y_pone_los_tips_cortos(self):
        from config.settings_store import SettingsStore
        from ui.settings_window import SettingsWindow
        from ui.theme_manager import ThemeManager
        store = SettingsStore("RPSDesignTest", "T" + uuid.uuid4().hex[:8])
        d = SettingsWindow(None, store=store, theme_manager=ThemeManager(APP))
        chk = d.w("chkVSync", QtWidgets.QCheckBox)
        self.assertTrue(chk.isEnabled())
        self.assertEqual(chk.toolTip(), ayuda.tooltip("chkVSync"))
        self.assertEqual(d.w("chkSimulacionPorContacto").toolTip(), ayuda.tooltip("chkSimulacionPorContacto"))
        self.assertEqual(d.w("spinCRFVideo").toolTip(), ayuda.tooltip("spinCRFVideo"))
        self.assertEqual(d.w("lblColorTecnicoAyuda", QtWidgets.QLabel).text(), ayuda.tooltip("lblColorTecnicoAyuda"))
        store.qs.clear()

    def test_ventana_de_sistema_muestra_estado_vsync(self):
        from config.settings_model import SettingsState
        from simulation import vsync
        from ui.ajustes_runtime import runtime
        from ui.epi_hipo_window import VentanaEpitrocoidal
        from widgets.pg_helpers import configurar_pyqtgraph
        configurar_pyqtgraph(False, True)
        tmp = tempfile.TemporaryDirectory()
        os.environ["RPS_DATA_DIR"] = tmp.name
        antes = runtime.estado
        runtime.estado = SettingsState()
        runtime.estado.general.restaurar_sesion = False
        try:
            w = VentanaEpitrocoidal()
            self.assertFalse(w._lbl_vsync.isVisibleTo(w))                    # no solicitado: oculto
            runtime.estado.simulacion.vsync_solicitado = True
            vsync.EN_VIGOR = True
            w._vsync.actualizar()
            self.assertEqual(w._vsync.diagnostico.estado, vd.REQUIERE_OPENGL)  # render por software
            self.assertTrue(w._lbl_vsync.isVisibleTo(w))
            vsync.EN_VIGOR = False                                             # pedido ahora, no al arrancar
            w._vsync.actualizar()
            self.assertEqual(w._vsync.diagnostico.estado, vd.REINICIO)
            w._pausar(); w._t_auto.stop(); w.hide()
        finally:
            vsync.EN_VIGOR = None
            runtime.estado = antes
            os.environ.pop("RPS_DATA_DIR", None)
            tmp.cleanup()


class CambioDeViewport(unittest.TestCase):
    """Regresión (Windows, 28-nov-2026): al activar OpenGL en caliente las curvas conservaban un `glstate` hijo del
    viewport destruido → «OpenGLState already deleted» en cada repintado, ~0,3 FPS y perfiles sin dibujar."""

    def test_suelta_el_estado_gl_de_las_curvas_antes_de_cambiar(self):
        import pyqtgraph as pg
        from PySide6 import QtCore
        from widgets.pg_helpers import cambiar_viewport

        class EstadoFalso(QtCore.QObject):
            def verticesChanged(self):
                self.llamado = True

        p = pg.PlotWidget()
        curva = p.plot([0, 1, 2], [0, 1, 0]).curve
        estado = EstadoFalso()
        curva.glstate = estado
        curva.sigPlotChanged.connect(estado.verticesChanged)
        cambiar_viewport(p, False)
        self.assertIsNone(curva.glstate)
        estado.llamado = False
        curva.setData([0, 1], [1, 0])                     # ya no notifica al estado viejo
        self.assertFalse(estado.llamado)

    def test_alternar_opengl_no_rompe_el_repintado(self):
        """Solo con un contexto OpenGL real (p. ej. Xvfb + Mesa); en offscreen se omite."""
        ctx = QtGui.QOpenGLContext()
        if not ctx.create():
            self.skipTest("sin contexto OpenGL en esta plataforma")
        from config.settings_model import SettingsState
        from ui.ajustes_runtime import runtime
        from ui.epi_hipo_window import VentanaEpitrocoidal
        from widgets.pg_helpers import aplicar_opengl, configurar_pyqtgraph
        configurar_pyqtgraph(False, True)
        tmp = tempfile.TemporaryDirectory()
        os.environ["RPS_DATA_DIR"] = tmp.name
        antes = runtime.estado
        runtime.estado = SettingsState()
        runtime.estado.general.restaurar_sesion = False
        w = VentanaEpitrocoidal()
        w.show()
        try:
            for activo in (True, False, True):
                self.assertTrue(aplicar_opengl(activo, w))
                for _ in range(10):                               # que las curvas se pinten en cada viewport
                    w.sim.viewport().update()
                    APP.processEvents()
                    time.sleep(0.02)
            estados = [it.glstate for it in w.sim.scene().items() if getattr(it, "glstate", None) is not None]
            self.assertTrue(estados)                              # las curvas se pintaron con OpenGL
            for gl in estados:                                    # y su estado cuelga del viewport VIGENTE
                self.assertIs(gl.parent(), w.sim.viewport())
        finally:
            aplicar_opengl(False, w)
            w._pausar(); w._t_auto.stop(); w.hide()
            runtime.estado = antes
            os.environ.pop("RPS_DATA_DIR", None)
            tmp.cleanup()

if __name__ == "__main__":
    unittest.main()
