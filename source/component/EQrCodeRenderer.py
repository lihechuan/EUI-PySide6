from itertools import chain, groupby

from PySide6.QtCore import Property, QRectF, Slot
from PySide6.QtGui import QColor, QPainter

from ..utils.qt import qt_property
from .PaintedItem import PaintedItem


def _penalty(matrix):
    # Score the actual format bits and include the light border when looking for
    # 1:1:3:1:1 finder patterns, matching the other EUI renderers.
    size = len(matrix)
    score = 0
    for line in chain(matrix, zip(*matrix)):
        runs = [len(list(group)) for _, group in groupby(line)]
        score += sum(run - 2 for run in runs if run >= 5)
        if line[0]:
            runs.insert(0, 0)
        if line[-1]:
            runs.append(0)
        runs[0] += size
        runs[-1] += size
        for i in range(1, len(runs) - 5, 2):
            unit = runs[i]
            if runs[i + 1:i + 5] != [unit, unit * 3, unit, unit]:
                continue
            left, right = runs[i - 1], runs[i + 5]
            if min(left, right) >= unit:
                score += 40 * ((left >= unit * 4) + (right >= unit * 4))

    for row, following in zip(matrix, matrix[1:]):
        score += 3 * sum(a == b == c == d for a, b, c, d in zip(row, row[1:], following, following[1:]))
    count = size * size
    dark = sum(map(sum, matrix))
    return score + 10 * ((abs(20 * dark - 10 * count) - 1) // count)


class QrCodeRenderer(PaintedItem):
    text = qt_property(str, "text", "", notify=PaintedItem.changed, hook="_encode")
    color = qt_property(QColor, "color", QColor("black"), notify=PaintedItem.changed)
    backgroundColor = qt_property(QColor, "backgroundColor", QColor("white"), notify=PaintedItem.changed)
    valid = Property(bool, lambda self: bool(self._matrix), notify=PaintedItem.changed)
    modules = Property(int, lambda self: len(self._matrix), notify=PaintedItem.changed)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAntialiasing(False)
        self._matrix = []
        self._quiet_zone = 4
        self._correction = 1

    @Property(int, notify=PaintedItem.changed)
    def quietZone(self):
        return self._quiet_zone

    @quietZone.setter
    def quietZone(self, value):
        value = min(32, max(4, value))
        if self._quiet_zone != value:
            self._quiet_zone = value
            self.update()
            self.changed.emit()

    @Property(int, notify=PaintedItem.changed)
    def errorCorrection(self):
        return self._correction

    @errorCorrection.setter
    def errorCorrection(self, value):
        value = min(3, max(0, value))
        if self._correction != value:
            self._correction = value
            self._encode()
            self.update()
            self.changed.emit()

    def _encode(self):
        from qrcode import QRCode, constants, util

        self._matrix = []
        data = self.text.encode("utf-8")
        if not data or len(data) > 2953:
            return

        levels = (constants.ERROR_CORRECT_L, constants.ERROR_CORRECT_M,
                  constants.ERROR_CORRECT_Q, constants.ERROR_CORRECT_H)
        # Use a single UTF-8 byte segment. Increase correction only if it fits
        # without changing the smallest version that meets the requested level.
        for version in range(1, 41):
            bits = 4 + util.length_in_bits(util.MODE_8BIT_BYTE, version) + len(data) * 8
            if bits <= util.BIT_LIMIT_TABLE[levels[self.errorCorrection]][version]:
                break
        else:
            return
        level = next(ec for ec in reversed(levels) if bits <= util.BIT_LIMIT_TABLE[ec][version])
        qr = QRCode(version=version, error_correction=level, border=0)
        qr.add_data(util.QRData(data, mode=util.MODE_8BIT_BYTE))
        best = None
        for mask in range(8):
            qr.mask_pattern = mask
            qr.make(fit=False)
            matrix = qr.get_matrix()
            score = _penalty(matrix)
            if best is None or score < best:
                self._matrix = matrix
                best = score

    @Slot(int, int, result=bool)
    def moduleAt(self, x, y):
        return bool(0 <= y < len(self._matrix) and 0 <= x < len(self._matrix) and self._matrix[y][x])

    def paint(self, painter):
        painter.fillRect(self.boundingRect(), self.backgroundColor)
        if not self._matrix:
            return
        quiet = self.quietZone
        size = self.modules + quiet * 2
        scale = min(self.width(), self.height()) / size
        left, top = (self.width() - size * scale) / 2, (self.height() - size * scale) / 2
        painter.setRenderHint(QPainter.Antialiasing, False)
        for y, row in enumerate(self._matrix):
            for x, active in enumerate(row):
                if active:
                    painter.fillRect(QRectF(left + (x + quiet) * scale, top + (y + quiet) * scale, scale, scale), self.color)
