from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ...i18n import t
from ...settings_schema import spec_for
from ...trash import preview_path
from ..image_cache import ImageCache
from ..models.trash_model import TrashTableModel
from ..theme import tokens
from ..theme.colors import build_palette
from .collection_page import configure_tiles
from .item_feedback import AnimatedItemDelegate, ItemFeedback
from .segmented_control import SegmentedControl
from .style_utils import apply_margins
from .toolbar import IconToolbar
from .trash_cards import TrashTileDelegate


class TrashItems(QtWidgets.QStackedWidget):
    def __init__(self, model: TrashTableModel, delegate: TrashTileDelegate, parent: QtWidgets.QWidget):
        super().__init__(parent)
        self.table = QtWidgets.QTableView(self)
        self.table.setModel(model)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(tokens.TABLE_ROW_HEIGHT)
        self.table.setShowGrid(False)
        self.table.setItemDelegate(AnimatedItemDelegate(self.table))

        self.tiles = QtWidgets.QListView(self)
        configure_tiles(self.tiles, self.table.selectionModel(), delegate)
        self.tiles.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tiles.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        for view in (self.table, self.tiles):
            ItemFeedback(view)
            self.addWidget(view)

    def stretch_name_column(self) -> None:
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)


class TrashView(QtWidgets.QWidget):
    restoreRequested = QtCore.Signal()
    deleteRequested = QtCore.Signal()
    refreshRequested = QtCore.Signal()
    modeChanged = QtCore.Signal(str)

    def __init__(self, parent=None, cfg=None, runner=None):
        super().__init__(parent)
        self.entries = []
        self._preview_paths = ()
        self.cfg = cfg if cfg is not None else {}
        self.mode = self.cfg.get("trash_view_mode", "list")
        self.images = ImageCache(runner, lambda cfg, _name: cfg.get("trash_preview"), self) if runner else None
        self.model = TrashTableModel(self)
        self.tile_delegate = TrashTileDelegate(self.cfg, self.images, build_palette("light"), self)
        self.stack = TrashItems(self.model, self.tile_delegate, self)
        self.table = self.stack.table
        self.tiles = self.stack.tiles
        spec = spec_for("trash_view_mode")
        self.mode_control = SegmentedControl((
            ("list", t("trash_list"), "list", spec.tooltip),
            ("tiles", t("trash_tiles"), "tiles", spec.tooltip),
        ), self)
        self.mode_control.setToolTip(spec.tooltip)
        self.mode_control.valueChanged.connect(self.set_mode)
        if self.images:
            self.images.ready.connect(lambda _key: self.tiles.viewport().update())
        self.status = QtWidgets.QLabel(t("trash_empty"), self)
        self.status.setWordWrap(True)
        self.toolbar = self._build_toolbar()
        layout = apply_margins(QtWidgets.QVBoxLayout(self), spacing=tokens.SPACE_LG)
        layout.addWidget(self.mode_control)
        layout.addWidget(self.status)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.toolbar)
        self.table.selectionModel().selectionChanged.connect(self.update_actions)
        self.pending = set()
        self.badge_timer = QtCore.QTimer(self)
        self.badge_timer.setInterval(tokens.TRASH_BADGE_REFRESH_MS)
        self.badge_timer.timeout.connect(self.refresh_days)
        self.badge_timer.start()
        self.update_actions()
        self.set_mode(self.mode, persist=False)

    def _build_toolbar(self) -> IconToolbar:
        toolbar = IconToolbar(self)
        section = toolbar.add_section("trash", t("trash"))
        section.add_text_action("restore", t("trash_restore"), "reset", t("trash_restore_help"), self.restoreRequested.emit)
        section.add_text_action("delete", t("trash_delete"), "delete", t("trash_delete_help"), self.deleteRequested.emit)
        section.add_text_action("refresh", t("refresh"), "refresh", t("refresh"), self.refreshRequested.emit)
        toolbar.add_stretch()
        return toolbar

    def set_mode(self, mode, *, persist=True):
        self.mode = mode if mode in ("list", "tiles") else "list"
        self.mode_control.set_value(self.mode)
        self.stack.setCurrentWidget(self.tiles if self.mode == "tiles" else self.table)
        if persist:
            self.modeChanged.emit(self.mode)

    def refresh_days(self):
        self.model.refresh_days()

    def selected_entries(self):
        rows = {index.row() for index in self.table.selectionModel().selectedIndexes()}
        return [self.entries[row] for row in sorted(rows) if row < len(self.entries)]

    def update_actions(self, *_args) -> None:
        selected = self.selected_entries()
        available = bool(selected) and not any(entry.identifier in self.pending for entry in selected)
        self.toolbar.set_enabled("restore", available and all(not entry.missing for entry in selected))
        self.toolbar.set_enabled("delete", available)

    def set_entries(self, entries) -> None:
        entries = list(entries)
        previews = tuple(preview_path(entry, self.cfg) for entry in entries)
        if self.images:
            self.images.reset()
        if entries == self.entries and previews == self._preview_paths:
            self.tiles.viewport().update()
            self.refresh_days()
            return
        selected = {entry.identifier for entry in self.selected_entries()}
        self.entries = entries
        self._preview_paths = previews
        self.model.reset_entries()
        self.stack.stretch_name_column()
        for row, (entry, preview) in enumerate(zip(entries, previews)):
            self.model.append_entry(entry, preview)
            if entry.identifier in selected:
                index = self.model.index(row, 0)
                flags = QtCore.QItemSelectionModel.SelectionFlag
                self.table.selectionModel().select(index, flags.Select | flags.Rows)
        self.status.setText(t("trash_help") if entries else t("trash_empty"))
        self.status.setVisible(not entries)
        self.update_actions()
        self.refresh_days()

    def shutdown(self):
        self.badge_timer.stop()
        if self.images:
            self.images.shutdown()
