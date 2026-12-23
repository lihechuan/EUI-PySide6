from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, Qt
from PySide6.QtGui import QColor, QFont, QTextCursor, QTextCharFormat, QTextBlockFormat, QTextListFormat, QSyntaxHighlighter
from PySide6.QtQuick import QQuickTextDocument

from .ECodeTools import _KEYWORDS, _PROPERTY_END, _TOKENS


class _EditorHighlighter(QSyntaxHighlighter):
    def __init__(self, parent):
        super().__init__(parent)
        self.colors = {}

    def highlightBlock(self, text):
        if not self.colors:
            return
        self.setCurrentBlockState(0)
        start = 0
        if self.previousBlockState() == 1:
            end = text.find("*/")
            start = len(text) if end < 0 else end + 2
            self.setFormat(0, len(text[:start].encode("utf-16-le")) // 2, self.colors["comment"])
            if end < 0:
                self.setCurrentBlockState(1)
                return
        offset = len(text[:start].encode("utf-16-le")) // 2
        for match in _TOKENS.finditer(text, start):
            token = match.group()
            length = len(token.encode("utf-16-le")) // 2
            role = match.lastgroup
            if role == "identifier":
                if token in _KEYWORDS or token in ("true", "false", "null", "undefined"):
                    role = "keyword"
                elif token[0].isupper():
                    role = "type"
                elif _PROPERTY_END.match(text, match.end()):
                    role = "property"
            if role == "comment" and token.startswith("/*") and not token.endswith("*/"):
                self.setCurrentBlockState(1)
            if role in self.colors:
                self.setFormat(offset, length, self.colors[role])
            offset += length


class TextDocument(QObject):
    documentChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._document = None
        self._highlighter = None

    def _set_document(self, value):
        if value is not None and not isinstance(value, QQuickTextDocument):
            raise TypeError("document must be a QQuickTextDocument or None")
        if value is not self._document:
            self._document = value
            if self._highlighter:
                self._highlighter.setDocument(value.textDocument() if value else None)
            self.documentChanged.emit()

    document = Property(QObject, lambda self: self._document, _set_document, notify=documentChanged)

    @Slot("QVariantMap")
    def setSyntaxColors(self, colors):
        if self._highlighter is None:
            self._highlighter = _EditorHighlighter(self)
            if self._document:
                self._highlighter.setDocument(self._document.textDocument())
        self._highlighter.colors = {role: QColor(value) for role, value in colors.items()}
        self._highlighter.rehighlight()

    @Slot(int, result="QVariantMap")
    def formatAt(self, position):
        if not self._document:
            return {}
        doc = self._document.textDocument()
        cursor = QTextCursor(doc)
        cursor.setPosition(max(0, min(position, doc.characterCount() - 1)))
        fmt = cursor.charFormat()
        return dict(bold=fmt.fontWeight() >= QFont.Bold, italic=fmt.fontItalic(), underline=fmt.fontUnderline(), strike=fmt.fontStrikeOut(), color=fmt.foreground().color(), size=fmt.fontPointSize(), alignment=cursor.blockFormat().alignment().value)

    @Slot(int, int, str, "QVariant", result=bool)
    def apply(self, start, end, operation, value):
        doc = self._document.textDocument() if self._document else None
        if doc is None or min(start, end) < 0 or max(start, end) >= doc.characterCount():
            return False
        cursor = QTextCursor(doc)
        cursor.setPosition(min(start, end))
        cursor.setPosition(max(start, end), QTextCursor.KeepAnchor)
        fmt = QTextCharFormat()
        if operation == "bold":
            fmt.setFontWeight(QFont.Bold if value else QFont.Normal)
        elif operation in ("italic", "underline", "strike"):
            getattr(fmt, {"italic": "setFontItalic", "underline": "setFontUnderline", "strike": "setFontStrikeOut"}[operation])(bool(value))
        elif operation == "color" and isinstance(value, (str, QColor)) and QColor(value).isValid():
            fmt.setForeground(QColor(value))
        elif operation == "size" and isinstance(value, (int, float)) and 6 <= value <= 144:
            fmt.setFontPointSize(value)
        elif operation == "family":
            fmt.setFontFamilies([str(value)])
        elif operation == "align" and value in (1, 2, 4, 8):
            block = QTextBlockFormat()
            block.setAlignment(Qt.AlignmentFlag(value))
            cursor.mergeBlockFormat(block)
            return True
        elif operation == "list":
            listing = QTextListFormat()
            listing.setStyle(QTextListFormat.ListDecimal if value == "ordered" else QTextListFormat.ListDisc)
            cursor.createList(listing)
            return True
        elif operation == "link" and QUrl(str(value)).scheme() in ("http", "https", "mailto"):
            fmt.setAnchor(True)
            fmt.setAnchorHref(str(value))
            fmt.setFontUnderline(True)
        elif operation == "clear":
            cursor.setCharFormat(fmt)
            return True
        else:
            return False
        if not cursor.hasSelection():
            cursor.select(QTextCursor.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        return True
