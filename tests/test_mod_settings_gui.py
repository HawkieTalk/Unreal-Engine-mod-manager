from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from mod_manager.custom_mod_settings import ModInstallSettings
from mod_manager.i18n import t
from mod_manager.ui.dialogs.mod_settings import ModSettingsDialog
from mod_manager.ui.widgets.mod_file_selection import FILE_PATH_ROLE
from mod_manager.ui.theme.colors import build_palette
from mod_manager.ui.theme.stylesheet import build_stylesheet
from mod_manager.ui.widgets.detail_view import PathButton
from tests.qt_support import dispose
from tests.window_fixture import WindowTestCase


class ModSettingsGuiTests(WindowTestCase):
    def test_folder_file_selection_starts_empty_and_keeps_saved_missing_paths_visible(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "Folder mod"
            (source / "nested").mkdir(parents=True)
            (source / "nested" / "chosen.pak").write_bytes(b"chosen")
            (source / "extra.pak").write_bytes(b"extra")
            mod = replace(self.mods[1], name=source.name, src=source, dest=Path(self.cfg["game_mods_dir"]) / source.name,
                          is_dir=True, files=(), installed=False)
            dialog = ModSettingsDialog(self.window, self.cfg, mod)
            try:
                selection = dialog.file_selection
                self.assertEqual(selection.mode_control.buttons["all"].isChecked(), True)
                selection.mode_control.buttons["selected"].click()
                self.assertEqual(dialog.settings.selected_files, ())

                chosen = selection.model.findItems("chosen.pak", QtCore.Qt.MatchFlag.MatchRecursive)[0]
                chosen.setCheckState(QtCore.Qt.CheckState.Checked)
                self.assertEqual(dialog.settings.selected_files, ("nested/chosen.pak",))
                selection.mode_control.buttons["all"].click()
                self.assertIsNone(dialog.settings.selected_files)
                selection.mode_control.buttons["selected"].click()
                self.assertEqual(dialog.settings.selected_files, ("nested/chosen.pak",))
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            finally:
                dispose(dialog)

            stale = replace(mod, custom_settings=ModInstallSettings(selected_files=("removed.pak",)))
            dialog = ModSettingsDialog(self.window, self.cfg, stale)
            try:
                missing = dialog.file_selection.model.findItems("removed.pak", QtCore.Qt.MatchFlag.MatchRecursive)[0]
                self.assertEqual(missing.data(FILE_PATH_ROLE), "removed.pak")
                self.assertIn("removed.pak", dialog.settings.selected_files)
                dialog.accept()
                self.assertEqual(dialog.result(), 0)
                self.assertIn("removed.pak", dialog._validation_message.text())
            finally:
                dispose(dialog)

    def test_folder_chooser_uses_the_profile_or_a_valid_draft_and_preserves_cancelled_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile_folder = Path(temporary) / "profile"
            profile_folder.mkdir()
            draft_folder = Path(temporary) / "draft"
            draft_folder.mkdir()
            missing_folder = Path(temporary) / "missing"
            cfg = {**self.cfg, "game_mods_dir": str(profile_folder)}
            dialog = ModSettingsDialog(self.window, cfg, self.mods[1])
            try:
                with patch("mod_manager.ui.dialogs.prompts.choose_directory", return_value=str(draft_folder)) as choose:
                    dialog.form.buttons["browse_folder"].click()
                self.assertEqual(choose.call_args.args[-1], str(profile_folder))
                self.assertEqual(dialog.folder_edit.text(), str(draft_folder))
                with patch("mod_manager.ui.dialogs.prompts.choose_directory", return_value="") as choose:
                    dialog.form.buttons["browse_folder"].click()
                    self.assertEqual(choose.call_args.args[-1], str(draft_folder))
                    self.assertEqual(dialog.folder_edit.text(), str(draft_folder))
                    dialog.folder_edit.setText(str(missing_folder))
                    dialog.form.buttons["browse_folder"].click()
                    self.assertEqual(choose.call_args.args[-1], str(profile_folder))
                    self.assertEqual(dialog.folder_edit.text(), str(missing_folder))
            finally:
                dispose(dialog)

    def test_automatic_opens_custom_draft_with_two_labeled_modes(self):
        dialog = ModSettingsDialog(self.window, self.cfg, self.mods[1])
        try:
            buttons = dialog.mode_control.buttons
            self.assertEqual(buttons["automatic"].text(), t("automatic"))
            self.assertEqual(buttons["custom"].text(), t("mod_settings_custom"))
            self.assertTrue(buttons["custom"].isChecked())
            self.assertEqual(Path(dialog.folder_edit.text()), Path(self.cfg["game_mods_dir"]))
            with tempfile.TemporaryDirectory() as folder:
                dialog.folder_edit.setText(folder)
                dialog.display_name_edit.setText("Custom preview name")
                dialog.install_mode.setCurrentIndex(dialog.install_mode.findData("copy"))
                buttons["automatic"].click()
                self.assertFalse(dialog.folder_edit.isEnabled())
                self.assertFalse(dialog.install_mode.isEnabled())
                self.assertFalse(dialog.display_name_edit.isEnabled())
                buttons["custom"].click()
                self.assertEqual(dialog.folder_edit.text(), folder)
                self.assertEqual(dialog.install_mode.currentData(), "copy")
                self.assertEqual(dialog.display_name_edit.text(), "Custom preview name")
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
                self.assertEqual(dialog.settings.mode, "custom")
                self.assertEqual(Path(dialog.settings.folder).resolve(), Path(folder).resolve())
                self.assertEqual(dialog.settings.install_mode, "copy")
                self.assertEqual(dialog.settings.display_name, "Custom preview name")
        finally:
            dispose(dialog)

    def test_automatic_covers_the_full_custom_panel_without_resizing_it(self):
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                self.assert_automatic_panel(theme)

    def assert_automatic_panel(self, theme):
        dialog = ModSettingsDialog(self.window, self.cfg, self.mods[1])
        try:
            dialog.setStyleSheet(build_stylesheet(build_palette(theme)))
            dialog.show()
            QtWidgets.QApplication.processEvents()
            fields = dialog.form.host
            panel = fields.parentWidget()
            size = fields.size()
            buttons = dialog.mode_control.buttons
            sample = panel.rect().center() / 2
            original = panel.grab().toImage().pixelColor(sample)

            buttons["automatic"].click()
            QtWidgets.QApplication.processEvents()
            self.assertEqual(fields.size(), size)
            self.assertTrue(dialog.folder_edit.isVisibleTo(dialog))
            self.assertFalse(dialog.folder_edit.isEnabled())
            caption, = (label for label in panel.findChildren(QtWidgets.QLabel) if label.text() == t("automatic"))
            cover = caption.parentWidget()
            self.assertTrue(caption.isVisibleTo(dialog))
            self.assertTrue(any(not label.pixmap().isNull() for label in cover.findChildren(QtWidgets.QLabel)))
            self.assertEqual(cover.geometry(), fields.geometry())
            self.assertLess(panel.grab().toImage().pixelColor(sample).value(), original.value())

            dialog.resize(dialog.width() + size.width() // 2, dialog.height())
            QtWidgets.QApplication.processEvents()
            self.assertGreater(fields.width(), size.width())
            self.assertEqual(cover.geometry(), fields.geometry())
            buttons["custom"].click()
            self.assertFalse(caption.isVisibleTo(dialog))
            self.assertTrue(dialog.folder_edit.isEnabled())
        finally:
            dispose(dialog)

    def test_partial_install_locks_settings_until_deactivation(self):
        mod = replace(self.mods[1], partially_installed=True)
        dialog = ModSettingsDialog(self.window, self.cfg, mod)
        try:
            self.assertFalse(dialog.folder_edit.isEnabled())
            self.assertFalse(dialog.save_button.isEnabled())
            dialog.reject()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)
        finally:
            dispose(dialog)

    def test_installed_custom_mod_allows_editing_only_the_display_name(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = ModInstallSettings("custom", str(Path(folder.name).resolve()), "copy", "Existing name")
        mod = replace(self.mods[1], installed=True, custom_settings=settings)
        dialog = ModSettingsDialog(self.window, self.cfg, mod)
        try:
            self.assertFalse(dialog.mode_control.isEnabled())
            self.assertFalse(dialog.folder_edit.isEnabled())
            self.assertFalse(dialog.install_mode.isEnabled())
            self.assertTrue(dialog.display_name_edit.isEnabled())
            dialog.display_name_edit.setText("New name")
            dialog.save_button.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            self.assertEqual(dialog.settings, replace(settings, display_name="New name"))
        finally:
            dispose(dialog)

    def test_toolbar_requires_one_mod_and_cancel_does_not_save(self):
        button = self.window.mods_actions.button("mod_settings")
        self.select_mod_rows(0, 1)
        self.assertFalse(button.isEnabled())
        self.select_mod_rows(1)
        self.assertTrue(button.isEnabled())
        with (patch("mod_manager.ui.dialogs.prompts.choose_mod_settings", return_value=None) as choose,
              patch("mod_manager.ui.controllers.mod_settings_controller.save_mod_settings") as save):
            button.click()
            choose.assert_called_once()
            self.assertEqual(choose.call_args.args[-1].name, "ui.pak")
            save.assert_not_called()

    def test_settings_toolbar_targets_the_selected_source_with_duplicate_names(self):
        first = self.mods[0]
        sibling = first.src.parent / "other" / first.name
        self.mods[1] = replace(first, src=sibling, installed=False)
        self.window.refresh_mods()
        row = next(index for index, mod in enumerate(self.window.current_mods_shown) if mod.src == sibling)
        self.select_mod_rows(row)
        with patch("mod_manager.ui.dialogs.prompts.choose_mod_settings", return_value=None) as choose:
            self.window.mods_actions.button("mod_settings").click()
        choose.assert_called_once()
        self.assertEqual(choose.call_args.args[-1].src, sibling)

    def test_saved_custom_destination_and_mode_appear_in_normal_details(self):
        custom = self.mods[1].dest.parent / "alternate"
        settings = ModInstallSettings("custom", str(custom), "copy", "Custom library name")
        self.mods[1] = replace(
            self.mods[1], dest=custom / "ui.pak", custom_settings=settings, copy_install=True,
            custom_mod_mode="standard",
        )
        self.window.refresh_mods()
        self.select_mod_rows(1)
        labels = [label.text() for label in self.window.detail_frame.findChildren(QtWidgets.QLabel)]
        self.assertIn("Custom library name", labels)
        model = self.window.mods_table.model()
        self.assertEqual(model.index(1, 1).data(QtCore.Qt.ItemDataRole.DisplayRole), "Custom library name")
        self.assertEqual(self.window.current_mods_shown[1].name, "ui.pak")
        self.assertIn(t("mod_settings_custom"), labels)
        self.assertIn(t("mod_mode_standard"), labels)
        destination, = [
            button for button in self.window.detail_frame.findChildren(PathButton)
            if button.toolTip() == str(self.mods[1].dest)
        ]
        with patch("mod_manager.ui.app.select_in_explorer") as select:
            destination.click()
        select.assert_called_once_with(self.mods[1].dest)
