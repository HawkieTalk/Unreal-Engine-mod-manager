from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ...labels import label_names
from ..theme import tokens
from ..widgets.section import muted_label
from ..widgets.style_utils import apply_margins


class _PresetModModel(QtGui.QStandardItemModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._checked_names: set[str] = set()
        self._items_by_name: dict[str, list[QtGui.QStandardItem]] = {}
        self.itemChanged.connect(self._item_changed)

    def _item_changed(self, item: QtGui.QStandardItem) -> None:
        name = item.data(QtCore.Qt.UserRole)
        if not name:
            return
        checked = item.checkState() == QtCore.Qt.Checked
        if checked:
            self._checked_names.add(name)
        else:
            self._checked_names.discard(name)
        for sibling in self._items_by_name.get(name, ()):
            if sibling is not item and sibling.checkState() != item.checkState():
                sibling.setCheckState(item.checkState())

    def register(self, item: QtGui.QStandardItem, name: str, checked: bool) -> None:
        self._items_by_name.setdefault(name, []).append(item)
        if checked:
            self._checked_names.add(name)

    @property
    def selected_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._checked_names, key=lambda name: (name.casefold(), name)))

    @property
    def has_selection(self) -> bool:
        return bool(self._checked_names)


class PresetCreationDialog(QtWidgets.QDialog):
    def __init__(self, parent, snapshot):
        super().__init__(parent)
        self.setWindowTitle(t("create_preset"))
        self.name_edit = QtWidgets.QLineEdit(self)
        self.name_edit.setPlaceholderText(t("preset_name"))
        self.name_edit.setAccessibleName(t("preset_name"))
        name_label = muted_label(t("preset_name"), self)
        name_label.setBuddy(self.name_edit)
        self.view = QtWidgets.QTreeView(self)
        self.view.setAccessibleName(t("mods"))
        self.view.setHeaderHidden(True)
        self.view.setUniformRowHeights(True)
        self.model = _PresetModModel(self.view)
        self.model.itemChanged.connect(self._validate)
        self.view.setModel(self.model)
        self._populate(snapshot)
        self.empty_state = QtWidgets.QLabel(t("no_mods_available_for_preset"), self)
        self.empty_state.setVisible(not snapshot.items)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Cancel | QtWidgets.QDialogButtonBox.Save, self
        )
        self.create_button = self.buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.create_button.setText(t("create_preset"))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(t("cancel"))
        self.buttons.rejected.connect(self.reject)
        self.create_button.clicked.connect(self.accept)
        self.name_edit.textChanged.connect(self._validate)
        layout = apply_margins(QtWidgets.QVBoxLayout(self), spacing=tokens.SPACE_LG)
        layout.addWidget(name_label)
        layout.addWidget(self.name_edit)
        layout.addWidget(self.empty_state)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.buttons)
        self._validate()

    def _populate(self, snapshot) -> None:
        grouped: dict[str, list] = {}
        for mod in snapshot.items:
            labels = label_names(snapshot.labels, mod.name)
            for label in labels or (None,):
                grouped.setdefault(label or "", []).append(mod)
        for label in sorted((name for name in grouped if name), key=str.casefold):
            self._append_group(label, grouped[label], snapshot.installed)
        if "" in grouped:
            self._append_group(t("unlabeled_mods"), grouped[""], snapshot.installed)
        self.view.expandAll()

    def _append_group(self, title: str, mods, installed: frozenset[str]) -> None:
        group = QtGui.QStandardItem(title)
        group.setEditable(False)
        group.setFlags(QtCore.Qt.ItemIsEnabled)
        for mod in sorted(mods, key=lambda value: value.name.casefold()):
            item = QtGui.QStandardItem(mod.display_name)
            item.setEditable(False)
            item.setCheckable(True)
            item.setData(mod.name, QtCore.Qt.UserRole)
            item.setToolTip(mod.display_name)
            is_installed = mod.name in installed
            item.setCheckState(QtCore.Qt.Checked if is_installed else QtCore.Qt.Unchecked)
            group.appendRow(item)
            self.model.register(item, mod.name, is_installed)
        self.model.appendRow(group)

    @property
    def preset_name(self) -> str:
        return self.name_edit.text().strip()

    @property
    def selected_mod_names(self) -> tuple[str, ...]:
        return self.model.selected_names

    def _validate(self, *_args) -> None:
        self.create_button.setEnabled(bool(self.preset_name and self.model.has_selection))

    def accept(self) -> None:
        if self.preset_name and self.selected_mod_names:
            super().accept()
