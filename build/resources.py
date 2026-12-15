"""Build bundled resources before starting a Gallery or test process."""
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import PySide6


def data_overrides(root, directory):
    """Keep both property declarations in a wheel shared by older and newer Qt engines."""
    resource = ET.Element("RCC")
    group = ET.SubElement(resource, "qresource", prefix="/qt/qml/EUI/controls/form")
    for name in ("ETransfer", "ETreeSelect", "EUpload"):
        source = root / "source/qml/EUI/controls/form" / f"{name}.qml"
        text = source.read_text(encoding="utf-8")
        if text.count("property var data:") != 1:
            raise ValueError(f"Expected one data property in {source}")
        target = directory / f"{name}.qt612.qml"
        target.write_text(text.replace("property var data:", "override property var data:"), encoding="utf-8")
        ET.SubElement(group, "file").text = target.name
    manifest = directory / "overrides.qrc"
    ET.ElementTree(resource).write(manifest, encoding="utf-8")
    return manifest


def main():
    root = Path(__file__).resolve().parents[1]
    tool = Path(PySide6.__file__).parent / ("rcc.exe" if sys.platform == "win32" else "Qt/libexec/rcc")
    for source in (root / "source/resources.qrc", root / "example/example.qrc"):
        target = source.with_suffix(".rcc")
        temporary = target.with_suffix(f".{os.getpid()}.tmp")
        try:
            with tempfile.TemporaryDirectory() as directory:
                inputs = [source]
                if source.name == "resources.qrc":
                    inputs.append(data_overrides(root, Path(directory)))
                subprocess.run([tool, "--binary", *inputs, "-o", temporary], check=True)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
