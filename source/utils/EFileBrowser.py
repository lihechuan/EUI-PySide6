import os
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Slot


def _canonical(url):
    if not url.isLocalFile() or url.hasQuery() or url.hasFragment():
        raise ValueError("Expected a local file URL")
    path = Path(url.toLocalFile())
    if not path.is_absolute():
        raise ValueError("Expected an absolute path")
    return path.resolve(strict=True)


class FileBrowser(QObject):
    @Slot(QUrl, QUrl, result="QVariantMap")
    def inspect(self, root, location):
        try:
            base = _canonical(root)
            path = base if location.isEmpty() else _canonical(location)
            if not base.is_dir() or not path.is_relative_to(base):
                return {}
            if path.is_file():
                with path.open("rb") as stream:
                    data = stream.read(65536)
                    truncated = bool(stream.read(1))
                binary = b"\0" in data
                return dict(file=True, url=QUrl.fromLocalFile(str(path)), binary=binary, size=path.stat().st_size,
                            truncated=truncated, text="" if binary else data.decode("utf-8", "replace"))
            if not path.is_dir():
                return {}
            entries = []
            for entry in path.iterdir():
                try:
                    if (entry.is_symlink() or not entry.resolve(strict=True).is_relative_to(base)
                            or not os.access(entry, os.R_OK) or entry.name.startswith(".")):
                        continue
                    stat = entry.stat()
                    if getattr(stat, "st_file_attributes", 0) & 2:
                        continue
                    url = QUrl.fromLocalFile(str(entry))
                    folder = entry.is_dir()
                    if folder or entry.is_file():
                        entries.append(dict(label=entry.name, id=url.toString(), url=url, directory=folder,
                                            isLeaf=not folder, size=0 if folder else stat.st_size))
                except (OSError, RuntimeError, ValueError):
                    continue
            entries.sort(key=lambda entry: (not entry["directory"], entry["label"].casefold()))
            return dict(entries=entries, path=str(path), url=QUrl.fromLocalFile(str(path)),
                        parentUrl=QUrl.fromLocalFile(str(path.parent)) if path != base else QUrl())
        except (OSError, RuntimeError, ValueError):
            return {}
