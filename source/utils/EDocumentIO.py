import io
import math
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QObject, QRect, QRectF, QSaveFile, QSizeF, Qt, QUrl, Slot
from PySide6.QtGui import (QAbstractTextDocumentLayout, QPalette, QColor, QFont, QGuiApplication, QImage, QPageSize, QPainter, QPdfWriter,
                           QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat, QTextFrameFormat,
                           QTextTable, QTextTableFormat)
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo

_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
_PREFIX = "{" + _WORD + "}"
_WIDTH, _HEIGHT = 794, 1123
_X, _Y = 56, 68
_BODY = _WIDTH - _X * 2, _HEIGHT - _Y * 2


def _path(url, suffix):
    if (not url.isLocalFile() or url.hasQuery() or url.hasFragment()
            or not url.toLocalFile().lower().endswith(suffix)):
        raise ValueError("Expected a local document")
    return Path(url.toLocalFile())


class _PrintDocument(QTextDocument):
    def loadResource(self, resource_type, url):
        return None


def _draw(painter, document, content, page):
    painter.save()
    painter.setPen(QColor(80, 87, 98))
    font = QFont()
    font.setPixelSize(13)
    painter.setFont(font)
    align = Qt.AlignVCenter
    width, height = _BODY
    painter.drawText(QRect(_X, 18, width, 30), align, content.get("header", ""))
    painter.drawText(QRect(_X, _HEIGHT - 50, width - 95, 30), align, content.get("footer", ""))
    painter.drawText(QRect(_X, _HEIGHT - 50, width, 30), align | Qt.AlignRight, f"{page} / {document.pageCount()}")
    origin = (page - 1) * height
    painter.translate(_X, _Y - origin)
    clip = QRectF(0, origin, width, height)
    painter.setClipRect(clip)
    context = QAbstractTextDocumentLayout.PaintContext()
    context.clip = clip.adjusted(0, 0.01, 0, -0.01)
    context.palette.setColor(QPalette.Text, Qt.black)
    context.palette.setColor(QPalette.Base, Qt.white)
    document.documentLayout().draw(painter, context)
    painter.restore()


def _print(device, document, content):
    device.setPageSize(QPageSize(QPageSize.A4))
    device.setPageMargins(QMarginsF())
    painter = QPainter()
    if not painter.begin(device):
        return False
    ok = True
    try:
        for page in range(1, document.pageCount() + 1):
            if page > 1 and not device.newPage():
                ok = False
                break
            scale = min(device.width() / _WIDTH, device.height() / _HEIGHT)
            painter.save()
            painter.scale(scale, scale)
            _draw(painter, document, content, page)
            painter.restore()
    finally:
        ok = painter.end() and ok
    return ok


def _xml(element):
    return ET.tostring(element, encoding="utf-8", xml_declaration=True)


def _root(name):
    return ET.Element("w:" + name, {"xmlns:w": _WORD, "xmlns:r": _RELS})


def _run(parent, text, fmt):
    run = ET.SubElement(parent, "w:r")
    attrs = ET.SubElement(run, "w:rPr")
    if fmt.fontWeight() >= QFont.Bold:
        ET.SubElement(attrs, "w:b")
    if fmt.fontItalic():
        ET.SubElement(attrs, "w:i")
    if fmt.fontUnderline():
        ET.SubElement(attrs, "w:u", {"w:val": "single"})
    if fmt.fontStrikeOut():
        ET.SubElement(attrs, "w:strike")
    if fmt.fontPointSize() > 0:
        ET.SubElement(attrs, "w:sz", {"w:val": str(round(fmt.fontPointSize() * 2))})
    if fmt.foreground().style() == Qt.SolidPattern:
        ET.SubElement(attrs, "w:color", {"w:val": fmt.foreground().color().name()[1:]})
    for i, line in enumerate(text.split("\u2028")):
        if i:
            ET.SubElement(run, "w:br")
        ET.SubElement(run, "w:t", {"xml:space": "preserve"}).text = line


