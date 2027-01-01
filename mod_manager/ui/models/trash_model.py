from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui

from ...i18n import t
from ...models import ModItem
from ...trash import TrashEntry, remaining_days

TRASH_ENTRY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 10
TRASH_DAYS_ROLE = QtCore.Qt.ItemDataRole.UserRole + 11


def days_text(entry: TrashEntry) -> str:
    days = remaining_days(entry)
    if days == 1:
        return t("trash_day_remaining")
    return t("trash_days_remaining", count=days) if days else t("trash_expired")


def _local_timestamp(value: str) -> str:
    return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")


class TrashTableModel(QtGui.QStandardItemModel):
    def __init__(self, parent: QtCore.QObject):
        super().__init__(parent)
        self.operation_frames = {}
        self.operation_states = {}

    def reset_entries(self) -> None:
        self.clear()
        self.setHorizontalHeaderLabels([t("mod"), t("game"), t("trash_deleted_at"), t("trash_expires_at"), t("state")])

    def append_entry(self, entry: TrashEntry, preview: Path | None) -> None:
        state = t("trash_incomplete") if entry.missing else t("trash_ready")
        deleted = _local_timestamp(entry.data["deleted_at"])
        expires = _local_timestamp(entry.data["expires_at"])
        tooltip = "\n".join((str(entry.root), state, expires))
        values = (entry.display_name, entry.data["profile_name"], deleted, expires, state)
        items = []
        for value in values:
            item = QtGui.QStandardItem(value)
            item.setToolTip(tooltip)
            item.setEditable(False)
            items.append(item)
        items[0].setData(entry, TRASH_ENTRY_ROLE)
        items[0].setData(ModItem(entry.display_name, entry.path, preview, False, False), QtCore.Qt.ItemDataRole.UserRole)
        self.appendRow(items)

    def refresh_days(self) -> None:
        for row in range(self.rowCount()):
            item = self.item(row)
            text = days_text(item.data(TRASH_ENTRY_ROLE))
            if item.data(TRASH_DAYS_ROLE) != text:
                item.setData(text, TRASH_DAYS_ROLE)
