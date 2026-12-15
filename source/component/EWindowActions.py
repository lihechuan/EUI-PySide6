from PySide6.QtCore import QObject, Slot, Qt
from PySide6.QtGui import QWindow
from PySide6.QtQuick import QQuickItem


def window_for(item):
    if isinstance(item, QWindow):
        return item
    if isinstance(item, QQuickItem):
        return item.window()
    return item.property("window") if item else None


class WindowActions(QObject):
    @Slot(QQuickItem, result=bool)
    def move(self, item):
        window = window_for(item)
        return bool(window and window.startSystemMove())

    @Slot(QQuickItem, int, result=bool)
    def resize(self, item, edges):
        window = window_for(item)
        if isinstance(edges, Qt.Edge):
            edges = edges.value
        vertical = (Qt.TopEdge | Qt.BottomEdge).value
        horizontal = (Qt.LeftEdge | Qt.RightEdge).value
        if (
            not window
            or not edges
            or edges & ~(vertical | horizontal)
            or edges & vertical == vertical
            or edges & horizontal == horizontal
        ):
            return False
        return window.startSystemResize(Qt.Edge(edges))

    @Slot(QQuickItem)
    def close(self, item):
        window = window_for(item)
        if window:
            window.close()

    @Slot(QQuickItem)
    def minimize(self, item):
        window = window_for(item)
        if window:
            window.showMinimized()

    @Slot(QQuickItem)
    def toggleMaximized(self, item):
        window = window_for(item)
        if window:
            if window.visibility() in (QWindow.Maximized, QWindow.FullScreen):
                window.showNormal()
            else:
                window.showMaximized()

    @Slot(QQuickItem)
    def toggleFullScreen(self, item):
        window = window_for(item)
        if window:
            if window.visibility() in (QWindow.Maximized, QWindow.FullScreen):
                window.showNormal()
            else:
                window.showFullScreen()
