from math import isfinite

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtQuick import QQuickItem


class MasonryLayout(QQuickItem):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._columns = 3
        self._spacing = 12.0
        self._connections = []
        self._children_dirty = True
        self.childrenChanged.connect(self._children_changed)
        self.widthChanged.connect(self._schedule)

    @Property(int, notify=changed)
    def columns(self):
        return self._columns

    @columns.setter
    def columns(self, value):
        value = min(64, max(1, value))
        if value != self._columns:
            self._columns = value
            self.polish()
            self.changed.emit()

    @Property(float, notify=changed)
    def spacing(self):
        return self._spacing

    @spacing.setter
    def spacing(self, value):
        value = max(0.0, value) if isfinite(value) else 0.0
        if value != self._spacing:
            self._spacing = value
            self.polish()
            self.changed.emit()

    @Slot()
    def _schedule(self):
        self.polish()

    @Slot()
    def _children_changed(self):
        self._children_dirty = True
        self.polish()

    def updatePolish(self):
        children = self.childItems()
        if self._children_dirty:
            self._children_dirty = False
            for connection in self._connections:
                QObject.disconnect(connection)
            self._connections = [
                signal.connect(self._schedule)
                for child in children
                for signal in (child.heightChanged, child.implicitHeightChanged, child.visibleChanged)
            ]

        width = max(0.0, (self.width() - self.spacing * (self.columns - 1)) / self.columns)
        heights = [0.0] * self.columns
        for child in children:
            if not child.isVisible():
                continue
            child.setWidth(width)
            if child.height() <= 0:
                continue
            column = min(range(self.columns), key=heights.__getitem__)
            child.setX(column * (width + self.spacing))
            child.setY(heights[column])
            heights[column] += child.height() + self.spacing
        self.setImplicitHeight(max(0.0, max(heights) - self.spacing))