def _write_paragraph(body, block):
    if block.textList() or "\ufffc" in block.text():
        raise ValueError("Unsupported block")
    paragraph = ET.SubElement(body, "w:p")
    attrs = ET.SubElement(paragraph, "w:pPr")
    alignment = block.blockFormat().alignment()
    align = ("center" if alignment & Qt.AlignHCenter else "right" if alignment & Qt.AlignRight
             else "both" if alignment & Qt.AlignJustify else "left")
    ET.SubElement(attrs, "w:jc", {"w:val": align})
    if block.blockFormat().pageBreakPolicy() & QTextFormat.PageBreak_AlwaysBefore:
        ET.SubElement(attrs, "w:pageBreakBefore")
    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        _run(paragraph, fragment.text(), fragment.charFormat())
        it += 1


def _write_table(body, table):
    grid = ET.SubElement(body, "w:tbl")
    borders = ET.SubElement(ET.SubElement(grid, "w:tblPr"), "w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        ET.SubElement(borders, "w:" + edge, {"w:val": "single", "w:sz": "4"})
    columns = ET.SubElement(grid, "w:tblGrid")
    for _ in range(table.columns()):
        ET.SubElement(columns, "w:gridCol", {"w:w": str(9000 // table.columns())})
    for row in range(table.rows()):
        tr = ET.SubElement(grid, "w:tr")
        for col in range(table.columns()):
            cell = table.cellAt(row, col)
            if cell.column() != col:
                continue
            tc = ET.SubElement(tr, "w:tc")
            if cell.columnSpan() > 1 or cell.rowSpan() > 1:
                props = ET.SubElement(tc, "w:tcPr")
                if cell.columnSpan() > 1:
                    ET.SubElement(props, "w:gridSpan", {"w:val": str(cell.columnSpan())})
                if cell.rowSpan() > 1:
                    ET.SubElement(props, "w:vMerge", {"w:val": "restart" if cell.row() == row else "continue"})
            if cell.row() != row:
                ET.SubElement(tc, "w:p")
                continue
            it = cell.begin()
            while it != cell.end():
                if it.currentFrame() is not None:
                    raise ValueError("Nested tables are unsupported")
                _write_paragraph(tc, it.currentBlock())
                it += 1


def _write_package(content):
    doc = _PrintDocument()
    doc.setHtml(content["html"])
    root = _root("document")
    body = ET.SubElement(root, "w:body")
    after_table = False
    cells = 0
    it = doc.rootFrame().begin()
    while not it.atEnd():
        frame = it.currentFrame()
        if frame is not None:
            if not isinstance(frame, QTextTable) or not 1 <= frame.columns() <= 63:
                raise ValueError("Unsupported table")
            cells += frame.columns() * frame.rows()
            if cells > 10000:
                raise ValueError("Too many cells")
            _write_table(body, frame)
            after_table = True
        else:
            block = it.currentBlock()
            if not after_table or block.text() or block.blockFormat().pageBreakPolicy():
                _write_paragraph(body, block)
            after_table = False
        it += 1
    document = io.BytesIO()
    with zipfile.ZipFile(document, "w", zipfile.ZIP_DEFLATED) as archive:
        types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
        ET.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
        ET.SubElement(types, "Default", Extension="xml", ContentType="application/xml")
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml."
        ET.SubElement(types, "Override", PartName="/word/document.xml", ContentType=mime + "document.main+xml")
        rels = ET.Element("Relationships", xmlns=_PACKAGE)
        ET.SubElement(rels, "Relationship", Id="doc", Target="word/document.xml", Type=_RELS + "/officeDocument")
        archive.writestr("_rels/.rels", _xml(rels))
        rels = ET.Element("Relationships", xmlns=_PACKAGE)
        section = ET.SubElement(body, "w:sectPr")
        for part, tag in (("header", "hdr"), ("footer", "ftr")):
            band = _root(tag)
            _run(ET.SubElement(band, "w:p"), content.get(part, ""), QTextCharFormat())
            filename = part + "1.xml"
            archive.writestr("word/" + filename, _xml(band))
            ET.SubElement(types, "Override", PartName="/word/" + filename, ContentType=mime + part + "+xml")
            ET.SubElement(section, "w:" + part + "Reference", {"w:type": "default", "r:id": part})
            ET.SubElement(rels, "Relationship", Id=part, Target=filename, Type=_RELS + "/" + part)
        ET.SubElement(section, "w:pgSz", {"w:w": "11906", "w:h": "16838"})
        data = _xml(root)
        if len(data) > 4194304:
            raise ValueError("Document too large")
        ET.fromstring(data)
        archive.writestr("word/document.xml", data)
        archive.writestr("[Content_Types].xml", _xml(types))
        archive.writestr("word/_rels/document.xml.rels", _xml(rels))
    return document.getvalue()


def _table_grids(root):
    grids = []
    total = 0
    unsupported = {_PREFIX + tag for tag in ("tbl", "hMerge", "gridBefore", "gridAfter")}
    for table in root.iter(_PREFIX + "tbl"):
        if any(node is not table and node.tag in unsupported for node in table.iter()):
            return []
        rows = table.findall(_PREFIX + "tr")
        if not rows:
            return []
        columns = 0
        cells = []
        starts = {}
        for y, row in enumerate(rows):
            x = 0
            for cell in row.findall(_PREFIX + "tc"):
                span = cell.find(_PREFIX + "tcPr/" + _PREFIX + "gridSpan")
                width = span.get(_PREFIX + "val", "") if span is not None else "1"
                if not width.isdecimal() or len(width) > 9 or not 1 <= int(width) <= 63 - x:
                    return []
                width = int(width)
                total += width
                if total > 10000:
                    return []
                merge = cell.find(_PREFIX + "tcPr/" + _PREFIX + "vMerge")
                area = [y, x, 1, width]
                if merge is None:
                    starts.pop(x, None)
                elif merge.get(_PREFIX + "val") == "restart":
                    starts[x] = area
                elif merge.get(_PREFIX + "val") in (None, "", "continue"):
                    origin = starts.get(x)
                    if not origin or origin[3] != width or origin[0] + origin[2] != y:
                        return []
                    origin[2] += 1
                    area[2] = 0
                else:
                    return []
                cells.append(area)
                x += width
            if not x or (y and columns != x):
                return []
            columns = x
        grids.append((len(rows), columns, cells))
    return grids


def _body_nodes(element, depth=1):
    if depth > 96:
        raise ValueError("Document too deep")
    yield element
    for child in element:
        yield from _body_nodes(child, depth + 1)
    if element.tag == _PREFIX + "tbl":
        yield None


def _read_body(root):
    document = QTextDocument()
    cursor = QTextCursor(document)
    fmt = QTextCharFormat()
    partial = False
    first = True
    table = None
    grids = iter(_table_grids(root))
    for element in _body_nodes(root):
        if element is None:
            if table is not None:
                if cell != len(cells):
                    raise ValueError("Incomplete table")
                for row, column, height, width in cells:
                    if height and (height > 1 or width > 1):
                        table.mergeCells(row, column, height, width)
                cursor.setPosition(table.lastPosition() + 1)
                table = None
                first = False
            continue
        if not element.tag.startswith(_PREFIX):
            continue
        tag = element.tag[len(_PREFIX):]
        val = element.get(_PREFIX + "val", "")
        on = val not in ("0", "false", "none", "off")
        if tag == "tbl":
            grid = next(grids, None)
            if grid is None:
                partial = True
                continue
            style = QTextTableFormat()
            style.setCellPadding(3)
            style.setCellSpacing(0)
            style.setBorder(1)
            # Qt 6.8 can drop collapsed table borders after a round trip through HTML.
            style.setBorderCollapse(False)
            style.setBorderStyle(QTextFrameFormat.BorderStyle_Solid)
            rows, columns, cells = grid
            table = cursor.insertTable(rows, columns, style)
            cell = 0
        elif table is not None and tag == "tc":
            if cell >= len(cells):
                raise ValueError("Invalid cell")
            cursor = table.cellAt(*cells[cell][:2]).firstCursorPosition()
            cell += 1
            first = True
        elif tag == "p":
            if not first:
                cursor.insertBlock(QTextBlockFormat())
            first = False
        elif tag == "r":
            fmt = QTextCharFormat()
        elif tag == "b":
            fmt.setFontWeight(QFont.Bold if on else QFont.Normal)
        elif tag == "i":
            fmt.setFontItalic(on)
        elif tag == "u":
            fmt.setFontUnderline(on)
        elif tag == "strike":
            fmt.setFontStrikeOut(on)
        elif tag == "color" and len(val) == 6 and QColor("#" + val).isValid():
            fmt.setForeground(QColor("#" + val))
        elif tag == "sz" and val.isdecimal() and 0 < int(val) <= 400:
            fmt.setFontPointSize(int(val) * 0.5)
        elif tag in ("jc", "pageBreakBefore"):
            block = cursor.blockFormat()
            if tag == "pageBreakBefore":
                block.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore if on else QTextFormat.PageBreak_Auto)
            else:
                block.setAlignment({"center": Qt.AlignHCenter, "right": Qt.AlignRight,
                                    "both": Qt.AlignJustify}.get(val, Qt.AlignLeft))
            cursor.setBlockFormat(block)
        elif tag == "br" and element.get(_PREFIX + "type") == "page":
            block = cursor.blockFormat()
            block.setPageBreakPolicy(QTextFormat.PageBreak_AlwaysBefore)
            cursor.insertBlock(block, fmt)
        elif tag in ("t", "tab", "br"):
            if table is not None and cell and not cells[cell - 1][2] and element.text:
                partial = True
            cursor.insertText({"tab": "\t", "br": "\u2028"}.get(tag, element.text or ""), fmt)
        elif tag in ("tblStyle", "shd", "textDirection", "drawing", "object", "hyperlink", "numPr", "pStyle", "rStyle", "fldChar", "del", "pict"):
            partial = True
    if first:
        raise ValueError("No paragraphs")
    return dict(ok=True, html=document.toHtml(), partial=partial)


def _part(archive, key):
    data = archive.read(key)
    if len(data) > 4194304 or b"<!DOCTYPE" in data:
        raise ValueError("Unsupported XML")
    return ET.fromstring(data)


class DocumentIO(QObject):
    @Slot(QUrl, result="QVariantMap")
    def readDocx(self, url):
        try:
            path = _path(url, ".docx")
            if path.stat().st_size > 64 * 1024 * 1024:
                return {}
            with zipfile.ZipFile(path, "r") as archive:
                entries = archive.infolist()
                if (len(entries) > 2048 or any(i.file_size > 32 * 1024 * 1024 for i in entries)
                        or sum(i.file_size for i in entries) > 64 * 1024 * 1024):
                    return {}
                result = _read_body(_part(archive, "word/document.xml"))
                for name in ("header", "footer"):
                    key = "word/" + name + "1.xml"
                    result[name] = "".join(t.text or "" for t in _part(archive, key).iter(_PREFIX + "t")) \
                        if key in archive.namelist() else ""
                return result
        except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile, ET.ParseError, EOFError):
            return {}

    @Slot(QUrl, "QVariantMap", result="QVariantMap")
    def writeDocx(self, url, content):
        try:
            path = _path(url, ".docx")
            if len(content["html"]) > 4194304 or path.exists() and not content.get("overwrite"):
                return {}
            data = _write_package(content)
            target = QSaveFile(str(path))
            if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data):
                return {}
            return dict(ok=target.commit())
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, ET.ParseError):
            return {}

    @Slot("QVariantMap", int, float, QUrl, result="QVariantMap")
    def render(self, content, page, scale, output):
        if not math.isfinite(scale) or not 0.25 <= scale <= 3 or len(content.get("html", "")) > 4194304:
            return {}
        document = _PrintDocument()
        document.setDocumentMargin(0)
        document.setPageSize(QSizeF(*_BODY))
        document.setHtml(content.get("html", ""))
        pages = max(1, document.pageCount())
        if pages > 2048:
            return {}
        if not output.isEmpty():
            try:
                target = QSaveFile(str(_path(output, ".pdf")))
            except ValueError:
                return {}
            if not target.open(QIODevice.WriteOnly):
                return {}
            writer = QPdfWriter(target)
            writer.setResolution(96)
            ok = _print(writer, document, content)
            del writer
            return dict(ok=ok and target.commit(), pages=pages)
        name = content.get("printer")
        if name:
            if QGuiApplication.platformName() == "offscreen" or name not in QPrinterInfo.availablePrinterNames():
                return {}
            printer = QPrinter(QPrinter.HighResolution)
            printer.setPrinterName(name)
            return dict(ok=_print(printer, document, content), pages=pages)
        page = min(max(1, page), pages)
        image = QImage(round(_WIDTH * scale), round(_HEIGHT * scale), QImage.Format_RGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        try:
            painter.scale(scale, scale)
            _draw(painter, document, content, page)
        finally:
            painter.end()
        buffer = QBuffer()
        if not buffer.open(QIODevice.WriteOnly) or not image.save(buffer, "PNG"):
            return {}
        source = "data:image/png;base64," + bytes(buffer.data().toBase64()).decode("ascii")
        return dict(ok=True, page=page, pages=pages, image=source)
