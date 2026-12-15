from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from sys import is_finalizing

import shiboken6
from PIL import Image, ImageMath
from PySide6.QtCore import QObject, Property, QRectF, QSize, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath
from PySide6.QtQuick import QQuickItem, QQuickWindow

from ..utils.qt import qt_property
from .PaintedItem import PaintedItem


_CAPTURE_LIMIT = 512
_PREMULTIPLIED = QImage.Format_ARGB32_Premultiplied
_BLUR_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="EUI-backdrop")


def _noise_texture():
    pixels = bytearray(64 * 64)
    seed = 1
    for index in range(len(pixels)):
        seed = (seed * 1664525 + 1013904223) & 0xFFFFFFFF
        pixels[index] = seed >> 24
    return QImage(pixels, 64, 64, 64, QImage.Format_Grayscale8).convertToFormat(QImage.Format_RGB32)


def _box_rows(image, radius):
    # Lay out the four premultiplied channels side by side and extend the end rows.
    width, height = image.size
    stride = width * 4
    channels = Image.frombytes("L", (stride, height), image.tobytes())
    padded = Image.new("L", (stride, height + 2 * radius))
    padded.paste(channels, (0, radius))
    for source_y, dest_y in ((0, 0), (height - 1, height + radius)):
        edge = channels.crop((0, source_y, stride, source_y + 1))
        padded.paste(edge.resize((stride, radius), Image.Resampling.NEAREST), (0, dest_y))

    # Build sums of adjacent rows by doubling the span. Integer division at each
    # pass matches EImageEffects; Pillow's BoxBlur rounds the average instead.
    rows = padded.convert("I")
    sums = rows
    span = 1
    count = 2 * radius + 1
    for bit in bin(count)[3:]:
        sums = _add_rows(sums, sums, span)
        span *= 2
        if bit == "1":
            sums = _add_rows(sums, rows, span)
            span += 1
    if hasattr(ImageMath, "lambda_eval"):
        average = ImageMath.lambda_eval(lambda args: args["sums"] / count, sums=sums)
    else:
        average = ImageMath.eval("sums / count", sums=sums, count=count)
    return Image.frombytes("RGBA", image.size, average.convert("L").tobytes())


def _add_rows(first, second, offset):
    width = first.width
    height = second.height - offset
    a = first.crop((0, 0, width, height))
    b = second.crop((0, offset, width, offset + height))
    if hasattr(ImageMath, "lambda_eval"):
        return ImageMath.lambda_eval(lambda args: args["a"] + args["b"], a=a, b=b)
    return ImageMath.eval("a + b", a=a, b=b)


