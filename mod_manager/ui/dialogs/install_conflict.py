from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ...i18n import t
from ...install_conflicts import InstallConflict
from ..theme import tokens
from ..widgets.buttons import text_button
from ..widgets.style_utils import apply_margins


_OBJECT_TYPE_LABELS = {
    "file": "file",
    "dir": "folder",
    "link": "install_conflict_link_type",
    "other": "install_conflict_other_type",
}


class InstallConflictDialog(QtWidgets.QDialog):
    def __init__(self, parent, conflict: InstallConflict):
        super().__init__(parent)
        self.choice = "cancel"
        self.setWindowTitle(t("install_conflict_title"))
        layout = apply_margins(QtWidgets.QVBoxLayout(self), margins=tokens.PAGE_MARGIN, spacing=tokens.SPACE_LG)
        layout.addWidget(_text(t("install_conflict_mod", name=conflict.mod)))
        layout.addLayout(_file_info(
            t("install_conflict_source"), conflict.source, conflict.source_kind,
            conflict.source_size, conflict.source_mtime_ns,
        ))
        layout.addLayout(_file_info(
            t("install_conflict_destination"), conflict.destination, conflict.destination_kind,
            conflict.destination_size, conflict.destination_mtime_ns,
        ))
        if not conflict.replaceable:
            layout.addWidget(_text(t("install_conflict_replace_unavailable")))

        actions = apply_margins(QtWidgets.QHBoxLayout(), margins=None, spacing=tokens.SPACE_SM)
        actions.addStretch()
        if conflict.replaceable:
            actions.addWidget(text_button(
                t("replace"), t("install_conflict_replace_help"), lambda: self._choose("replace"),
            ))
        actions.addWidget(text_button(t("skip"), t("install_conflict_skip_help"), lambda: self._choose("skip")))
        cancel = text_button(t("cancel"), t("install_conflict_cancel_help"), self.reject)
        actions.addWidget(cancel)
        layout.addLayout(actions)
        cancel.setDefault(True)
        cancel.setFocus()

    def _choose(self, choice: str) -> None:
        self.choice = choice
        self.accept()


def _text(text: str) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    label.setWordWrap(True)
    return label


def _file_info(title, path, object_type: str | None, size: int | None, mtime_ns: int | None) -> QtWidgets.QFormLayout:
    locale = QtCore.QLocale()
    unavailable = t("install_conflict_unavailable")
    type_text = t(_OBJECT_TYPE_LABELS.get(object_type, "install_conflict_unavailable"))
    size_text = locale.formattedDataSize(size, 2) if size is not None else unavailable
    modified = (
        locale.toString(QtCore.QDateTime.fromMSecsSinceEpoch(mtime_ns // 1_000_000), QtCore.QLocale.ShortFormat)
        if mtime_ns is not None else unavailable
    )
    fields = QtWidgets.QFormLayout()
    fields.addRow(title, _text(str(path)))
    fields.addRow(t("install_conflict_type"), _text(type_text))
    fields.addRow(t("install_conflict_size"), _text(size_text))
    fields.addRow(t("install_conflict_modified"), _text(modified))
    return fields
