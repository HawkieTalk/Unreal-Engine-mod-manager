from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ..icons import glyph_icon
from ..theme import colors, tokens
from .style_utils import apply_margins


class CoveredPanel(QtWidgets.QWidget):
    def __init__(self, content: QtWidgets.QWidget, caption: str, icon_name: str, parent=None):
        super().__init__(parent)
        self._cover = QtWidgets.QFrame(self)
        background = colors.rgba_css(colors.PANEL_COVER_BACKGROUND, colors.PANEL_COVER_ALPHA)
        foreground = colors.PANEL_COVER_FOREGROUND
        self._cover.setStyleSheet(f"""
            QFrame {{ background: {background}; border-radius: {tokens.RADIUS_MD}px; }}
            QLabel {{ color: {foreground}; background: transparent; }}
        """)

        icon = QtWidgets.QLabel(self._cover)
        scale = self.devicePixelRatioF()
        size = round(tokens.ICON_SIZE * scale)
        pixmap = glyph_icon(icon_name, foreground, size).pixmap(size, size)
        pixmap.setDevicePixelRatio(scale)
        icon.setPixmap(pixmap)
        label = QtWidgets.QLabel(caption, self._cover)

        row = apply_margins(QtWidgets.QHBoxLayout(self._cover), margins=tokens.SPACE_SM, spacing=tokens.SPACE_SM)
        row.addStretch()
        row.addWidget(icon, alignment=QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(label, alignment=QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addStretch()

        stack = apply_margins(QtWidgets.QStackedLayout(self), margins=None)
        stack.setStackingMode(QtWidgets.QStackedLayout.StackingMode.StackAll)
        stack.addWidget(content)
        stack.addWidget(self._cover)
        stack.setCurrentWidget(self._cover)

    def set_covered(self, covered: bool) -> None:
        self._cover.setVisible(covered)
