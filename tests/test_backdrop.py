import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

import shiboken6
from PIL import Image
from PySide6.QtCore import QSizeF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtQuick import QQuickItem, QQuickPaintedItem, QQuickWindow
from PySide6.QtTest import QSignalSpy

from eui.component.EBackdropRenderer import BackdropRenderer, _blur, _box_rows


class SolidItem(QQuickPaintedItem):
    def __init__(self, color, parent):
        super().__init__(parent)
        self.color = QColor(color)
        self.setSize(QSizeF(40, 40))

    def paint(self, painter):
        painter.fillRect(self.boundingRect(), self.color)


class BackdropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_effect_bounds(self):
        renderer = BackdropRenderer()
        for name, value, expected in (
            ("blurRadius", -2, 0),
            ("blurRadius", 200, 128),
            ("radius", -1.0, 0.0),
            ("radius", float("inf"), 0.0),
            ("noiseOpacity", 2.0, 1.0),
            ("tintOpacity", float("nan"), 0.0),
        ):
            with self.subTest(property=name, value=value):
                setattr(renderer, name, value)
                self.assertEqual(getattr(renderer, name), expected)

    def test_box_rows_preserve_channel_boundaries(self):
        rows = [(255, 0, y, 255 - y) for y in range(96)]
        source = Image.new("RGBA", (1, len(rows)))
        source.putdata(rows)
        for radius in range(1, 33):
            result = _box_rows(source, radius)
            padded = [rows[0]] * radius + rows + [rows[-1]] * radius
            for y in range(len(rows)):
                window = padded[y:y + 2 * radius + 1]
                expected = tuple(sum(channel) // len(window) for channel in zip(*window))
                self.assertEqual(result.getpixel((0, y)), expected)

    def test_premultiplied_box_passes(self):
        source = QImage(7, 5, QImage.Format_ARGB32_Premultiplied)
        for y in range(source.height()):
            for x in range(source.width()):
                source.setPixelColor(x, y, QColor(x * 40, y * 50, x + 3 * y, (x * 41 + y * 9) % 256))
        for radius in (1, 8, 48, 64, 128):
            with self.subTest(radius=radius):
                step = max(1, min(radius, 64) // 2)
                pixels = bytes(source.constBits())
                for _ in range(3):
                    for dx, dy in ((1, 0), (0, 1)):

                        def sample(x, y, c):
                            x = min(6, max(0, x))
                            y = min(4, max(0, y))
                            return pixels[4 * (7 * y + x) + c]

                        pixels = bytes(
                            sum(sample(x + d * dx, y + d * dy, c) for d in range(-step, step + 1))
                            // (2 * step + 1)
                            for y in range(5)
                            for x in range(7)
                            for c in range(4)
                        )
                result = _blur(source, radius)
                self.assertEqual(bytes(result.constBits()), pixels)

    def test_tint_alpha_and_noise(self):
        renderer = BackdropRenderer()
        renderer.setSize(QSizeF(64, 64))
        renderer.radius = 0
        renderer.tintColor = QColor(64, 144, 208, 128)
        renderer.tintOpacity = 0.5
        renderer.noiseOpacity = 0
        canvas = QImage(64, 64, QImage.Format_ARGB32_Premultiplied)
        canvas.fill(Qt.transparent)
        with QPainter(canvas) as painter:
            renderer.paint(painter)
        self.assertEqual(canvas.pixelColor(32, 32).alpha(), 64)
        renderer.noiseOpacity = 1
        with QPainter(canvas) as painter:
            renderer.paint(painter)
        seed = 1
        for y in range(64):
            for x in range(64):
                seed = (1664525 * seed + 1013904223) & 0xFFFFFFFF
                shade = seed >> 24
                self.assertEqual(canvas.pixelColor(x, y), QColor(shade, shade, shade))

    def test_invalid_source_and_outdated_frame(self):
        parent = QQuickItem()
        renderer = BackdropRenderer(parent)
        for source in (renderer, parent):
            renderer.sourceItem = source
            self.assertIsNone(renderer.sourceItem)
        first, second = QQuickItem(), QQuickItem()
        renderer.sourceItem = first
        old_revision = renderer._revision
        image = QImage(8, 8, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.red)
        renderer._finished(old_revision, image)
        self.assertTrue(renderer.ready)
        renderer.sourceItem = second
        self.assertFalse(renderer.ready)
        renderer._finished(old_revision, image)
        self.assertFalse(renderer.ready)
        renderer._finished(renderer._revision, image)
        self.assertTrue(renderer.ready)
        changes = QSignalSpy(renderer.readyChanged)
        shiboken6.delete(second)
        self.assertIsNone(renderer.sourceItem)
        self.assertFalse(renderer.ready)
        self.assertEqual(changes.count(), 1)

    def test_replace_source_during_blur(self):
        started = threading.Event()
        release = threading.Event()

        def delayed_blur(image, radius):
            started.set()
            release.wait(4)
            return _blur(image, radius)

        def wait_until(condition):
            deadline = time.monotonic() + 3
            while not condition() and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.002)
            self.assertTrue(condition())

        window = QQuickWindow()
        window.resize(40, 40)
        first = SolidItem("red", window.contentItem())
        second = SolidItem("blue", window.contentItem())
        surface = BackdropRenderer(window.contentItem())
        surface.setSize(QSizeF(40, 40))
        surface.radius = surface.tintOpacity = surface.noiseOpacity = 0
        window.show()
        try:
            with patch("eui.component.EBackdropRenderer._blur", delayed_blur):
                surface.sourceItem = first
                wait_until(started.is_set)
                surface.sourceItem = second
                surface.blurRadius = 0
                release.set()
                wait_until(lambda: surface.ready)
                self.assertEqual(surface._image.pixelColor(20, 20), QColor("blue"))
                shiboken6.delete(second)
                self.assertFalse(surface.ready)
        finally:
            release.set()
            window.close()

    def test_exit_during_blur(self):
        for target in ("quit", "source", "renderer", "window"):
            with self.subTest(target=target):
                result = subprocess.run(
                    [sys.executable, __file__, "--exit-during-blur", target],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Traceback", result.stderr)


def exit_during_blur(target):
    app = QGuiApplication([])
    window = QQuickWindow()
    window.resize(40, 40)
    source = SolidItem("red", window.contentItem())
    renderer = BackdropRenderer(window.contentItem())
    renderer.setSize(QSizeF(40, 40))
    renderer.sourceItem = source
    started = threading.Event()
    exiting = threading.Event()

    def blur_while_closing(image, radius):
        started.set()
        exiting.wait(4)
        return _blur(image, radius)

    def close():
        if started.is_set():
            timer.stop()
            if target != "quit":
                shiboken6.delete({"source": source, "renderer": renderer, "window": window}[target])
            app.quit()

    timer = QTimer()
    timer.timeout.connect(close)
    timer.start(5)
    with patch("eui.component.EBackdropRenderer._blur", blur_while_closing):
        window.show()
        QTimer.singleShot(3000, lambda: app.exit(1))
        code = app.exec()
        exiting.set()
        return code


if __name__ == "__main__":
    if sys.argv[1:2] == ["--exit-during-blur"]:
        sys.exit(exit_during_blur(sys.argv[2]))
    unittest.main()
