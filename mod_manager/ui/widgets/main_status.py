from __future__ import annotations

from typing import Callable

from PySide6 import QtWidgets

from ...i18n import t
from .buttons import text_button


class MainStatusBar(QtWidgets.QStatusBar):
    def __init__(self, cancel_close: Callable, show_keyboard_help: Callable, parent=None):
        super().__init__(parent)
        self.selection = QtWidgets.QLabel(self)
        self.queue = QtWidgets.QLabel(self)
        self.cancel_close_button = text_button(t("queue_cancel_close"), t("queue_cancel_close"), cancel_close, self)
        self.keyboard_help_button = text_button(
            "?", t("keyboard_shortcuts"), show_keyboard_help, self, icon_name="details",
            accessible_name=t("keyboard_shortcuts"),
        )
        for widget in (self.selection, self.queue, self.cancel_close_button, self.keyboard_help_button):
            self.addPermanentWidget(widget)
        self.cancel_close_button.hide()
        self.set_selection_count(0)
        self.showMessage(t("ready"))

    def set_selection_count(self, count: int) -> None:
        self.selection.setText(t("selection_count", count=count))

    def set_queue(self, command_labels: tuple[str, ...]) -> None:
        self.queue.setText(t("queue_count", count=len(command_labels)) if command_labels else "")
        self.queue.setToolTip("\n".join(command_labels))
