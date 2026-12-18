from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.qt_support import qt_available
from tests.window_fixture import WindowTestCase

from mod_manager.models import ModFile, ModItem, OperationItem, OperationResult


@unittest.skipUnless(qt_available(), "PySide6 is not installed")
class GroupedModDetailTest(WindowTestCase):
    """A grouped mod must show the files it actually manages, not just its primary member."""

    def _grouped_mod(self) -> ModItem:
        root = Path(tempfile.gettempdir()) / "mm_group"
        members = tuple(
            ModFile(src=root / f"Weapon{suffix}", dest=root / "game" / f"Weapon{suffix}", is_dir=False)
            for suffix in (".pak", ".utoc", ".ucas")
        )
        return ModItem(
            name="Weapon.pak",
            src=members[0].src,
            dest=members[0].dest,
            is_dir=False,
            installed=False,
            files=members,
        )

    def _detail_texts(self) -> list[str]:
        from PySide6 import QtWidgets

        return [label.text() for label in self.window.detail_frame.findChildren(QtWidgets.QLabel)]

    def test_a_grouped_mod_lists_its_members(self):
        self.window._refresh_mod_detail(self._grouped_mod())

        texts = self._detail_texts()
        self.assertIn("Grouped files", texts)
        self.assertIn("Weapon.pak, Weapon.utoc, Weapon.ucas", texts)

    def test_a_plain_mod_has_no_grouped_files_row(self):
        self.window._refresh_mod_detail(self.mods[0])

        self.assertNotIn("Grouped files", self._detail_texts())


