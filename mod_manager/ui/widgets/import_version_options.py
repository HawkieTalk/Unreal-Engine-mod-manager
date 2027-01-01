from __future__ import annotations

from dataclasses import replace

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ...version_switch import preview_version_update
from ...versions import DEFAULT_VERSION, next_version, normalize_version
from ..theme import tokens
from .style_utils import apply_margins


IMPORT_ACTIONS = {
    "new": "import_version_new",
    "keep": "import_version_keep",
    "replace": "import_version_replace",
}
IMPORT_ACTION_HELP = {
    "keep": "import_version_keep_help",
    "replace": "import_version_replace_help",
}


class ImportVersionOptions(QtWidgets.QWidget):
    def __init__(self, parent, cfg, plans, targets):
        super().__init__(parent)
        self.cfg = cfg
        self.plans = list(plans)
        self.mode_drafts = {}
        self.targets = tuple(sorted(targets, key=lambda mod: (mod.display_name.casefold(), str(mod.src).casefold())))
        self.target_indexes = {mod.src: row for row, mod in enumerate(self.targets)}

        self.incoming = QtWidgets.QComboBox(self)
        for index, plan in enumerate(plans):
            self.incoming.addItem(plan.name)
            self.incoming.setItemData(index, "\n".join(str(source) for source, _relative in plan.files), QtCore.Qt.ToolTipRole)
        self.action = QtWidgets.QComboBox(self)
        for mode, label in IMPORT_ACTIONS.items():
            self.action.addItem(t(label), mode)
            if mode in IMPORT_ACTION_HELP:
                self.action.setItemData(self.action.count() - 1, t(IMPORT_ACTION_HELP[mode]), QtCore.Qt.ToolTipRole)
            if mode != "new" and not self.targets:
                self.action.model().item(self.action.count() - 1).setEnabled(False)
        self.number = QtWidgets.QLineEdit(self)
        self.action_help = QtWidgets.QLabel(self)
        self.action_help.setWordWrap(True)
        self.search = QtWidgets.QLineEdit(self)
        self.search.setPlaceholderText(t("import_version_search"))
        self.search.setAccessibleName(t("import_version_search"))
        self.target_view = QtWidgets.QListView(self)
        self.target_view.setAccessibleName(t("import_version_target"))
        self.target_view.setUniformItemSizes(True)
        self.target_view.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.selection = QtWidgets.QLabel(self)
        self.selection.setWordWrap(True)
        self.target_panel = self._target_panel()

        self.target_model = QtGui.QStandardItemModel(self)
        for mod in self.targets:
            label = mod.display_name
            if mod.display_name != mod.name:
                label = f"{label} ({mod.name})"
            paths = "\n".join(str(member.src) for member in mod.install_files)
            item = QtGui.QStandardItem(f"{label} — {mod.src}")
            item.setData(f"{label}\n{paths}", QtCore.Qt.UserRole)
            item.setToolTip(paths)
            self.target_model.appendRow(item)
        self.proxy = QtCore.QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.target_model)
        self.proxy.setFilterRole(QtCore.Qt.UserRole)
        self.proxy.setFilterCaseSensitivity(QtCore.Qt.CaseInsensitive)
        self.target_view.setModel(self.proxy)

        layout = apply_margins(QtWidgets.QVBoxLayout(self), spacing=tokens.SPACE_MD)
        form = QtWidgets.QFormLayout()
        form.setSpacing(tokens.SPACE_MD)
        form.addRow(t("import_version_incoming"), self.incoming)
        form.addRow(t("import_version_action"), self.action)
        form.addRow(self.action_help)
        form.addRow(t("import_version_number"), self.number)
        layout.addLayout(form)
        layout.addWidget(self.target_panel, 1)
        self.search.textChanged.connect(self._filter_targets)
        self.incoming.currentIndexChanged.connect(self._load)
        self.action.currentIndexChanged.connect(self._change_action)
        self.target_view.selectionModel().currentChanged.connect(self._change_target)
        self.number.textChanged.connect(self._change_number)
        self._load()

    def _target_panel(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget(self)
        layout = apply_margins(QtWidgets.QVBoxLayout(panel), spacing=tokens.SPACE_SM)
        layout.addWidget(self.search)
        layout.addWidget(self.target_view, 1)
        layout.addWidget(self.selection)
        return panel

    def _load(self, *_args) -> None:
        plan = self.plans[self.incoming.currentIndex()]
        with QtCore.QSignalBlocker(self.action):
            self.action.setCurrentIndex(self.action.findData(plan.version_mode))
        self._show_plan(plan)

    def _show_plan(self, plan) -> None:
        self.target_panel.setVisible(plan.version_mode != "new")
        help_key = IMPORT_ACTION_HELP.get(plan.version_mode)
        self.action_help.setText(t(help_key) if help_key else "")
        self.action_help.setVisible(bool(help_key))
        with QtCore.QSignalBlocker(self.number):
            self.number.setText(plan.version)
        self.selection.setText(t("import_version_target_selection", name=plan.target.display_name) if plan.target else "")
        self._select_current_target()

    def _select_current_target(self) -> None:
        plan = self.plans[self.incoming.currentIndex()]
        row = self.target_indexes.get(plan.target.src) if plan.target else None
        index = self.proxy.mapFromSource(self.target_model.index(row, 0)) if row is not None else QtCore.QModelIndex()
        selector = self.target_view.selectionModel()
        with QtCore.QSignalBlocker(selector):
            selector.setCurrentIndex(index, QtCore.QItemSelectionModel.ClearAndSelect)

    def _filter_targets(self, text: str) -> None:
        with QtCore.QSignalBlocker(self.target_view.selectionModel()):
            self.proxy.setFilterFixedString(text)
        self._select_current_target()

    def _change_action(self, *_args) -> None:
        row = self.incoming.currentIndex()
        plan = self.plans[row]
        mode = self.action.currentData()
        source_is_new = plan.version_mode == "new"
        destination_is_new = mode == "new"
        self.mode_drafts[row, source_is_new] = plan
        draft = self.mode_drafts.get((row, destination_is_new))
        target = draft.target if draft else None
        if draft:
            version = draft.version
        else:
            version = (plan.suggested_version or DEFAULT_VERSION) if destination_is_new else ""
        plan = self.plans[row] = replace(plan, version_mode=mode, target=target, version=version)
        self._show_plan(plan)

    def _change_target(self, index, _previous) -> None:
        if not index.isValid():
            return
        row = self.incoming.currentIndex()
        target = self.targets[self.proxy.mapToSource(index).row()]
        if self.plans[row].target is target:
            return
        try:
            version = self.plans[row].suggested_version or next_version(self.cfg, target)
        except (OSError, ValueError):
            version = DEFAULT_VERSION
        plan = self.plans[row] = replace(self.plans[row], target=target, version=version)
        self._show_plan(plan)

    def _change_number(self, number: str) -> None:
        row = self.incoming.currentIndex()
        self.plans[row] = replace(self.plans[row], version=number)

    def validated_plans(self):
        targets = set()
        result = []
        for row, plan in enumerate(self.plans):
            try:
                if plan.version_mode != "new" and plan.target is None:
                    raise ValueError(t("import_version_target_required"))
                number = normalize_version(plan.version)
                destinations = ()
                if plan.target is not None:
                    if plan.target.src in targets:
                        raise ValueError(t("import_version_target_repeated"))
                    targets.add(plan.target.src)
                    destinations = preview_version_update(self.cfg, plan.target, plan, number)
                result.append(replace(plan, version=number, reviewed_destinations=destinations))
            except (OSError, ValueError):
                self.incoming.setCurrentIndex(row)
                raise
        return result
