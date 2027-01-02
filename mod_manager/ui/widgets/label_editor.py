from __future__ import annotations

from collections.abc import Mapping

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ...labels import AUTOMATIC, LabelDefinition
from ...settings_schema import LABEL_MODE_FIELD, LABEL_MEMBERS_FIELD
from ..theme import tokens
from .detail_view import DetailPanel
from .select import select_box
from .style_utils import apply_margins
from .toolbar import IconToolbar
from .completer import FullTextDelegate
from .label_fragments import FragmentDraft, FragmentEditor, FragmentSearchHeader
from .label_fields import LabelFields, LabelNameEdit
from .label_icon_editor import LabelIconEditor
from .label_lists import LabelListView, LabelMatchesModel, matching_mods_view, update_label_item
from .buttons import icon_button


class ModChoicesModel(QtCore.QAbstractListModel):
    checkedChanged = QtCore.Signal(str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: list[str] = []
        self.checked: set[str] = set()

    def set_choices(self, names: list[str], checked: set[str]) -> None:
        self.beginResetModel()
        self.names = list(names)
        self.checked = set(checked)
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.names)

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        name = self.names[index.row()]
        if role in (QtCore.Qt.DisplayRole, QtCore.Qt.ToolTipRole):
            return name
        if role == QtCore.Qt.CheckStateRole:
            return QtCore.Qt.Checked if name in self.checked else QtCore.Qt.Unchecked
        return None

    def flags(self, index):
        return super().flags(index) | QtCore.Qt.ItemIsUserCheckable

    def setData(self, index, value, role=QtCore.Qt.EditRole) -> bool:
        if not index.isValid() or role != QtCore.Qt.CheckStateRole:
            return False
        checked = value == QtCore.Qt.Checked or value == QtCore.Qt.Checked.value
        name = self.names[index.row()]
        if checked:
            self.checked.add(name)
        else:
            self.checked.discard(name)
        self.dataChanged.emit(index, index, [role])
        self.checkedChanged.emit(name, checked)
        return True


