import html
import re
from PySide6.QtCore import QObject, Slot
from PySide6.QtGui import QColor, QGuiApplication


_KEYWORDS = frozenset(
    "as if on for let new var else case break const while import return signal switch default property readonly "
    "continue function".split()
)
_TOKENS = re.compile(
    r"(?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))"
    r"|(?P<string>\"(?:\\.|[^\"\\])*(?:\"|\\?\Z)|'(?:\\.|[^'\\])*(?:'|\\?\Z)|`(?:\\.|[^`\\])*(?:`|\\?\Z))"
    r"|(?P<number>0[xX][\da-fA-F]*|\d[\d.]*(?:[eE][+-]?\d+)?)"
    r"|(?P<identifier>[^\W\d]\w*)"
    r"|(?P<punctuation>[\[\]{}():,.])"
    r"|\s+|.",
    re.DOTALL,
)
_PROPERTY_END = re.compile(r"\s*:")


class CodeTools(QObject):
    @Slot(str, result=bool)
    def copyText(self, text):
        QGuiApplication.clipboard().setText(text)
        return True

    @Slot(str, "QVariantMap", result=str)
    def highlight(self, code, colors):
        palette = {}
        for role, value in colors.items():
            color = QColor(value)
            if color.isValid():
                palette[role] = color.name()

        def span(value, role):
            color = palette.get(role)
            return f'<span style="color:{color};">{value}</span>' if color else value

        chunks = []
        previous = ""
        for match in _TOKENS.finditer(code):
            token = match.group()
            role = match.lastgroup
            if role == "identifier":
                if token in _KEYWORDS:
                    role = "keyword"
                elif token in ("true", "false", "null", "undefined"):
                    role = "literal"
                elif _PROPERTY_END.match(code, match.end()):
                    role = "property"
                elif previous == ".":
                    role = "member"
                else:
                    role = "type" if token[0].isupper() else None
            if not token.isspace():
                previous = token
            escaped = html.escape(token, quote=False).replace('"', "&quot;")
            escaped = escaped.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>")
            chunks.append(span(escaped.replace("\t", "    ").replace(" ", "&nbsp;"), role))
        return span("".join(chunks), "plain")