def _blur(image, radius):
    size = image.width(), image.height()
    pixels = Image.frombytes("RGBA", size, bytes(image.constBits()))
    pass_radius = max(1, min(radius, 64) // 2)
    for _ in range(3):
        across = _box_rows(pixels.transpose(Image.Transpose.TRANSPOSE), pass_radius)
        pixels = _box_rows(across.transpose(Image.Transpose.TRANSPOSE), pass_radius)
    return QImage(pixels.tobytes(), *size, size[0] * 4, _PREMULTIPLIED).copy()


def _number(kind, name, default, maximum, recapture=False):
    def get(item):
        return item._values.get(name, default)

    def set_value(item, value):
        value = min(maximum, max(0, value)) if isfinite(value) else 0
        if value != get(item):
            item._values[name] = value
            if recapture:
                item.refresh()
            item.update()
            item.changed.emit()

    return Property(kind, get, set_value, notify=PaintedItem.changed)


class BackdropRenderer(PaintedItem):
    readyChanged = Signal()
    live = qt_property(bool, "live", False, notify=PaintedItem.changed, hook="_update_timer")
    radius = _number(float, "radius", 8.0, float("inf"))
    blurRadius = _number(int, "blurRadius", 32, 128, recapture=True)
    tintColor = qt_property(QColor, "tintColor", QColor(), notify=PaintedItem.changed)
    tintOpacity = _number(float, "tintOpacity", 0.7, 1)
    noiseOpacity = _number(float, "noiseOpacity", 0.025, 1)
    ready = Property(bool, lambda self: not self._image.isNull(), notify=readyChanged)
    _noise = _noise_texture()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image = QImage()
        self._grab = None
        self._worker = None
        self._source = None
        self._source_connections = []
        self._window_connections = []
        self._region = QRectF()
        self._revision = 0
        self._dirty = False
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._capture)
        self._queued = QTimer(self)
        self._queued.setSingleShot(True)
        self._queued.timeout.connect(self._capture)
        for signal in (self.xChanged, self.yChanged, self.widthChanged, self.heightChanged):
            signal.connect(self.refresh)
        self.visibleChanged.connect(self._update_timer)
        self.windowChanged.connect(self._connect_window)
        self._connect_window(self.window())

    def _set_source(self, source):
        if source is self or (source is not None and source.isAncestorOf(self)):
            source = None
        if source is self._source:
            return
        for connection in self._source_connections:
            QObject.disconnect(connection)
        self._source_connections = []
        self._source = source
        if source is not None:
            self._source_connections = [
                source.widthChanged.connect(self.refresh),
                source.heightChanged.connect(self.refresh),
                source.windowChanged.connect(self._update_timer),
                source.destroyed.connect(self._source_destroyed),
            ]
        self._reset_image()

    sourceItem = Property(QQuickItem, lambda self: self._source, _set_source, notify=PaintedItem.changed)

    @Slot()
    def _source_destroyed(self):
        # Shiboken can emit destroyed while Python is clearing the worker and Qt signal wrappers.
        if is_finalizing():
            return
        self._source = None
        self._source_connections = []
        self._reset_image()

    def _reset_image(self):
        if self._grab is not None:
            self._grab.ready.disconnect(self._captured)
            self._grab = None
        if self._worker is not None and self._worker.cancel():
            self._worker = None
        self._image = QImage()
        self.refresh()
        self._update_timer()
        self.update()
        self.readyChanged.emit()
        if shiboken6.isValid(self):
            self.changed.emit()

    @Slot(QQuickWindow)
    def _connect_window(self, window):
        for connection in self._window_connections:
            QObject.disconnect(connection)
        self._window_connections = []
        if window:
            self._window_connections = [
                window.afterAnimating.connect(self._check_region),
                window.visibleChanged.connect(self._update_timer),
            ]
        self._update_timer()

    @Slot()
    def _update_timer(self):
        if self.live and self.isVisible() and self.window() and self.window().isVisible() and self._source:
            self._timer.start()
        else:
            self._timer.stop()
        if self.isVisible():
            self.refresh()

    @Slot()
    def _check_region(self):
        if self._source is not None and self.isVisible():
            if self._source.isAncestorOf(self):
                self._set_source(None)
            elif self.mapRectToItem(self._source, self.boundingRect()) != self._region:
                self.refresh()

    @Slot()
    def refresh(self):
        self._dirty = True
        self._revision += 1
        self._queued.start(0)

    @Slot()
    def _capture(self):
        if self._worker is not None:
            if self._worker.done():
                worker, self._worker = self._worker, None
                self._finished(self._working_revision, worker.result())
            else:
                self._queued.start(8)
            return
        source = self._source
        if (
            self._grab is not None
            or source is None
            or not self.isVisible()
            or not self.window()
            or not self.window().isVisible()
            or not source.window()
            or not source.window().isVisible()
            or min(self.width(), self.height(), source.width(), source.height()) <= 0
        ):
            return
        if source.isAncestorOf(self):
            self._set_source(None)
            return
        size = source.width(), source.height()
        scale = min(1.0, _CAPTURE_LIMIT / max(size))
        grab_size = QSize(*(max(1, int(length * scale + 0.5)) for length in size))
        self._grab = source.grabToImage(grab_size)
        if self._grab:
            self._dirty = False
            self._region = self.mapRectToItem(source, self.boundingRect())
            self._capture_state = size, scale, int(self.blurRadius * scale + 0.5), self._revision
            self._grab.ready.connect(self._captured)

    @Slot()
    def _captured(self):
        if self._grab is None:
            return
        captured = self._grab.image()
        self._grab = None
        size, scale, radius, revision = self._capture_state
        if revision != self._revision:
            self._queued.start(0)
            return
        region = self._region
        longest = max(region.width(), region.height())
        output_scale = min(scale, _CAPTURE_LIMIT / longest) if longest > 0 else scale
        image = QImage(
            max(1, int(region.width() * output_scale + 0.5)),
            max(1, int(region.height() * output_scale + 0.5)),
            _PREMULTIPLIED,
        )
        image.fill(Qt.transparent)
        sx, sy = captured.width() / size[0], captured.height() / size[1]
        crop = QRectF(region.x() * sx, region.y() * sy, region.width() * sx, region.height() * sy)
        with QPainter(image) as painter:
            painter.drawImage(QRectF(image.rect()), captured, crop)
        if radius:
            # The worker owns only image data. Its result can outlive the renderer or the QML engine.
            self._working_revision = revision
            self._worker = _BLUR_POOL.submit(_blur, image, radius)
            self._queued.start(8)
        else:
            self._finished(revision, image)

    def _finished(self, revision, image):
        if self._dirty:
            self._queued.start(0)
        if self._source is not None and revision == self._revision:
            self._image = image
            self.update()
            self.readyChanged.emit()

    def paint(self, painter):
        bounds = self.boundingRect()
        if bounds.isEmpty():
            return
        painter.save()
        path = QPainterPath()
        path.addRoundedRect(bounds, self.radius, self.radius)
        painter.setClipPath(path)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self._image.isNull():
            painter.drawImage(bounds, self._image)
        painter.setOpacity(self.tintOpacity)
        painter.fillRect(bounds, self.tintColor)
        painter.setOpacity(self.noiseOpacity)
        painter.fillRect(bounds, QBrush(self._noise))
        painter.restore()
