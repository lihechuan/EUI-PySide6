from PySide6.QtCore import QObject, Slot
from PySide6.QtGui import QColor

from ...utils.ColorUtils import mix


_NORMAL, _HOVERED, _PRESSED, _DISABLED = range(4)


def _interaction(values):
    if not values["enabled"]:
        return _DISABLED
    if values["pressed"]:
        return _PRESSED
    if values["hovered"] or values["activeFocus"]:
        return _HOVERED
    return _NORMAL


class StatePalette(QObject):
    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = theme

    def _default_color(self, role, tokens, dark, interaction):
        if role == "text":
            if interaction == _DISABLED:
                return tokens["textDisabled"]
            return self.theme.fetchColorForStyle(1) if interaction else tokens["textRegular"]

        if role == "border":
            if interaction == _DISABLED:
                return tokens["borderDisabled"]
            if interaction == _PRESSED:
                contrast = tokens["onDark"] if dark else tokens["onLight"]
                return mix(self.theme.fetchColorForStyle(1), contrast, 0.2)
            return self.theme.fetchColorForStyle(1) if interaction else tokens["borderDefault"]

        if interaction == _DISABLED:
            return tokens["surfaceDisabled"]
        if interaction == _NORMAL:
            return tokens["surfaceComponent"]
        amount = 0.8 if interaction == _PRESSED else 0.9
        return mix(self.theme.fetchColorForStyle(1), tokens["surfacePage"], amount)

    def _resolve(self, state, role, effective=False):
        if state is None:
            return QColor()
        values = state.values
        tokens = self.theme.tokens(values["dark"])
        use_style = not effective or values["isFound"]
        style = values["componentStyle"] if use_style else 0
        color = values["color"] if use_style else QColor("transparent")
        custom = color.isValid() and color.alpha() > 0
        interaction = _interaction(values)
        if not custom and style == 0:
            return self._default_color(role, tokens, values["dark"], interaction)

        seed = color if custom else self.theme.fetchColorForStyle(style)
        variant = "text" if values["textButton"] else "plain" if values["plain"] else "solid"
        active_plain = variant == "plain" and interaction in (_HOVERED, _PRESSED)
        if role == "text" and (variant == "solid" or active_plain):
            return tokens["onDark"]

        if variant == "solid":
            tones = (0, 0.3, -0.2, 0.5)
        elif role == "border":
            tones = (0.5, 0, -0.2, 0.8)
        elif role == "text" or variant == "text":
            tones = (0, 0, -0.2, 0.5)
        else:
            tones = (0.9, 0, -0.2, 0.9)

        amount = tones[interaction]
        if amount < 0:
            contrast = tokens["onDark"] if values["dark"] else tokens["onLight"]
            return mix(seed, contrast, -amount)
        return mix(seed, tokens["surfacePage"], amount)

    @Slot(int, result=QColor)
    def validationColor(self, value):
        style = {1: 2, 2: 4, 3: 5}.get(value)
        return self.theme.fetchColorForStyle(style) if style is not None else QColor("transparent")

    @Slot(QObject, result=QColor)
    def resolveRectBorderColor(self, state):
        if not state:
            return QColor()
        values = state.values
        if not values["enabled"]:
            return self.theme.tokens(values["dark"])["borderDisabled"]
        if values["activeFocus"]:
            return self.theme.fetchColorForStyle(values["componentStyle"])
        role = "borderHover" if values["hovered"] else "borderDefault"
        return self.theme.tokens(values["dark"])[role]

    @Slot(QObject, result=QColor)
    def resolveRectBackgroundColor(self, state):
        if not state:
            return QColor()
        values = state.values
        role = "surfaceComponent" if values["enabled"] else "surfaceDisabled"
        return self.theme.tokens(values["dark"])[role]

    @Slot(QObject, result=QColor)
    def resolveSwitchOffColor(self, state):
        return self.resolveRectBorderColor(state)

    @Slot(QObject, result=QColor)
    def defaultTextColor(self, state):
        if not state:
            return QColor()
        values = state.values
        role = "textRegular" if values["enabled"] else "textDisabled"
        return self.theme.tokens(values["dark"])[role]

    @Slot(QObject, result=QColor)
    def resolveEffectiveTextColor(self, state):
        if not state:
            return QColor()
        values = state.values
        color = values["color"]
        if color.isValid() and color.alpha():
            return color
        if values["componentStyle"]:
            return self.theme.fetchColorForStyle(values["componentStyle"])
        return self.theme.tokens(values["dark"])["textPrimary"]

    @Slot(QObject, result=QColor)
    def adjustPlainTextButtonColor(self, state):
        if not state:
            return QColor()
        values = state.values
        if not values["enabled"]:
            return values["color"] if values["isOpenBackgroundColor"] else QColor("transparent")
        if not (values["pressed"] or values["hovered"] or values["isOpenBackgroundColor"]):
            return QColor("transparent")
        role = "surfacePressed" if values["pressed"] else "surfaceHover"
        return self.theme.tokens(values["dark"])[role]


def _state_palette_type():
    attributes = {}
    for name, role, effective in [
        ("computeTextColor", "text", True),
        ("computeEffectiveTextColor", "text", False),
        ("computeBorderColor", "border", False),
        ("computeBackgroundColor", "background", False),
        ("resolveEffectiveBorderColor", "border", True),
        ("resolveEffectiveBackgroundColor", "background", True),
    ]:

        def value(self, state, r=role, e=effective):
            if r == "background" and state and state.values["border"]:
                r = "border"
            return self._resolve(state, r, e)

        attributes[name] = Slot(QObject, result=QColor, name=name)(value)
    return type("EStatePalette", (StatePalette,), attributes)


EStatePalette = _state_palette_type()
