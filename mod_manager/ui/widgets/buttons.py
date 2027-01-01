from __future__ import annotations

from typing import Callable

from PySide6 import QtCore, QtWidgets

from .. import icons
from ..theme import tokens
from .style_utils import ACRYLIC, fixed_size_policy, set_variant


class _ElidingButton(QtWidgets.QPushButton):
    def __init__(self, text: str, parent=None):
        self._full_text = text
        super().__init__(text, parent)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_text()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._update_text()

    def sizeHint(self) -> QtCore.QSize:
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self._full_text
        text_size = self.fontMetrics().size(QtCore.Qt.TextShowMnemonic, self._full_text)
        icon_width = self._icon_width()
        spacing = self._icon_spacing()
        contents = QtCore.QSize(
            text_size.width() + icon_width + spacing,
            max(text_size.height(), self.iconSize().height() if icon_width else 0),
        )
        return self.style().sizeFromContents(
            QtWidgets.QStyle.CT_PushButton, option, contents, self
        )

    def minimumSizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(0, self.sizeHint().height())

    def _icon_width(self) -> int:
        return self.iconSize().width() if not self.icon().isNull() else 0

    def _icon_spacing(self) -> int:
        return tokens.SPACE_SM if self._icon_width() else 0

    def _update_text(self) -> None:
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        content = self.style().subElementRect(QtWidgets.QStyle.SE_PushButtonContents, option, self)
        text_width = max(0, content.width() - self._icon_width() - self._icon_spacing())
        self.setText(self.fontMetrics().elidedText(self._full_text, QtCore.Qt.ElideMiddle, text_width))


def _connect(button: QtWidgets.QAbstractButton, on_click: Callable | None) -> None:
    if on_click is not None:
        button.clicked.connect(lambda _checked=False: on_click())


def _base_button(text: str, tooltip: str, accessible_name: str, parent=None, *, elide=False) -> QtWidgets.QPushButton:
    button = _ElidingButton(text, parent) if elide else QtWidgets.QPushButton(text, parent)
    set_variant(button, ACRYLIC)
    button.setAccessibleName(accessible_name)
    button.setToolTip(tooltip or accessible_name)
    button.setCursor(QtCore.Qt.PointingHandCursor)
    button.setMinimumHeight(tokens.ICON_BUTTON_SIZE)
    if elide:
        button.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        return button
    return fixed_size_policy(button)


def icon_button(
    icon_name: str,
    tooltip: str,
    on_click: Callable | None = None,
    parent=None,
    checkable: bool = False,
    accessible_name: str = "",
) -> QtWidgets.QPushButton:
    button = _base_button("", tooltip, accessible_name or tooltip, parent)
    button.setIcon(icons.standard_icon(icon_name))
    button.setProperty("iconName", icon_name)
    button.setIconSize(QtCore.QSize(tokens.ICON_SIZE, tokens.ICON_SIZE))
    button.setFixedSize(tokens.ICON_BUTTON_SIZE, tokens.ICON_BUTTON_SIZE)
    button.setCheckable(checkable)
    _connect(button, on_click)
    return button


def text_button(
    text: str,
    tooltip: str,
    on_click: Callable | None = None,
    parent=None,
    icon_name: str = "",
    accessible_name: str = "",
    *,
    elide: bool = False,
) -> QtWidgets.QPushButton:
    button = _base_button(text, tooltip, accessible_name or text, parent, elide=elide)
    if icon_name:
        button.setIcon(icons.standard_icon(icon_name))
        button.setProperty("iconName", icon_name)
        button.setIconSize(QtCore.QSize(tokens.ICON_SIZE, tokens.ICON_SIZE))
    _connect(button, on_click)
    return button
