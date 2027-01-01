from __future__ import annotations

import tempfile
from pathlib import Path
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets

from ...archive_backend import ARCHIVE_EXTENSIONS
from ...artwork import write_temporary_artwork
from ...folder_actions import ensure_paths
from ...dragdrop import read_clipboard_paths
from ...imports import create_plans, execute_plans, ignored_file, prepare_archive
from ...mods import is_image_file
from ...log import logger
from ..image_clipboard import read_clipboard_image
from ...i18n import t
from ..dialogs import prompts
from ..dialogs.archive_import import ArchiveImportDialog
from ..dialogs.base import show_dialog
from ..image_io import encode_png, image_reader, read_image_payload
from ..widgets.drop_target import QtWindowsDropTarget, dropped_paths
from .import_options import choose_import_plans, import_review_rows, import_target_items


class ArchiveImportController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.dialog: ArchiveImportDialog | None = None
        self.archives = []
        self.pending_paths = []
        self.cfg = {}
        self.assets = None
        self.drop_target = None
        self._native_drop = None
        self.closed = False
        self.scans = 0
        self.publishing = False
        self.cancelled = Event()
        self.deferred_inputs = []
        self.version_drafts = {}

    def handle_paths(self, paths, image_target_name: str = "") -> bool:
        virtual_root = getattr(paths, "temporary_root", None)
        virtual = virtual_root is not None
        archives = [path for path in paths if path.suffix.lower() in ARCHIVE_EXTENSIONS and path.is_file() and not ignored_file(path, self.window.cfg)]
        images_only = bool(paths) and all(is_image_file(path) for path in paths)
        if images_only and self.dialog is None:
            return False
        if not archives and not virtual and self.dialog is None:
            return False
        if not ensure_paths(self.window.cfg):
            release = getattr(paths, "close", None)
            if release:
                release()
            return True
        if self.publishing and not self.closed:
            self.deferred_inputs.append((paths, image_target_name))
            self.window._set_status(t('finishing_the_current_import_additional_files_have_been_queued'))
            return True
        if self.closed:
            release = getattr(paths, "close", None)
            if release:
                release()
            return True
        if self.dialog and images_only:
            try:
                if len(paths) == 1:
                    self.assign_image(paths[0], self.dialog.browser.selected_row)
                else:
                    self.dialog.status.setText(t('choose_one_image_for_the_selected_mod'))
            finally:
                release = getattr(paths, "close", None)
                if release:
                    release()
            return True
        if not self.cfg:
            self.cfg = dict(self.window.cfg)
            self.assets = tempfile.TemporaryDirectory(prefix="mods-import-images-")
        inputs = list(archives)
        if virtual:
            inputs = list(paths) if all(path.is_dir() or path.suffix.lower() in ARCHIVE_EXTENSIONS for path in paths) else [Path(virtual_root)]
        else:
            self.pending_paths.extend(path for path in paths if path not in archives and not ignored_file(path, self.cfg))
        if not inputs:
            return True
        self.scans += 1
        cfg = dict(self.cfg)
        if self.dialog:
            self.dialog.set_working(True)

        def worker():
            prepared, errors = [], []
            try:
                for path in inputs:
                    try:
                        archive = prepare_archive(path, cfg, self.cancelled)
                        if virtual and path == Path(virtual_root):
                            archive.name = t('archive_contents')
                            archive.source_name = t('archive_contents')
                        prepared.append(archive)
                    except Exception as exc:
                        errors.append(f"{path.name}: {exc}")
            finally:
                release = getattr(paths, "close", None)
                if release:
                    release()
            if self.closed:
                for archive in prepared:
                    archive.close()
                self._cleanup()
            return prepared, errors

        def done(result):
            prepared, errors = result
            self.scans -= 1
            if self.closed:
                return
            self.archives.extend(prepared)
            if errors:
                prompts.show_warning(self.window, t('archive_import'), "\n".join(errors))
            if self.scans:
                return
            if not self.archives:
                self._cleanup()
                return
            if (self.dialog or len(self.archives) > 1 or self.archives[0].custom_available
                    or len(self.archives[0].units) > 1
                    or (self.archives[0].mode == "together" and self.archives[0].preserve_structure)):
                self._show_manager()
            else:
                self.commit()

        self.window._run_action(t('reading_archives'), worker, done)
        return True

    def _show_manager(self) -> None:
        if self.dialog is None:
            self.dialog = ArchiveImportDialog(self.window)
            self.dialog.importRequested.connect(self.commit)
            self.dialog.pasteRequested.connect(self.paste)
            self.dialog.dropRequested.connect(self.handle_mime)
            self.dialog.browser.imageRequested.connect(self.handle_mime)
            self.dialog.finished.connect(self._finished)
            self.dialog.closing.connect(self._disable_drop_target)

            def native_drop(paths, x, y):
                if self.dialog is None:
                    return
                table = self.dialog.browser.table
                index = table.indexAt(table.viewport().mapFromGlobal(QtCore.QPoint(x, y)))
                if index.isValid():
                    table.setCurrentIndex(index)
                self.handle_paths(paths)

            self._native_drop = native_drop
            self.dialog.browser.dropViewportChanging.connect(self._disable_drop_target)
            self.dialog.browser.dropViewportChanged.connect(self._enable_drop_target)
        self.dialog.browser.destination_root = self.cfg.get("mods_source_dir", "")
        self.dialog.browser.set_archives(self.archives)
        self._enable_drop_target()
        self.dialog.set_working(False)
        show_dialog(self.dialog)

    def handle_mime(self, mime, row: int = -1) -> None:
        if self.dialog is None or self.dialog.working:
            return
        paths = dropped_paths(mime) if mime.hasUrls() else []
        if paths:
            if len(paths) == 1 and is_image_file(paths[0]):
                self.assign_image(paths[0], row if row >= 0 else self.dialog.browser.selected_row)
            else:
                self.handle_paths(paths)
        elif mime.hasImage():
            image = QtGui.QImage(mime.imageData())
            self.assign_image(image, row if row >= 0 else self.dialog.browser.selected_row)

    def paste(self) -> None:
        if self.dialog is None or self.dialog.working:
            return
        paths = read_clipboard_paths()
        if paths:
            self.handle_paths(paths)
            return
        try:
            path = read_clipboard_image()
        except OSError as exc:
            self.dialog.status.setText(t('cannot_assign_preview_value0', value0=str(exc)))
            return
        if path:
            try:
                self.assign_image(path, self.dialog.browser.selected_row)
            finally:
                path.unlink(missing_ok=True)

    def assign_image(self, source: Path | QtGui.QImage, row: int) -> None:
        if self.dialog is None or self.assets is None:
            return
        archive = self.dialog.browser.archive
        if archive is None or archive.mode != "separate" or not 0 <= row < len(archive.units):
            self.dialog.status.setText(t('switch_to_separate_mode_and_select_a_mod_before_assigning_an_image'))
            return
        try:
            if isinstance(source, QtGui.QImage):
                image = source
                data = None
            else:
                with image_reader(source) as reader:
                    image, data = read_image_payload(reader, t('cannot_prepare_the_preview_image'))
            if image.isNull():
                self.dialog.status.setText(t('this_image_could_not_be_read_the_mod_can_still_be_imported'))
                return
            if data is None:
                data = encode_png(image, t('cannot_prepare_the_preview_image'))
            target = write_temporary_artwork(data, prefix="preview-", directory=Path(self.assets.name))
        except OSError as exc:
            self.dialog.status.setText(t('cannot_assign_preview_value0', value0=f'{exc}'))
            return
        archive.images[row] = target
        self.dialog.browser.table.setCurrentIndex(self.dialog.browser.model.index(row, 1))
        self.dialog.browser.model.dataChanged.emit(self.dialog.browser.model.index(row, 1), self.dialog.browser.model.index(row, 1))
        self.dialog.browser.update_preview()
        self.dialog.status.setText(t('preview_assigned_to_value0', value0=f'{archive.units[row].name}'))

    def commit(self) -> None:
        if self.publishing or self.scans or self.closed:
            return
        import_settings = (
            "active_game_profile_id", "mods_source_dir", "game_mods_dir", "mod_mode", "mod_icon_path",
            "mod_extensions", "mod_group_extensions", "install_mode", "import_ignore_extensions",
            "custom_archive_import", "custom_mod_extensions",
        )
        if any(self.cfg.get(key) != self.window.cfg.get(key) for key in import_settings):
            prompts.show_warning(self.window, t('archive_import'), t("archive_import_settings_changed"))
            return
        choose = lambda name: prompts.choose_import_conflict(self.dialog or self.window, name)
        plans = choose_import_plans(
            self.dialog or self.window, self.cfg, create_plans(self.archives, choose),
            import_target_items(self.window, self.cfg), drafts=self.version_drafts,
        )
        if plans is None:
            if self.dialog is None:
                self._cleanup()
            return
        if not plans:
            if self.dialog:
                self.dialog.status.setText(t('no_mods_selected_for_import'))
            else:
                self._cleanup()
            return
        if not prompts.review_plan(self.dialog or self.window, t("review_import"),
                                   import_review_rows(self.cfg, plans)):
            if self.dialog is None:
                self._cleanup()
            return
        self.publishing = True
        if self.dialog:
            self.dialog.set_working(True)

        def worker():
            try:
                return execute_plans(self.cfg, plans, self.cancelled)
            except Exception as exc:
                logger.exception(t('archive_import_failed'))
                return [], [str(exc)]
            finally:
                if self.closed:
                    self._cleanup()

        def done(result):
            self.publishing = False
            imported, errors = result
            self.window.errors.record_import(imported, errors, self.cfg, plans)
            pending = list(self.pending_paths)
            deferred = self.deferred_inputs
            self.deferred_inputs = []
            for plan in plans:
                if plan.image or plan.target:
                    self.window._invalidate_mod_image(plan.destination_name)
            self.window.refresh_mods()
            self.window._set_status(t('imported_mods_value0_failed_value1', value0=f'{len(imported)}', value1=f'{len(errors)}'))
            if errors:
                prompts.show_warning(self.dialog or self.window, t('archive_import'), "\n".join(errors))
            if self.dialog:
                self.dialog.set_working(False)
                self.dialog.accept()
            else:
                self._cleanup()
            if pending and not self.closed:
                self.window._import_regular_paths(pending)
            for paths, target in deferred:
                if not self.closed:
                    self.window._import_paths(paths, target)

        self.window._run_action(t("importing_archives"), worker, done, mod_names=tuple(plan.destination_name for plan in plans))

    def _finished(self, _result) -> None:
        dialog = self.dialog
        self.dialog = None
        if dialog is not None:
            dialog.deleteLater()
        self._cleanup()

    def _disable_drop_target(self) -> None:
        if self.drop_target is not None:
            self.drop_target.disable()
            self.drop_target = None

    def _enable_drop_target(self) -> None:
        if self.dialog is None or self._native_drop is None:
            return
        viewport = self.dialog.browser.drop_viewport
        if self.drop_target is not None and self.drop_target.viewport is viewport:
            return
        self._disable_drop_target()
        self.drop_target = QtWindowsDropTarget(viewport, self._native_drop)

    def _cleanup(self) -> None:
        self._disable_drop_target()
        for archive in self.archives:
            archive.close()
        self.archives.clear()
        self.pending_paths.clear()
        self.version_drafts.clear()
        for paths, _target in self.deferred_inputs:
            release = getattr(paths, "close", None)
            if release:
                release()
        self.deferred_inputs.clear()
        self.cfg = {}
        if self.assets is not None:
            self.assets.cleanup()
            self.assets = None

    def shutdown(self) -> None:
        self.closed = True
        self.cancelled.set()
        self._disable_drop_target()
        if not self.scans and not self.publishing:
            self._cleanup()
