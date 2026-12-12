from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...imports import PreparedArchive
from ...import_preview import destination_rows, preview_plans
from ...i18n import t
from .plan_review import PlanTree
from ...settings_schema import ARCHIVE_CUSTOM_MOD_MODE_FIELD, ARCHIVE_IMPORT_KIND_FIELD, label_for, spec_for
from ..image_io import read_preview_image
from ..models.archive_model import ArchiveModModel
from ..models.columns import configure_header
from ..theme import tokens
from .archive_selector import ArchiveSelector
from .archive_root import ArchiveRootPicker
from .form import FormBuilder, write_field
from .style_utils import apply_margins
from .toolbar import IconToolbar


class ArchiveBrowser(QtWidgets.QWidget):
    archiveChanged = QtCore.Signal(int)
    imageRequested = QtCore.Signal(object, int)
    pathsDropped = QtCore.Signal(object)
    dropViewportChanging = QtCore.Signal()
    dropViewportChanged = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.archives: list[PreparedArchive] = []
        self._root_mode = None
        self.selector = ArchiveSelector(self)
        self.selector_model = self.selector.model()
        self.selector.selectionModel().currentChanged.connect(self._switch_archive)
        self.filename = QtWidgets.QLabel(self)
        self.filename.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.filename.setWordWrap(True)
        self.custom_options = FormBuilder(QtWidgets.QWidget(self))
        self.import_kind = self.custom_options.add_spec(ARCHIVE_IMPORT_KIND_FIELD, "regular")
        self.import_kind.setAccessibleName(ARCHIVE_IMPORT_KIND_FIELD.label)
        self.import_kind.currentIndexChanged.connect(self._import_kind_changed)
        self.custom_mod_mode = self.custom_options.add_spec(ARCHIVE_CUSTOM_MOD_MODE_FIELD, "standard")
        self.custom_mod_mode.setAccessibleName(ARCHIVE_CUSTOM_MOD_MODE_FIELD.label)
        self.custom_mod_mode.currentIndexChanged.connect(self._custom_mode_changed)
        self.regular_unavailable = QtWidgets.QLabel(t("archive_import_regular_unavailable"), self)
        self.regular_unavailable.setWordWrap(True)
        self.custom_options.add_row_widget(self.regular_unavailable)
        self.custom_options.host.hide()
        self.together = QtWidgets.QCheckBox(t('add_files_together'), self)
        self.together.setToolTip(spec_for("archive_import_mode").tooltip)
        self.preserve = QtWidgets.QCheckBox(label_for("archive_preserve_structure"), self)
        self.preserve.setToolTip(spec_for("archive_preserve_structure").tooltip)
        self.together.toggled.connect(self._mode_changed)
        self.preserve.toggled.connect(self._preserve_changed)
        self.model = ArchiveModModel(self)
        self.table = QtWidgets.QTableView(self)
        self.table.setModel(self.model)
        configure_header(self.table, self.model.COLUMNS)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, tokens.ARCHIVE_CHECK_COLUMN_WIDTH)
        self.table.setColumnWidth(1, tokens.ARCHIVE_NAME_COLUMN_WIDTH)
        self.table.selectionModel().currentChanged.connect(self.update_preview)
        self.table.setAcceptDrops(True)
        self.table.viewport().setAcceptDrops(True)
        self.table.viewport().installEventFilter(self)
        self.preview = QtWidgets.QLabel(t('select_a_mod_to_assign_a_preview'), self)
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setWordWrap(True)
        self.preview.setFixedSize(tokens.ARCHIVE_PREVIEW_SIZE, tokens.ARCHIVE_PREVIEW_SIZE)
        self.toolbar = IconToolbar(self)
        selection = self.toolbar.add_section("selection", t('selection'))
        selection.add_text_action("select_all", t('select_all'), "add", t('select_every_mod'), lambda: self.model.select_all(True))
        selection.add_text_action("select_none", t('select_none'), "clear", t('clear_the_mod_selection'), lambda: self.model.select_all(False))
        artwork = self.toolbar.add_section("preview", t('preview'))
        artwork.add_action("clear_image", "clear", t('clear_the_selected_mod_preview'), self.clear_preview)
        self.toolbar.add_stretch()
        options = apply_margins(QtWidgets.QHBoxLayout(), spacing=tokens.SPACE_LG)
        options.addWidget(self.together)
        options.addWidget(self.preserve)
        options.addStretch()
        self.root_picker = ArchiveRootPicker(self)
        self.root_picker.rootChanged.connect(self._root_changed)
        content = apply_margins(QtWidgets.QHBoxLayout(), spacing=tokens.SPACE_LG)
        content.addWidget(self.table, 1)
        content.addWidget(self.preview)
        content.addWidget(self.root_picker, 1)
        layout = apply_margins(QtWidgets.QVBoxLayout(self), spacing=tokens.SPACE_LG)
        layout.addWidget(self.selector)
        layout.addWidget(self.filename)
        layout.addWidget(self.custom_options.host)
        layout.addLayout(options)
        layout.addWidget(self.toolbar)
        layout.addLayout(content, 1)
        self.destination_root = ""
        self.destination_summary = QtWidgets.QLabel(self)
        self.destination_summary.setWordWrap(True)
        self.destination_tree = PlanTree(self)
        layout.addWidget(self.destination_summary)
        layout.addWidget(self.destination_tree, 1)
        self.model.dataChanged.connect(self.update_destination_preview)
        self.model.modelReset.connect(self.update_destination_preview)

    def update_destination_preview(self, *_args) -> None:
        if not hasattr(self, "destination_tree"):
            return
        plans = preview_plans(self.archives)
        self.destination_summary.setText(t("import_selection_summary", mods=len(plans), archives=len(self.archives),
                                           files=sum(len(plan.files) for plan in plans)))
        self.destination_tree.set_rows(destination_rows(self.destination_root, plans))

    @property
    def archive(self) -> PreparedArchive | None:
        index = self.selector.currentIndex().row()
        return self.archives[index] if 0 <= index < len(self.archives) else None

    @property
    def selected_row(self) -> int:
        return self.table.currentIndex().row()

    def set_archives(self, archives: list[PreparedArchive]) -> None:
        current = max(0, self.selector.currentIndex().row())
        previous = self.archive
        self.archives = archives
        with QtCore.QSignalBlocker(self.selector.selectionModel()):
            self.selector.set_names([archive.source_name or archive.name for archive in archives])
            if archives:
                self.selector.setCurrentIndex(self.selector_model.index(min(current, len(archives) - 1)))
        self.filename.setVisible(len(archives) == 1)
        if self.archive is not previous:
            self._switch_archive(self.selector.currentIndex(), QtCore.QModelIndex())
        else:
            self.update_destination_preview()

    def _switch_archive(self, current, _previous) -> None:
        archive = self.archive
        if archive is not None:
            self.filename.setText(archive.source_name or archive.name)
        self._refresh_archive()
        self.archiveChanged.emit(current.row())

    def _refresh_archive(self) -> None:
        archive = self.archive
        self.custom_options.host.setVisible(archive is not None and archive.custom_available)
        if archive is None:
            self.model.set_archive(None)
            return
        self.custom_options.set_row_visible(ARCHIVE_CUSTOM_MOD_MODE_FIELD.key, archive.custom)
        self.import_kind.setEnabled(archive.regular_available)
        self.regular_unavailable.setVisible(not archive.regular_available)
        individual = archive.custom and archive.custom_mod_mode == "standard"
        for option, setting in ((self.together, "archive_import_mode"), (self.preserve, "archive_preserve_structure")):
            option.setEnabled(not individual)
            option.setToolTip(t("archive_custom_standard_help") if individual else spec_for(setting).tooltip)
        with (QtCore.QSignalBlocker(self.import_kind), QtCore.QSignalBlocker(self.custom_mod_mode),
              QtCore.QSignalBlocker(self.together), QtCore.QSignalBlocker(self.preserve)):
            write_field(self.import_kind, "custom" if archive.custom else "regular")
            write_field(self.custom_mod_mode, archive.custom_mod_mode)
            self.together.setChecked(archive.mode == "together")
            self.preserve.setChecked(archive.preserve_structure)
        self.model.set_archive(archive)
        self._update_actions()
        self.update_preview()

    def _import_kind_changed(self, _index: int) -> None:
        archive = self.archive
        if archive is not None:
            archive.set_import_kind(self.import_kind.currentData() == "custom")
            self._refresh_archive()

    def _custom_mode_changed(self, _index: int) -> None:
        archive = self.archive
        if archive is not None:
            archive.set_custom_mod_mode(self.custom_mod_mode.currentData())
            self._refresh_archive()

    def _update_actions(self) -> None:
        separate = self.archive is not None and self.archive.mode == "separate"
        root_mode = bool(self.archive and not separate and self.archive.preserve_structure)
        changed = root_mode != self._root_mode
        if changed:
            self.dropViewportChanging.emit()
        self._root_mode = root_mode
        self.root_picker.set_archive(self.archive)
        self.table.setVisible(not root_mode)
        self.preview.setVisible(separate)
        self.toolbar.setVisible(separate)
        if changed:
            self.dropViewportChanged.emit()
        for key in ("select_all", "select_none", "clear_image"):
            self.toolbar.set_enabled(key, separate)

    @property
    def drop_viewport(self):
        return self.root_picker.tree.viewport() if self._root_mode else self.table.viewport()

    def _mode_changed(self, together: bool) -> None:
        if self.archive is not None:
            self.archive.mode = "together" if together else "separate"
            self.model.set_archive(self.archive)
            self._update_actions()
            self.update_preview()

    def _preserve_changed(self, preserve: bool) -> None:
        if self.archive is not None:
            self.archive.preserve_structure = preserve
            self._update_actions()
            self.update_destination_preview()

    def _root_changed(self) -> None:
        self.update_destination_preview()
        self.model.modelReset.emit()

    def update_preview(self, *_args) -> None:
        archive = self.archive
        path = archive.images.get(self.selected_row) if archive and archive.mode == "separate" else None
        pixmap = QtGui.QPixmap.fromImage(read_preview_image(path)) if path else QtGui.QPixmap()
        self.preview.clear()
        if pixmap.isNull():
            self.preview.setText(t('select_a_mod_to_assign_a_preview') if archive and archive.mode == "separate" else t('files_will_be_added_together'))
        else:
            self.preview.setPixmap(pixmap.scaled(self.preview.size(), QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))

    def clear_preview(self) -> None:
        if self.archive is not None:
            row = self.selected_row
            self.archive.images.pop(row, None)
            self.model.dataChanged.emit(self.model.index(row, 1), self.model.index(row, 1))
            self.update_preview()

    def eventFilter(self, source, event):
        if source is self.table.viewport():
            if event.type() in (QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove):
                if event.mimeData().hasUrls() or event.mimeData().hasImage():
                    event.acceptProposedAction()
                    return True
            if event.type() == QtCore.QEvent.Drop:
                index = self.table.indexAt(event.position().toPoint())
                if index.isValid():
                    self.table.setCurrentIndex(index)
                self.imageRequested.emit(event.mimeData(), index.row())
                event.acceptProposedAction()
                return True
        return super().eventFilter(source, event)
