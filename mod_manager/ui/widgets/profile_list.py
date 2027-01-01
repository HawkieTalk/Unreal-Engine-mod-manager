from __future__ import annotations

from collections.abc import Iterable

from PySide6 import QtCore, QtWidgets

from ...i18n import t
from .workspace import EmptyState


class ProfileList(QtWidgets.QStackedWidget):
    profileActivated = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.list_widget = QtWidgets.QListWidget()
        self.empty = EmptyState(
            t("add_your_first_game"),
            t("create_a_profile_with_your_mod_library_and_the_game_s_mods_folder"),
        )
        self.addWidget(self.list_widget)
        self.addWidget(self.empty)
        self.list_widget.itemDoubleClicked.connect(self._activate)

    def set_rows(self, rows: Iterable[tuple[str, str]]) -> None:
        self.list_widget.clear()
        for profile_id, title in rows:
            item = QtWidgets.QListWidgetItem(title)
            item.setData(QtCore.Qt.UserRole, profile_id)
            self.list_widget.addItem(item)
        if self.list_widget.count():
            self.list_widget.setCurrentRow(0)
            self.setCurrentWidget(self.list_widget)
        else:
            self.setCurrentWidget(self.empty)

    def highlighted_id(self) -> str:
        item = self.list_widget.currentItem()
        return self._profile_id(item) if item else ""

    def _activate(self, item: QtWidgets.QListWidgetItem) -> None:
        self.profileActivated.emit(self._profile_id(item))

    @staticmethod
    def _profile_id(item: QtWidgets.QListWidgetItem) -> str:
        return str(item.data(QtCore.Qt.UserRole) or "")
