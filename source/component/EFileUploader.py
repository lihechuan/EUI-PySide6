import json
import mimetypes
from pathlib import Path

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QFile, QIODevice
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply, QHttpMultiPart, QHttpPart

from ..utils.file_helpers import local_path


class FileUploader(QObject):
    busyChanged = Signal()
    languageChanged = Signal()
    progressChanged = Signal()
    started = Signal(QUrl)
    finished = Signal(QUrl, bool, int, str, str)
    busy = Property(bool, lambda self: self._reply is not None, notify=busyChanged)
    progress = Property(float, lambda self: self._progress, notify=progressChanged)
    language = Property(
        str,
        lambda self: self._language,
        lambda self, value: self._set_language(value),
        notify=languageChanged,
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._reply = None
        self._upload = None
        self._file = QUrl()
        self._progress = 0.0
        self._language = "zh"

    def _set_language(self, value):
        if self._language != value:
            self._language = value
            self.languageChanged.emit()

    @Slot()
    def cancel(self):
        if self._reply:
            self._reply.abort()

    @Slot(QUrl, result="QVariantMap")
    def fileInfo(self, url):
        name = local_path(url) if url.isLocalFile() else ""
        path = Path(name)
        if not name or not path.is_file():
            return dict(valid=False, readable=False, error="A local file is required")
        try:
            with path.open("rb") as stream:
                stream.read(0)
            size = path.stat().st_size
        except OSError as error:
            return dict(valid=False, readable=False, error=str(error))
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return dict(
            valid=True,
            readable=True,
            url=url.toString(),
            name=path.name,
            size=size,
            type=mime,
            mimeType=mime,
            relativePath=path.name,
        )

    @Slot(QUrl, result="QVariantList")
    def directoryFiles(self, url):
        name = local_path(url) if url.isLocalFile() else ""
        root = Path(name)
        if not name or not root.is_dir():
            return []
        files = []
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                info = self.fileInfo(QUrl.fromLocalFile(str(path)))
                info["relativePath"] = path.relative_to(root).as_posix()
                files.append(info)
        return files

    @Slot(QUrl, QUrl, result=bool)
    @Slot(QUrl, QUrl, str, result=bool)
    @Slot(QUrl, QUrl, str, "QVariantMap", result=bool)
    @Slot(QUrl, QUrl, str, "QVariantMap", "QVariantMap", result=bool)
    @Slot(QUrl, QUrl, str, "QVariantMap", "QVariantMap", str, result=bool)
    @Slot(QUrl, QUrl, str, "QVariantMap", "QVariantMap", str, bool, result=bool)
    def submit(
        self, file, endpoint, fieldName="file", headers=None, data=None, method="POST", withCredentials=False
    ):
        if self.busy:
            return False

        def reject(english, chinese):
            self.finished.emit(
                file, False, 0, "", chinese if self._language.lower().startswith("zh") else english
            )
            return False

        if not endpoint.isValid() or not endpoint.host() or endpoint.scheme() not in ("http", "https"):
            return reject(
                "A valid HTTP or HTTPS upload URL is required", "请设置有效的 HTTP 或 HTTPS 上传地址"
            )
        method = method.strip().upper()
        if method not in ("POST", "PUT", "PATCH"):
            return reject("Upload method must be POST, PUT or PATCH", "上传方法必须为 POST、PUT 或 PATCH")
        info = self.fileInfo(file)
        if not info.get("readable") or not fieldName or any(c in fieldName for c in '\r\n"\x00'):
            return reject("Invalid local file or multipart field name", "本地文件或上传字段名无效")
        if any(not name or any(c in name for c in '\r\n"\x00') for name in (data or {})):
            return reject("Invalid multipart data field name", "上传附加字段名无效")
        if any(
            not key or any(c in key + str(value) for c in "\r\n\x00")
            for key, value in (headers or {}).items()
        ):
            return reject("Invalid HTTP header", "HTTP 请求头无效")
        multipart = QHttpMultiPart(QHttpMultiPart.FormDataType)
        for name, value in (data or {}).items():
            part = QHttpPart()
            part.setHeader(QNetworkRequest.ContentDispositionHeader, f'form-data; name="{name}"')
            if isinstance(value, (dict, list, bool)):
                try:
                    value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                except (TypeError, ValueError):
                    multipart.deleteLater()
                    return reject("Invalid multipart data", "上传附加数据无效")
            part.setBody(str(value if value is not None else "").encode())
            multipart.append(part)
        upload = QFile(file.toLocalFile(), multipart)
        if not upload.open(QIODevice.ReadOnly):
            multipart.deleteLater()
            self.finished.emit(file, False, 0, "", upload.errorString())
            return False
        part = QHttpPart()
        name = Path(file.toLocalFile()).name.replace('"', "_").replace("\r", "_").replace("\n", "_")
        part.setHeader(
            QNetworkRequest.ContentDispositionHeader, f'form-data; name="{fieldName}"; filename="{name}"'
        )
        part.setHeader(QNetworkRequest.ContentTypeHeader, info["type"])
        part.setBodyDevice(upload)
        multipart.append(part)
        request = QNetworkRequest(endpoint)
        request.setTransferTimeout(60000)
        if not withCredentials:
            request.setAttribute(QNetworkRequest.CookieLoadControlAttribute, QNetworkRequest.Manual)
            request.setAttribute(QNetworkRequest.CookieSaveControlAttribute, QNetworkRequest.Manual)
        for key, value in (headers or {}).items():
            request.setRawHeader(key.encode(), str(value).encode())
        reply = self._network.sendCustomRequest(request, method.encode(), multipart)
        multipart.setParent(reply)
        self._reply = reply
        self._upload = upload
        self._file = QUrl(file)
        self._progress = 0.0
        reply.uploadProgress.connect(self._upload_progress)
        reply.finished.connect(self._finish_upload)
        self.busyChanged.emit()
        if self._reply is reply:
            self.progressChanged.emit()
        if self._reply is reply:
            self.started.emit(file)
        return True

    @Slot()
    def _finish_upload(self):
        reply = self._reply
        if reply is None or self.sender() is not reply:
            return
        self._upload.close()
        file = self._file
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) or 0
        response = bytes(reply.readAll()).decode("utf-8", errors="replace") if reply.isReadable() else ""
        success = reply.error() == QNetworkReply.NoError and 200 <= status < 300
        error = "" if success else reply.errorString()
        self._reply = None
        self._upload = None
        reply.deleteLater()
        self.busyChanged.emit()
        self.finished.emit(file, success, status, response, error)

    @Slot("qint64", "qint64")
    def _upload_progress(self, sent, total):
        if self.sender() is not self._reply:
            return
        self._progress = max(0.0, min(1.0, sent / total)) if total > 0 else 0.0
        self.progressChanged.emit()