@unittest.skipUnless(qt_available(), "PySide6 is not installed")
class OverwritePromptTest(WindowTestCase):
    """A copy install must confirm before it replaces files already in the game folder."""

    config_overrides = {"install_mode": "copy"}

    def setUp(self) -> None:
        super().setUp()
        self.use_inline_runner()
        self.tmp = tempfile.TemporaryDirectory()
        self.game_dir = Path(self.tmp.name)
        (self.game_dir / "source").mkdir()
        self.taken = self.game_dir / "weapon.pak"
        self.taken.write_text("old", encoding="utf-8")
        self.window.current_mods_shown = [self._mod("weapon.pak", copy_install=True)]

    def tearDown(self) -> None:
        self.tmp.cleanup()
        super().tearDown()

    def _mod(self, name: str, copy_install: bool = False) -> ModItem:
        source = self.game_dir / "source" / name
        source.write_text("new payload", encoding="utf-8")
        return ModItem(
            name=name,
            src=source,
            dest=self.game_dir / name,
            is_dir=False,
            installed=False,
            copy_install=copy_install,
        )

    def test_installing_the_page_asks_before_replacing_existing_files(self):
        with patch("mod_manager.ui.dialogs.prompts.choose_install_conflict", return_value="replace") as question, patch(
            "mod_manager.ui.app.change_mods_page", return_value=(1, OperationResult())
        ) as apply_mods, patch.object(self.window, "refresh_mods"), patch.object(self.window, "refresh_presets"):
            self.window._install_page()

        question.assert_called_once()
        conflict = question.call_args.args[1]
        self.assertEqual(conflict.destination, self.taken)
        self.assertEqual((conflict.destination_size, conflict.source_size), (3, 11))
        self.assertIsNotNone(conflict.destination_mtime_ns)
        self.assertIsNotNone(conflict.source_mtime_ns)
        self.assertEqual(apply_mods.call_args.kwargs["decisions"], {conflict: "replace"})

    def test_declining_the_prompt_installs_nothing(self):
        other = self._mod("other.pak", copy_install=True)
        other.dest.write_text("another external file", encoding="utf-8")
        self.window.current_mods_shown.append(other)
        with patch("mod_manager.ui.dialogs.prompts.choose_install_conflict", return_value="cancel") as question, patch(
            "mod_manager.ui.app.change_mods_page"
        ) as apply_mods:
            question.side_effect = ["replace", "cancel"]
            self.window._install_page()

        self.assertEqual([call.args[1].destination for call in question.call_args_list], [self.taken, other.dest])
        apply_mods.assert_not_called()
        self.assertEqual(self.taken.read_text(encoding="utf-8"), "old")
        self.assertEqual(other.dest.read_text(encoding="utf-8"), "another external file")

    def test_skipped_member_is_not_counted_as_installed_and_details_can_retry(self):
        mod = self.window.current_mods_shown[0]
        partial = OperationResult((OperationItem(mod.name, "partial", True, "Partial"),))
        with patch("mod_manager.ui.dialogs.prompts.choose_install_conflict", return_value="skip") as question, patch(
            "mod_manager.ui.app.change_mods_page", return_value=(1, partial),
        ) as apply_mods:
            self.window._install_page()

        self.assertEqual(apply_mods.call_args.kwargs["decisions"], {question.call_args.args[1]: "skip"})
        self.assertIn("Installed 0/1", self.window.context.status_text)
        self.assertIn("Partially installed 1/1", self.window.context.status_text)

        mod.partially_installed = True
        self.window.current_mods_shown = [mod]
        with patch("mod_manager.ui.dialogs.prompts.choose_install_conflict", return_value="replace") as question, patch(
            "mod_manager.ui.app.change_mods", return_value=OperationResult(),
        ) as retry:
            self.window._detail_state_button(mod).click()
        self.assertEqual(retry.call_args.kwargs, {"action": "install", "decisions": {question.call_args.args[1]: "replace"}})

    def test_toggling_selected_mods_asks_before_replacing_existing_files(self):
        with patch("mod_manager.ui.dialogs.prompts.choose_install_conflict", return_value="cancel") as question, patch(
            "mod_manager.ui.app.change_mods"
        ) as toggle:
            self.window._detail_state_button(self.window.current_mods_shown[0]).click()

        question.assert_called_once()
        toggle.assert_not_called()

    def test_a_free_destination_installs_without_a_prompt(self):
        self.window.current_mods_shown = [self._mod("free.pak", copy_install=True)]

        with patch("mod_manager.ui.app.change_mods_page", return_value=(1, OperationResult())) as apply_mods, patch.object(
            self.window, "refresh_mods"
        ), patch.object(self.window, "refresh_presets"):
            self.window._install_page()

        apply_mods.assert_called_once()

    def test_a_preset_toggle_asks_for_the_mods_it_would_install(self):
        from PySide6 import QtCore

        pending = [self._mod("weapon.pak", copy_install=True)]

        selection = self.window.presets_table.selectionModel()
        selection.select(self.window.presets_model.index(1, 0),
                         QtCore.QItemSelectionModel.ClearAndSelect | QtCore.QItemSelectionModel.Rows)
        self.assertEqual(self.window.presets_model.keys, ["core", "ui"])
        self.assertEqual(self.window.presets_model.rowCount(), 2)
        self.assertEqual(self.window.cfg["page_size"], 10)
        self.assertEqual(self.window._selected_preset_names(), ["ui"])
        self.assertFalse(self.window.operation_blocked)
        with patch("mod_manager.preset_plan.load_presets", return_value={"ui": [pending[0].name]}), patch("mod_manager.preset_plan.discover_mods", return_value=pending), patch(
            "mod_manager.ui.dialogs.prompts.choose_install_conflict", return_value="cancel"
        ) as question, patch("mod_manager.ui.app.execute_preset_plan") as toggle:
            self.window._toggle_selected_presets()

        question.assert_called_once()
        toggle.assert_not_called()


    def test_prompt_omits_replace_when_destination_type_differs(self):
        from PySide6 import QtWidgets

        from mod_manager.install_conflicts import plan_install_conflicts
        from mod_manager.ui.dialogs.install_conflict import InstallConflictDialog
        from tests.qt_support import dispose

        self.taken.unlink()
        self.taken.mkdir()
        conflict, = plan_install_conflicts(self.window.current_mods_shown)
        dialog = InstallConflictDialog(self.window, conflict)
        try:
            buttons = {button.text(): button for button in dialog.findChildren(QtWidgets.QPushButton)}
            self.assertEqual(set(buttons), {"Skip", "Cancel"})
            self.assertTrue(buttons["Cancel"].isDefault())
            fields = dialog.findChildren(QtWidgets.QFormLayout)
            for form, path, kind in zip(fields, (conflict.source, self.taken), ("File", "Folder"), strict=True):
                values = {
                    form.itemAt(row, QtWidgets.QFormLayout.LabelRole).widget().text():
                    form.itemAt(row, QtWidgets.QFormLayout.FieldRole).widget().text()
                    for row in range(form.rowCount())
                }
                self.assertIn(str(path), values.values())
                self.assertEqual(values["Type"], kind)
            buttons["Skip"].click()
            self.assertEqual(dialog.choice, "skip")
        finally:
            dispose(dialog)


if __name__ == "__main__":
    unittest.main()
