from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QObject, Property, QSizeF, QUrl, Slot
from PySide6.QtPdf import QPdfDocument


class PdfPages(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._document = QPdfDocument(self)

    supported = Property(bool, lambda self: True, constant=True)

    @Slot(QUrl, result=int)
    def open(self, file):
        self._document.close()
        path = file.toLocalFile()
        if (not file.isLocalFile() or file.hasQuery() or file.hasFragment()
                or not path.lower().endswith(".pdf") or not Path(path).is_file()):
            return 0
        self._document.load(path)
        return self._document.pageCount()

    @Slot(int, result=QSizeF)
    def size(self, page):
        return self._document.pagePointSize(page - 1) if 0 < page <= self._document.pageCount() else QSizeF()

    @Slot(int, int, result=str)
    def image(self, page, width):
        points = self.size(page)
        if points.isEmpty() or width <= 0:
            return ""
        scale = min(min(width, 2400) / points.width(), 3200 / points.height())
        image = self._document.render(page - 1, (points * scale).toSize())
        buffer = QBuffer()
        if image.isNull() or not buffer.open(QIODevice.WriteOnly) or not image.save(buffer, "PNG"):
            return ""
        return "data:image/png;base64," + bytes(buffer.data().toBase64()).decode("ascii")

    @Slot(str, result="QVariantList")
    def search(self, text):
        if not text:
            return []
        term = text.casefold()
        return [page + 1 for page in range(self._document.pageCount())
                if term in self._document.getAllText(page).text().casefold()]