class LabelEditor(QtWidgets.QWidget):
    labelSelected = QtCore.Signal(str)
    nameEdited = QtCore.Signal(str)
    ruleEdited = QtCore.Signal()
    membershipChanged = QtCore.Signal(str, bool)
    addRequested = QtCore.Signal()
    deleteRequested = QtCore.Signal()
    retryRequested = QtCore.Signal()
    reloadRequested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.list_view = LabelListView()
        self.list_model = QtGui.QStandardItemModel(self)
        self.list_view.setModel(self.list_model)
        self.details = DetailPanel()
        self.name_edit = LabelNameEdit()
        self.mode_box = select_box()
        self.mode_box.addItems(LABEL_MODE_FIELD.choices)
        self.terms_edit = FragmentEditor()
        self.details.add_heading(t('label_settings'))
        self.artwork = LabelIconEditor(self)
        self.fields = LabelFields(self.name_edit, self.mode_box, self.artwork.groups)
        self.details.add_widget(self.fields)
        self.search_edit = QtWidgets.QLineEdit()
        search_name = t('find_mods_in_the_lists_below')
        self.search_edit.setPlaceholderText(search_name)
        self.search_edit.setToolTip(t('search_the_complete_mod_catalog_and_matching_mods_by_name'))
        self.search_edit.setAccessibleName(search_name)
        self.fragment_header = FragmentSearchHeader(self.terms_edit.take_header(), self.search_edit)
        self.details.add_widget(self.fragment_header)
        self.details.add_widget(self.terms_edit)
        self.details.layout.setAlignment(QtCore.Qt.Alignment())
        self.manual_heading = QtWidgets.QLabel(LABEL_MEMBERS_FIELD.label)
        self.manual_heading.setToolTip(LABEL_MEMBERS_FIELD.tooltip)
        self.details.add_widget(self.manual_heading)
        self.manual_model = ModChoicesModel(self)
        self.manual_proxy = self._proxy(self.manual_model)
        self.manual_view = self._list(self.manual_proxy)
        self.manual_view.setToolTip(LABEL_MEMBERS_FIELD.tooltip)
        self.details.add_widget(self.manual_view)
        self.details.layout.setStretchFactor(self.manual_view, 1)
        self.matches_heading = QtWidgets.QLabel()
        self.details.add_widget(self.matches_heading)
        self.matches_model = LabelMatchesModel(self)
        self.matches_proxy = self._proxy(self.matches_model)
        self.matches_view = matching_mods_view(self.matches_proxy)
        self.details.add_widget(self.matches_view)
        self.details.layout.setStretchFactor(self.matches_view, 1)
        self.search_edit.textChanged.connect(self.manual_proxy.setFilterFixedString)
        self.search_edit.textChanged.connect(self.matches_proxy.setFilterFixedString)
        self.toolbar = IconToolbar()
        actions = self.toolbar.add_section("labels", t('labels'))
        actions.add_text_action("add", t('new_label'), "add", t('new_label'), self.addRequested.emit)
        actions.add_action("delete", "delete", t('delete_label'), self.deleteRequested.emit)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.retry = icon_button("reset", t("retry_label_save"))
        self.reload = icon_button("reset", t("reload_saved_labels"))
        self.retry.hide()
        self.reload.hide()
        status_row = apply_margins(QtWidgets.QHBoxLayout(), margins=None, spacing=tokens.SPACE_SM)
        status_row.addWidget(self.status, 1)
        status_row.addWidget(self.retry)
        status_row.addWidget(self.reload)
        self.splitter = QtWidgets.QSplitter()
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.list_view)
        self.splitter.addWidget(self.details)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setSizes([tokens.LABEL_LIST_DEFAULT_WIDTH, tokens.DEFAULT_WIDTH - tokens.LABEL_LIST_DEFAULT_WIDTH])
        layout = apply_margins(QtWidgets.QVBoxLayout(self), margins=None, spacing=tokens.SPACE_LG)
        layout.addWidget(self.splitter, 1)
        layout.addLayout(status_row)
        layout.addWidget(self.toolbar)
        self.list_view.selectionModel().currentChanged.connect(self._select)
        self.name_edit.textEdited.connect(self.nameEdited)
        self.mode_box.currentIndexChanged.connect(self.ruleEdited)
        self.terms_edit.changed.connect(self.ruleEdited)
        self.terms_edit.validationFailed.connect(self.set_status)
        self.manual_model.checkedChanged.connect(self.membershipChanged)
        self.retry.clicked.connect(self.retryRequested)
        self.reload.clicked.connect(self.reloadRequested)

    def _select(self, index: QtCore.QModelIndex, _previous: QtCore.QModelIndex) -> None:
        if index.isValid():
            self.labelSelected.emit(index.data(QtCore.Qt.UserRole))

    def set_labels(self, definitions: Mapping[str, LabelDefinition], counts: Mapping[str, int]) -> None:
        self.list_model.clear()
        for name in sorted(definitions, key=str.casefold):
            definition = definitions[name]
            item = self._new_item()
            update_label_item(item, name, definition.mode, counts[name], definition)
            self.list_model.appendRow(item)

    def refresh_labels(self, definitions: Mapping[str, LabelDefinition], counts: Mapping[str, int]) -> None:
        model = self.list_model
        with QtCore.QSignalBlocker(self.list_view.selectionModel()):
            for row in reversed(range(model.rowCount())):
                if model.item(row).data(QtCore.Qt.UserRole) not in definitions:
                    model.removeRow(row)
            items = {model.item(row).data(QtCore.Qt.UserRole): model.item(row) for row in range(model.rowCount())}
            for name, definition in definitions.items():
                item = items.get(name)
                if item is None:
                    item = self._new_item()
                    model.appendRow(item)
                update_label_item(item, name, definition.mode, counts[name], definition)
            model.sort(0)

    @staticmethod
    def _new_item() -> QtGui.QStandardItem:
        item = QtGui.QStandardItem()
        item.setEditable(False)
        return item

    def select_label(self, name: str) -> None:
        model = self.list_model
        current = next(
            (row for row in range(model.rowCount()) if model.item(row).data(QtCore.Qt.UserRole) == name), 0,
        )
        self.list_view.setCurrentIndex(model.index(current, 0))

    def rename_selected_label(self, name: str) -> None:
        self.list_model.itemFromIndex(self.list_view.currentIndex()).setData(name, QtCore.Qt.UserRole)

    def bind_label(
        self, name: str, definition: LabelDefinition, draft: FragmentDraft, mod_names: list[str], members: set[str],
    ) -> None:
        automatic = definition.mode == AUTOMATIC
        self.details.setEnabled(True)
        self.name_edit.setText(name)
        self.mode_box.setCurrentIndex(1 if automatic else 0)
        self.artwork.set_definition(definition)
        self.terms_edit.bind(draft)
        self.manual_model.set_choices(mod_names, members)
        self.set_automatic(automatic)

    def clear_label(self) -> None:
        self.name_edit.clear()
        self.terms_edit.bind(FragmentDraft())
        self.manual_model.set_choices([], set())
        self.details.setEnabled(False)
        self.matches_model.set_matches([], [])
        self.matches_heading.setText(t("matching_mods_0"))

    def refresh_definition(self, definition: LabelDefinition) -> None:
        automatic = definition.mode == AUTOMATIC
        with QtCore.QSignalBlocker(self.mode_box):
            self.mode_box.setCurrentIndex(1 if automatic else 0)
        self.set_automatic(automatic)
        self.artwork.set_definition(definition)

    def show_matches(self, name: str, definition: LabelDefinition, matches: list[str]) -> None:
        terms = definition.terms if definition.mode == AUTOMATIC else []
        self.matches_model.set_matches(matches, terms)
        self.matches_heading.setText(t("matching_mods_value0", value0=len(matches)))
        item = self.list_model.itemFromIndex(self.list_view.currentIndex())
        update_label_item(item, name, definition.mode, len(matches), definition)

    def focus_name(self) -> None:
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def show_recovery_actions(self, visible: bool) -> None:
        self.retry.setVisible(visible)
        self.reload.setVisible(visible)

    def _proxy(self, model):
        proxy = QtCore.QSortFilterProxyModel(self)
        proxy.setSourceModel(model)
        proxy.setFilterCaseSensitivity(QtCore.Qt.CaseInsensitive)
        return proxy

    def _list(self, model):
        view = QtWidgets.QListView()
        view.setModel(model)
        view.setItemDelegate(FullTextDelegate(view))
        view.setMinimumHeight(tokens.LABEL_EDITOR_LIST_HEIGHT)
        view.setUniformItemSizes(True)
        return view

    def set_automatic(self, automatic: bool) -> None:
        show_terms = automatic or self.terms_edit.draft.editing is not None
        self.terms_edit.setVisible(show_terms)
        self.fragment_header.set_terms_visible(show_terms)
        self.manual_heading.setVisible(not automatic)
        self.manual_view.setVisible(not automatic)
        self.matches_view.setColumnHidden(1, not automatic)
