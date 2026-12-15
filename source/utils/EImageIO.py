from base64 import b64decode
from binascii import Error
from urllib.parse import unquote_to_bytes

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QFile, QIODevice, QSaveFile
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply

from ..utils.file_helpers import local_path


class ImageIO(QObject):
    busyChanged = Signal()
    failed = Signal(str)
    saved = Signal(QUrl)
    progress = Signal("qlonglong", "qlonglong")
    busy = Property(bool, lambda self: self._reply is not None, notify=busyChanged)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._reply = None
        self._destination = QUrl()

    def _complete(self, destination, data=b"", error=""):
        if not error:
            file = QSaveFile(local_path(destination))
            if not file.open(QIODevice.WriteOnly) or file.write(data) != len(data) or not file.commit():
                error = file.errorString()
        if self._reply is not None:
            self._reply.deleteLater()
            self._reply = None
            self.busyChanged.emit()
        if error:
            self.failed.emit(error)
            return False
        self.saved.emit(destination)
        return True

    @Slot()
    def _finish_download(self):
        reply = self._reply
        if reply is None or self.sender() is not reply:
            return
        if reply.error() == QNetworkReply.NoError:
            self._complete(self._destination, bytes(reply.readAll()))
        else:
            self._complete(self._destination, error=reply.errorString())

    @Slot(QUrl, QUrl, result=bool)
    def save(self, source, destination):
        if self.busy:
            return False
        if not local_path(destination):
            self.failed.emit("A local destination without a query or fragment is required")
            return False
        if source.scheme() == "data":
            encoded = bytes(source.toEncoded()).partition(b"#")[0]
            metadata, comma, payload = encoded.partition(b",")
            if not comma:
                self.failed.emit("Invalid data URL: missing comma")
                return False
            data = unquote_to_bytes(payload)
            if metadata.lower().endswith(b";base64"):
                data = data.translate(None, b" \t\n\f\r")
                if b"=" not in data:
                    data += b"=" * (-len(data) % 4)
                try:
                    data = b64decode(data, validate=True)
                except Error:
                    self.failed.emit("Invalid base64 data URL")
                    return False
            return self._complete(destination, data)
        if source.scheme() in ("http", "https"):
            request = QNetworkRequest(source)
            request.setTransferTimeout(60000)
            self._destination = QUrl(destination)
            self._reply = self._network.get(request)
            self._reply.downloadProgress.connect(self.progress)
            self._reply.finished.connect(self._finish_download)
            self.busyChanged.emit()
            return True
        path = ":" + source.path() if source.scheme() == "qrc" else local_path(source)
        file = QFile(path)
        if not file.open(QIODevice.ReadOnly):
            self.failed.emit(file.errorString())
            return False
        return self._complete(destination, bytes(file.readAll()))
