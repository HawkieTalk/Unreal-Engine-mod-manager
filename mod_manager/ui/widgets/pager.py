from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ...i18n import t

from PySide6 import QtCore, QtGui, QtWidgets

from ..theme import tokens
from .section import muted_label
from .style_utils import apply_margins

if TYPE_CHECKING:
    from .toolbar import ToolbarSection

PAGE_LABEL = t('page_page_pages')


def page_text(page: int, pages: int) -> str:
    return PAGE_LABEL.format(page=page, pages=pages)


class PageControl(QtWidgets.QWidget):
    pageRequested = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._page = 1
        self._pages = 1
        layout = apply_margins(QtWidgets.QHBoxLayout(self), margins=None, spacing=tokens.SPACE_SM)
        layout.addWidget(muted_label(t('page'), self))
        self.input = QtWidgets.QLineEdit("1", self)
        self.input.setAlignment(QtCore.Qt.AlignCenter)
        self.input.setFixedWidth(tokens.PAGE_INPUT_WIDTH)
        self.validator = QtGui.QIntValidator(1, 1, self.input)
        self.input.setValidator(self.validator)
        self.input.returnPressed.connect(self._submit)
        layout.addWidget(self.input)
        self.total = QtWidgets.QLabel("/ 1", self)
        layout.addWidget(self.total)

    def _submit(self) -> None:
        text = self.input.text().strip()
        state, _text, _position = self.validator.validate(text, 0)
        if state != QtGui.QValidator.Acceptable:
            self.input.setText(str(self._page))
            return
        self.pageRequested.emit(int(text))

    def set_page(self, page: int, pages: int) -> None:
        self._pages = max(1, int(pages))
        self._page = max(1, min(int(page), self._pages))
        self.validator.setRange(1, self._pages)
        self.input.setText(str(self._page))
        self.total.setText(f"/ {self._pages}")

    def text(self) -> str:
        return page_text(self._page, self._pages)


def add_pager(
    section: ToolbarSection,
    previous_tooltip: str,
    next_tooltip: str,
    change_page: Callable[[int], None],
    set_page: Callable[[int], None],
) -> PageControl:
    section.add_action("prev_page", "back", previous_tooltip, lambda: change_page(-1))
    control = PageControl()
    section.add_widget(control)
    control.pageRequested.connect(set_page)
    section.add_action("next_page", "forward", next_tooltip, lambda: change_page(1))
    return control


PageLabel = PageControl
