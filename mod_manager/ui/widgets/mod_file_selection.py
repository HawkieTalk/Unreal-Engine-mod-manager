from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ...mod_file_selection import selectable_mod_files
from ...settings_schema import MOD_SETTINGS_FILES_FIELD
from ..theme import tokens
from .buttons import text_button
from .section import muted_label
from .segmented_control import SegmentedControl
from .style_utils import apply_margins


FILE_PATH_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
DIRECTORY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 2


class ModFileSelection(QtWidgets.QWidget):
    def __init__(self, source: Path, selected_files: tuple[str, ...] | None, parent=None):
        super().__init__(parent)
        self.source = source
        self._mode = "all" if selected_files is None else "selected"
        self._locked = False
        self._scan_error = ""
        try:
            self._all_files = selectable_mod_files(source)
        except ValueError as error:
            self._all_files = ()
            self._scan_error = str(error)
        self._all_file_set = frozenset(self._all_files)
        self._missing_files = tuple(path for path in (selected_files or ()) if path not in self._all_file_set)
        self._selected = set(selected_files or ())
        self._updating = False
        self.mode_control = SegmentedControl(tuple(
            (value, label, "", MOD_SETTINGS_FILES_FIELD.tooltip)
            for value, label in zip(MOD_SETTINGS_FILES_FIELD.choices, MOD_SETTINGS_FILES_FIELD.choice_labels)
        ), self)
        self.mode_control.setAccessibleName(MOD_SETTINGS_FILES_FIELD.label)
        self.mode_control.setToolTip(MOD_SETTINGS_FILES_FIELD.tooltip)
        self.mode_control.valueChanged.connect(self._set_mode)

        self.model = QtGui.QStandardItemModel(self)
        self.model.setHorizontalHeaderLabels((MOD_SETTINGS_FILES_FIELD.label,))
        self.tree = QtWidgets.QTreeView(self)
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setAccessibleName(MOD_SETTINGS_FILES_FIELD.label)
        self.tree.setToolTip(MOD_SETTINGS_FILES_FIELD.tooltip)
        self.model.itemChanged.connect(self._item_changed)

        self.count_label = QtWidgets.QLabel(self)
        self.count_label.setWordWrap(True)
        self.select_all_button = text_button(t("mod_files_select_all"), MOD_SETTINGS_FILES_FIELD.tooltip,
                                             self.select_all)
        self.clear_button = text_button(t("mod_files_clear"), MOD_SETTINGS_FILES_FIELD.tooltip, self.clear_selection)
        actions = apply_margins(QtWidgets.QHBoxLayout(), margins=None, spacing=tokens.SPACE_SM)
        actions.addWidget(self.select_all_button)
        actions.addWidget(self.clear_button)
        actions.addStretch()

        layout = apply_margins(QtWidgets.QVBoxLayout(self), margins=None, spacing=tokens.SPACE_SM)
        self.label = muted_label(MOD_SETTINGS_FILES_FIELD.label, self)
        layout.addWidget(self.label)
        layout.addWidget(self.mode_control)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.count_label)
        layout.addLayout(actions)
        self.mode_control.set_value(self._mode)
        self._set_mode(self._mode)

    @property
    def selected_files(self) -> tuple[str, ...] | None:
        if self._mode == "all":
            return None
        return tuple(sorted(self._selected))

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        self.mode_control.setEnabled(not locked)
        self.tree.setEnabled(True)
        self.select_all_button.setEnabled(not locked and self._mode == "selected")
        self.clear_button.setEnabled(not locked and self._mode == "selected")
        self._update_checkable()

    def _build_tree(self) -> None:
        self._updating = True
        self.model.removeRows(0, self.model.rowCount())
        root_item = self.model.invisibleRootItem()
        items: dict[str, QtGui.QStandardItem] = {}
        for relative in self._all_files:
            parts = Path(relative).parts
            parent = root_item
            current = []
            for index, part in enumerate(parts):
                current.append(part)
                key = Path(*current).as_posix()
                item = items.get(key)
                if item is None:
                    item = QtGui.QStandardItem(part)
                    item.setEditable(False)
                    item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                    if index < len(parts) - 1:
                        item.setData(True, DIRECTORY_ROLE)
                        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsAutoTristate)
                    else:
                        item.setData(key, FILE_PATH_ROLE)
                    parent.appendRow(item)
                    items[key] = item
                parent = item
            leaf = items[key]
            checked = relative in self._selected or self._mode == "all"
            leaf.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
        if self._missing_files:
            missing_root = QtGui.QStandardItem(t("mod_files_missing_group"))
            missing_root.setEditable(False)
            missing_root.setFlags(missing_root.flags() & ~QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            root_item.appendRow(missing_root)
            for relative in self._missing_files:
                item = QtGui.QStandardItem(relative)
                item.setEditable(False)
                item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                item.setData(relative, FILE_PATH_ROLE)
                checked = relative in self._selected or self._mode == "all"
                item.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
                item.setForeground(self.palette().color(QtGui.QPalette.ColorRole.PlaceholderText))
                item.setToolTip(t("mod_files_missing", paths=relative))
                missing_root.appendRow(item)
        for key in sorted(items, key=lambda value: len(Path(value).parts), reverse=True):
            item = items[key]
            if not item.data(DIRECTORY_ROLE):
                continue
            states = {item.child(row).checkState() for row in range(item.rowCount())}
            state = next(iter(states)) if len(states) == 1 else QtCore.Qt.CheckState.PartiallyChecked
            item.setCheckState(state)
        self._updating = False
        self._update_checkable()
        self.tree.expandAll()
        self._update_count()

    def _update_checkable(self) -> None:
        self._updating = True
        self._set_checkable(self.model.invisibleRootItem(), self._mode == "selected" and not self._locked)
        self._updating = False

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self.tree.setEnabled(True)
        editable = mode == "selected" and not self._locked
        self.select_all_button.setEnabled(editable)
        self.clear_button.setEnabled(editable)
        self._build_tree()

    def _item_changed(self, item: QtGui.QStandardItem) -> None:
        if self._updating:
            return
        self._updating = True
        if item.data(DIRECTORY_ROLE):
            state = item.checkState()
            self._set_descendants(item, state)
        else:
            path = item.data(FILE_PATH_ROLE)
            if path:
                if item.checkState() == QtCore.Qt.CheckState.Checked:
                    self._selected.add(path)
                else:
                    self._selected.discard(path)
        self._refresh_parent_states(item.parent())
        self._updating = False
        self._update_count()

    def _set_descendants(self, item: QtGui.QStandardItem, state: QtCore.Qt.CheckState) -> None:
        for row in range(item.rowCount()):
            child = item.child(row)
            child.setCheckState(state)
            path = child.data(FILE_PATH_ROLE)
            if path:
                if state == QtCore.Qt.CheckState.Checked:
                    self._selected.add(path)
                else:
                    self._selected.discard(path)
            elif child.data(DIRECTORY_ROLE):
                self._set_descendants(child, state)

    def _refresh_parent_states(self, item: QtGui.QStandardItem | None) -> None:
        while item is not None:
            if item.data(DIRECTORY_ROLE) and item.rowCount():
                states = {item.child(row).checkState() for row in range(item.rowCount())}
                state = next(iter(states)) if len(states) == 1 else QtCore.Qt.CheckState.PartiallyChecked
                item.setCheckState(state)
            item = item.parent()

    def _set_checkable(self, item: QtGui.QStandardItem, checkable: bool) -> None:
        if item.data(FILE_PATH_ROLE) or item.data(DIRECTORY_ROLE):
            flags = item.flags()
            item.setFlags(flags | QtCore.Qt.ItemFlag.ItemIsUserCheckable if checkable
                          else flags & ~QtCore.Qt.ItemFlag.ItemIsUserCheckable)
        for row in range(item.rowCount()):
            self._set_checkable(item.child(row), checkable)

    def select_all(self) -> None:
        self._set_all(QtCore.Qt.CheckState.Checked)

    def clear_selection(self) -> None:
        self._set_all(QtCore.Qt.CheckState.Unchecked)

    def _set_all(self, state: QtCore.Qt.CheckState) -> None:
        self._updating = True
        for row in range(self.model.rowCount()):
            item = self.model.item(row)
            if item.data(DIRECTORY_ROLE):
                self._set_descendants(item, state)
                item.setCheckState(state)
            elif item.data(FILE_PATH_ROLE):
                item.setCheckState(state)
                path = item.data(FILE_PATH_ROLE)
                if state == QtCore.Qt.CheckState.Checked:
                    self._selected.add(path)
                else:
                    self._selected.discard(path)
            else:
                self._set_descendants(item, state)
        self._updating = False
        self._update_count()

    def _update_count(self) -> None:
        if self._scan_error:
            self.count_label.setText(self._scan_error)
            return
        total = len(self._all_files)
        selected = total if self._mode == "all" else len(self._selected.intersection(self._all_file_set))
        self.count_label.setText(t("mod_files_count", selected=selected, total=total))
