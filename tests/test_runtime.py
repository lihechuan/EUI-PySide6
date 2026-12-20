import os
import subprocess
import sys
import unittest
import weakref
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine

from eui import initialize
from eui.component.EWindowActions import WindowActions


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def button(self, engine):
        engine.loadData(
            b"""import EUI 1.0
EButton {
    text: ELocale.language + (ETheme.dark ? "-dark" : "-light")
}""",
            QUrl(),
        )
        self.assertEqual(len(engine.rootObjects()), 1)
        return engine.rootObjects()[0]

    def test_reinitialize_preserves_services_and_settings(self):
        engine = QQmlApplicationEngine()
        services = initialize(engine, language="en", dark=True)
        button = self.button(engine)
        children = len(engine.children())
        self.assertIs(initialize(engine), services)
        self.assertEqual(len(engine.children()), children)
        self.assertEqual(button.property("text"), "en-dark")
        initialize(engine, dark=False)
        self.assertEqual(button.property("text"), "en-light")
        initialize(engine, language="zh")
        services["ETheme"].setDark(True)
        self.assertEqual(button.property("text"), "zh-dark")

    def test_engines_keep_independent_live_services(self):
        left, right = QQmlApplicationEngine(), QQmlApplicationEngine()
        first = initialize(left)
        left_button = self.button(left)
        second = initialize(right, language="en", dark=True)
        right_button = self.button(right)
        self.assertEqual(left_button.property("text"), "zh-light")
        self.assertEqual(right_button.property("text"), "en-dark")
        self.assertIsNot(first["ETheme"], second["ETheme"])
        left.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(shiboken6.isValid(left_button))
        self.assertFalse(shiboken6.isValid(first["ELocale"]))
        second["ETheme"].setDark(False)
        self.assertEqual(right_button.property("text"), "en-light")

    def test_services_do_not_keep_their_engine_alive(self):
        engine = QQmlApplicationEngine()
        services = initialize(engine)
        button = self.button(engine)
        reference = weakref.ref(engine)
        del engine
        self.assertIsNone(reference())
        self.assertFalse(shiboken6.isValid(button))
        for service in services.values():
            self.assertFalse(shiboken6.isValid(service))

    def test_additional_engines_keep_application_font(self):
        first, second = QQmlEngine(), QQmlEngine()
        initialize(first)
        previous = self.app.font()
        self.addCleanup(self.app.setFont, previous)
        custom = self.app.font()
        custom.setPixelSize(23)
        self.app.setFont(custom)
        initialize(second)
        self.assertEqual(self.app.font().pixelSize(), 23)

    def test_window_resize_validates_edges_before_calling_qt(self):
        window = QQuickWindow()
        actions = WindowActions()
        left, right = Qt.LeftEdge.value, Qt.RightEdge.value
        top, bottom = Qt.TopEdge.value, Qt.BottomEdge.value
        with patch.object(window, "startSystemResize", return_value=True) as resize:
            for edges in (0, -15, 16, 16 | top, left | right, top | bottom, top | left | right, Qt.Edge(16)):
                with self.subTest(edges=edges):
                    self.assertFalse(actions.resize(window.contentItem(), edges))
            resize.assert_not_called()
            for edges in (
                left,
                right,
                top,
                bottom,
                left | top,
                left | bottom,
                right | top,
                right | bottom,
                Qt.TopEdge,
            ):
                with self.subTest(edges=edges):
                    self.assertTrue(actions.resize(window.contentItem(), edges))
                    resize.assert_called_once_with(Qt.Edge(edges))
                    resize.reset_mock()

    def test_initialization_requires_qml_engine_and_gui_application(self):
        with self.assertRaisesRegex(TypeError, "QQmlEngine"):
            initialize(QObject())
        script = """
from PySide6.QtCore import QCoreApplication
from PySide6.QtQml import QQmlEngine
from eui import initialize
app = QCoreApplication([])
engine = QQmlEngine()
try:
    initialize(engine)
except RuntimeError as error:
    assert "QGuiApplication" in str(error)
else:
    raise AssertionError("EUI requires a GUI application")
"""
        process = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_palette_states_are_released_with_the_control(self):
        engine = QQmlEngine()
        palette = initialize(engine)["EPaletteManager"]
        control = QObject()
        first = palette.createStateObject(control, 1)
        second = palette.createStateObject(control, 2)
        self.assertIs(first, palette.createStateObject(control, 1))
        self.assertIsNot(first, second)
        shiboken6.delete(control)
        self.assertFalse(shiboken6.isValid(first))
        self.assertFalse(shiboken6.isValid(second))

    def test_qml_delegates_keep_independent_palette_states(self):
        engine = QQmlApplicationEngine()
        palette = initialize(engine)["EPaletteManager"]
        engine.loadData(
            b"""import QtQuick
Item {
    Repeater {
        model: 128

        delegate: Item {
            readonly property QtObject paletteState: EPaletteManager.createStateObject(this, 1)

            objectName: "control"
        }
    }
}""",
            QUrl(),
        )
        self.assertEqual(len(engine.rootObjects()), 1)
        root = engine.rootObjects()[0]
        controls = [item for item in root.childItems() if item.objectName() == "control"]
        self.assertEqual(len(controls), 128)
        for control in controls:
            state = control.property("paletteState")
            self.assertIs(state.parent(), control)
            self.assertIs(palette.createStateObject(control, 1), state)
        shiboken6.delete(root)
        self.assertFalse(palette._states)
