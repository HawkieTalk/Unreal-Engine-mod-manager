from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from .. import icons
from ..theme import colors, tokens
from .style_utils import apply_margins


class ThemePreview(QtWidgets.QWidget):
    accentModeRequested = QtCore.Signal()
    textModeRequested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.accent_badge = self._badge(t("click_to_toggle_accent_color_mode"))
        self.accent_badge.clicked.connect(self.accentModeRequested)
        self.accent_button = QtWidgets.QPushButton(t("active"), self)
        self.accent_button.setEnabled(False)
        self.text_badge = self._badge(t("click_to_toggle_text_color_mode"), t("aa"))
        self.text_badge.clicked.connect(self.textModeRequested)
        row = apply_margins(QtWidgets.QHBoxLayout(self), margins=None)
        for widget in (self.accent_badge, self.accent_button, self.text_badge):
            row.addWidget(widget)
        row.addStretch(1)

    def _badge(self, tooltip: str, text: str = "") -> QtWidgets.QToolButton:
        badge = QtWidgets.QToolButton(self)
        badge.setText(text)
        badge.setAutoRaise(True)
        badge.setIconSize(QtCore.QSize(tokens.PREVIEW_ICON_SIZE, tokens.PREVIEW_ICON_SIZE))
        badge.setCursor(QtCore.Qt.PointingHandCursor)
        badge.setToolTip(tooltip)
        return badge

    def set_colors(self, mode: str, accent: QtGui.QColor, text: QtGui.QColor) -> None:
        preview = colors.build_palette(mode, accent.name(), text.name())
        pad_v, pad_h = tokens.BUTTON_PADDING
        self.accent_badge.setIcon(icons.check_icon(accent, size=tokens.PREVIEW_ICON_SIZE))
        self.accent_button.setStyleSheet(
            f"background-color: {preview.accent_fill};"
            f"border: {tokens.BORDER_WIDTH}px solid {preview.accent_border};"
            f"border-radius: {tokens.RADIUS_LG}px;"
            f"padding: {pad_v}px {pad_h}px; color: {preview.fg};"
        )
        self.text_badge.setStyleSheet(f"color: {preview.fg}; font-weight: 600;")
