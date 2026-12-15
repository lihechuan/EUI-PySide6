from PySide6.QtCore import QUrl


def result(ok, message="", text="", **values):
    return dict(ok=ok, message=message, text=text, **values)


def local_path(url):
    url = QUrl(url)
    if url.isLocalFile():
        return "" if url.hasQuery() or url.hasFragment() else url.toLocalFile()
    return url.toString() if not url.scheme() else ""
