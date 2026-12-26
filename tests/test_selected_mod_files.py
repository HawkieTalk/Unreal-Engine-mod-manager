from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mod_manager import storage
from mod_manager.custom_mod_settings import ModInstallSettings, save_mod_settings
from mod_manager.install_conflicts import plan_install_conflicts
from mod_manager import install_transaction
from mod_manager.mod_file_selection import selectable_mod_files, validate_selected_files
from mod_manager.mods import apply_mods_batch_result, change_mods, deactivate_mod_result, discover_mods, list_broken_links
from mod_manager.renames import rename_mod
from mod_manager.storage_policy import storage_policy
from mod_manager.trash import list_entries, restore_entry, trash_mod
from tests.cli_support import CliEnvironment


class SelectedModFilesTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()

    def add_folder_mod(self):
        source = self.source / "Bundle"
        (source / "nested").mkdir(parents=True)
        (source / "keep.txt").write_text("keep", encoding="utf-8")
        (source / "nested" / "keep.cfg").write_text("nested", encoding="utf-8")
        (source / "skip.txt").write_text("skip", encoding="utf-8")
        return source

    def mod(self, cfg=None):
        return next(item for item in discover_mods(self.cfg if cfg is None else cfg) if item.name == "Bundle")

    def install(self, mod):
        return apply_mods_batch_result([mod])

    def test_scan_lists_regular_files_with_stable_relative_paths(self):
        source = self.add_folder_mod()

        self.assertEqual(selectable_mod_files(source), ("keep.txt", "nested/keep.cfg", "skip.txt"))

    def test_selection_validation_rejects_empty_invalid_missing_and_unsafe_paths(self):
        source = self.add_folder_mod()

        with self.assertRaises(ValueError):
            validate_selected_files(source, ())
        with self.assertRaises(ValueError):
            validate_selected_files(source, ("../outside.txt",))
        with self.assertRaises(ValueError):
            validate_selected_files(source, ("missing.txt",))
        with self.assertRaises(ValueError):
            validate_selected_files(source, ("keep.txt", "keep.txt"))

    def test_automatic_folder_layout_installs_only_selected_files_and_uninstalls_them(self):
        source = self.add_folder_mod()
        settings = ModInstallSettings(selected_files=("keep.txt", "nested/keep.cfg",))
        save_mod_settings(self.cfg, self.mod(), settings)
        mod = self.mod()

        self.assertTrue(self.install(mod).items[0].success)
        self.assertEqual((self.game / "Bundle" / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual((self.game / "Bundle" / "nested" / "keep.cfg").read_text(encoding="utf-8"), "nested")
        self.assertFalse((self.game / "Bundle" / "skip.txt").exists())
        self.assertTrue((source / "skip.txt").is_file())
        self.assertTrue(deactivate_mod_result(self.mod()).success)
        self.assertFalse((self.game / "Bundle").exists())
        self.assertTrue((source / "keep.txt").is_file())

    def test_custom_contents_selection_preserves_relative_paths_and_unmanaged_files(self):
        source = self.add_folder_mod()
        destination = self.root / "custom"
        destination.mkdir()
        (destination / "unmanaged.txt").write_text("leave", encoding="utf-8")
        settings = ModInstallSettings(
            "custom", str(destination), "copy", layout="contents", selected_files=("nested/keep.cfg",),
        )
        save_mod_settings(self.cfg, self.mod(), settings)

        self.assertTrue(self.install(self.mod()).items[0].success)
        self.assertEqual((destination / "nested" / "keep.cfg").read_text(encoding="utf-8"), "nested")
        self.assertFalse((destination / "keep.txt").exists())
        self.assertFalse((destination / "skip.txt").exists())
        self.assertTrue(deactivate_mod_result(self.mod()).success)
        self.assertEqual({path.name for path in destination.iterdir()}, {"unmanaged.txt"})

    def test_added_files_are_not_implicitly_selected_and_missing_selection_blocks_install(self):
        source = self.add_folder_mod()
        destination = self.root / "custom"
        destination.mkdir()
        settings = ModInstallSettings(
            "custom", str(destination), "copy", layout="contents", selected_files=("keep.txt",),
        )
        save_mod_settings(self.cfg, self.mod(), settings)
        (source / "later.txt").write_text("later", encoding="utf-8")
        (source / "keep.txt").unlink()

        result = self.install(self.mod())

        self.assertFalse(result.items[0].success)
        self.assertFalse((destination / "later.txt").exists())
        self.assertFalse((destination / "keep.txt").exists())
        self.assertTrue((source / "later.txt").is_file())

    def test_contents_layout_installs_only_selected_files(self):
        self.add_folder_mod()
        destination = self.root / "custom"
        destination.mkdir()
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(
            "custom", str(destination), "copy", layout="contents", selected_files=("keep.txt",),
        ))

        self.assertTrue(self.install(self.mod()).items[0].success)
        self.assertEqual((destination / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertFalse((destination / "nested").exists())
        self.assertFalse((destination / "skip.txt").exists())

    def test_link_selection_uses_individual_file_links(self):
        source = self.add_folder_mod()
        settings = ModInstallSettings(
            "custom", str(self.game), "link", layout="contents", selected_files=("nested/keep.cfg",),
        )
        save_mod_settings(self.cfg, self.mod(), settings)

        result = self.install(self.mod())

        self.assertTrue(result.items[0].success)
        target = self.game / "nested" / "keep.cfg"
        self.assertTrue(target.is_symlink() or target.resolve() == (source / "nested" / "keep.cfg").resolve())
        self.assertFalse((self.game / "skip.txt").exists())
        self.assertTrue(deactivate_mod_result(self.mod()).success)
        self.assertFalse(target.exists())
        self.assertTrue((source / "nested" / "keep.cfg").exists())

    def test_selection_is_stored_in_profile_mod_record_and_survives_mode_changes(self):
        self.add_folder_mod()
        selected = ("keep.txt", "nested/keep.cfg")
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(selected_files=selected))

        record = storage.load_mod_records()["Bundle"]["custom_install"]["Bundle"]
        self.assertEqual(record["selected_files"], list(selected))
        self.assertEqual(self.mod().custom_settings.selected_files, selected)

        save_mod_settings(self.cfg, self.mod(), replace(self.mod().custom_settings, mode="custom",
                                                        folder=str(self.game), install_mode="copy"))
        self.assertEqual(self.mod().custom_settings.selected_files, selected)

    def test_selection_is_scoped_to_profile(self):
        self.add_folder_mod()
        selected = ("keep.txt",)
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(selected_files=selected))

        second_cfg = dict(self.cfg)
        second_profile = storage.create_game_profile("Second", {
            "mods_source_dir": str(self.source), "game_mods_dir": str(self.game), "install_mode": "copy",
        }, second_cfg)
        storage.set_active_game_profile(second_cfg, second_profile["id"])

        with storage_policy(config=second_cfg):
            second = next(item for item in discover_mods(second_cfg) if item.name == "Bundle")
        self.assertIsNone(second.custom_settings.selected_files)

    def test_cli_preset_activation_obeys_saved_selection(self):
        self.add_folder_mod()
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(selected_files=("keep.txt",)))
        with storage_policy(config=self.cfg):
            storage.save_presets({"Selected": ["Bundle"]})

        code, _output, error = self.request(["presets", "toggle", "1"])

        self.assertEqual((code, error), (0, ""))
        self.assertEqual((self.game / "Bundle" / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertFalse((self.game / "Bundle" / "skip.txt").exists())
        self.assertEqual(self.request(["presets", "toggle", "1"])[0], 0)
        self.assertFalse((self.game / "Bundle").exists())

    def test_hidden_profile_selected_folder_blocks_rename_and_keeps_selection(self):
        self.add_folder_mod()
        selected = ("keep.txt",)
        second_cfg = dict(self.cfg)
        second_profile = storage.create_game_profile("Selected profile", {
            "mods_source_dir": str(self.source), "game_mods_dir": str(self.root / "second-game"),
            "install_mode": "copy",
        }, second_cfg)
        Path(second_profile["game_mods_dir"]).mkdir()
        storage.set_active_game_profile(second_cfg, second_profile["id"])
        with storage_policy(config=second_cfg):
            save_mod_settings(second_cfg, self.mod(cfg=second_cfg), ModInstallSettings(selected_files=selected))
            self.assertTrue(self.install(self.mod(cfg=second_cfg)).items[0].success)
        storage.update_game_profile(second_cfg, second_profile["id"], {"mod_extensions": ".pak"})

        with self.assertRaises(ValueError):
            rename_mod(self.cfg, self.mod(), "Renamed")
        with storage_policy(config=second_cfg):
            record = storage.load_mod_records()["Bundle"]["custom_install"]["Bundle"]
        self.assertEqual(tuple(record["selected_files"]), selected)

        storage.update_game_profile(second_cfg, second_profile["id"], {"mod_extensions": ""})
        with storage_policy(config=second_cfg):
            self.assertTrue(deactivate_mod_result(self.mod(cfg=second_cfg)).success)
        rename_mod(self.cfg, self.mod(), "Renamed")
        with storage_policy(config=second_cfg):
            renamed = next(item for item in discover_mods(second_cfg) if item.name == "Renamed")
            self.assertEqual(renamed.custom_settings.selected_files, selected)
            trash_mod(second_cfg, renamed)
        entry, = list_entries(self.cfg)
        restore_entry(self.cfg, entry, "Restored")
        with storage_policy(config=second_cfg):
            restored = next(item for item in discover_mods(second_cfg) if item.name == "Restored")
            self.assertEqual(restored.custom_settings.selected_files, selected)

    def test_selected_partial_install_remains_retryable(self):
        source = self.add_folder_mod()
        destination = self.game / "Bundle"
        destination.mkdir()
        (destination / "keep.txt").write_text("existing", encoding="utf-8")
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(selected_files=("keep.txt", "skip.txt")))
        mod = self.mod()
        (conflict,) = plan_install_conflicts([mod])

        first = apply_mods_batch_result([mod], decisions={conflict: "skip"})

        self.assertEqual(first.items[0].action, "partial")
        self.assertTrue(first.items[0].success)
        self.assertEqual((destination / "keep.txt").read_text(encoding="utf-8"), "existing")
        self.assertEqual((destination / "skip.txt").read_text(encoding="utf-8"), "skip")

        (destination / "keep.txt").unlink()
        with storage_policy(config=self.cfg):
            retry = change_mods([self.mod()], "install", overwrite=True)
        self.assertEqual(retry.errors, 0)
        self.assertEqual((destination / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertEqual((destination / "skip.txt").read_text(encoding="utf-8"), "skip")
        self.assertTrue(source.is_dir())

    def test_unselected_broken_link_is_ignored_by_cleanup(self):
        source = self.add_folder_mod()
        settings = ModInstallSettings(
            "custom", str(self.game), "link", layout="contents", selected_files=("keep.txt",),
        )
        save_mod_settings(self.cfg, self.mod(), settings)
        self.assertTrue(self.install(self.mod()).items[0].success)
        (source / "keep.txt").unlink()

        broken = list_broken_links(self.cfg)

        self.assertEqual({item.src.name for item in broken}, {"keep.txt"})

    def test_copy_stops_if_selected_source_parent_is_replaced_during_staging(self):
        source = self.add_folder_mod()
        destination = self.root / "custom"
        destination.mkdir()
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(
            "custom", str(destination), "copy", layout="contents", selected_files=("nested/keep.cfg",),
        ))
        original_copy = install_transaction.copy_path
        replaced = self.root / "replaced-nested"

        def copy_then_replace(src, dest, overwrite=False):
            result = original_copy(src, dest, overwrite)
            if src == source / "nested" / "keep.cfg" and not replaced.exists():
                (source / "nested").rename(replaced)
                (source / "nested").mkdir()
                (source / "nested" / "keep.cfg").write_text("changed", encoding="utf-8")
            return result

        with patch.object(install_transaction, "copy_path", side_effect=copy_then_replace):
            result = self.install(self.mod())

        self.assertFalse(result.items[0].success)
        self.assertFalse((destination / "nested" / "keep.cfg").exists())
        self.assertEqual((replaced / "keep.cfg").read_text(encoding="utf-8"), "nested")

    def test_automatic_selected_folder_broken_link_cleanup_tracks_nested_file(self):
        source = self.add_folder_mod()
        storage.update_game_profile(self.cfg, "test-game", {"install_mode": "link"})
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings(
            selected_files=("nested/keep.cfg",),
        ))
        self.assertTrue(self.install(self.mod()).items[0].success)
        (source / "nested" / "keep.cfg").unlink()
        unrelated = self.game / "unrelated-broken.txt"
        unrelated.symlink_to(self.root / "missing-target.txt")

        broken = list_broken_links(self.cfg)
        selected_link = next(item for item in broken if item.dest == self.game / "Bundle" / "nested" / "keep.cfg")
        unrelated_link = next(item for item in broken if item.dest == unrelated)

        self.assertTrue(deactivate_mod_result(selected_link).success)
        self.assertTrue(unrelated_link.dest.is_symlink())
        self.assertEqual(list_broken_links(self.cfg)[0].dest, unrelated)
