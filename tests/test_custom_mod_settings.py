from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest

from mod_manager import storage
from mod_manager.collection_utils import filter_items_by_query
from mod_manager.custom_mod_settings import ModInstallSettings, save_mod_settings
from mod_manager.install_conflicts import plan_install_conflicts
from mod_manager.links import unlink_broken_link
from mod_manager.mods import change_mods, deactivate_mod, discover_mods, existing_targets, list_broken_links
from mod_manager.preset_plan import execute_preset_plan, plan_presets
from mod_manager.renames import rename_mod
from mod_manager.storage_policy import storage_policy
from mod_manager.trash import list_entries, restore_entry, trash_mod
from tests.cli_support import CliEnvironment


class CustomModSettingsTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()
        self.custom = (self.root / "custom").resolve()
        self.custom.mkdir()

    def mod(self, name="sample.pak", cfg=None):
        return next(mod for mod in discover_mods(self.cfg if cfg is None else cfg) if mod.name == name)

    def customize(self, name="sample.pak", method="copy", folder=None):
        settings = ModInstallSettings("custom", str(self.custom if folder is None else folder), method)
        save_mod_settings(self.cfg, self.mod(name), settings)
        return settings

    def change(self, action, *names, overwrite=False, decisions=None):
        mods = [self.mod(name) for name in names] if names else [self.mod()]
        with storage_policy(config=self.cfg):
            return change_mods(mods, action, overwrite=overwrite, decisions=decisions)

    def test_automatic_mode_follows_profile_and_retains_individual_values(self):
        self.add_mods("sample.pak")
        self.assertEqual(self.mod().dest, self.game / "sample.pak")
        custom = self.customize()
        self.assertEqual(self.mod().dest, self.custom / "sample.pak")
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings())
        storage.update_game_profile(self.cfg, "test-game", {"install_mode": "link"})
        automatic = self.mod()
        self.assertEqual(automatic.dest, self.game / "sample.pak")
        self.assertFalse(automatic.copy_install)
        self.assertEqual(automatic.custom_settings.mode, "automatic")
        self.assertEqual(Path(automatic.custom_settings.folder), self.custom)
        self.assertEqual(automatic.custom_settings.install_mode, custom.install_mode)

    def test_folder_layout_is_saved_and_legacy_settings_default_to_folder(self):
        (self.source / "Folder").mkdir()
        original = self.mod("Folder")
        self.assertEqual(original.custom_settings.layout, "folder")
        settings = ModInstallSettings("custom", str(self.custom), "copy", layout="contents")
        save_mod_settings(self.cfg, original, settings)
        self.assertEqual(self.mod("Folder").custom_settings.layout, "contents")

    def test_contents_layout_is_rejected_for_file_mods(self):
        self.add_mods("sample.pak")
        with self.assertRaises(ValueError):
            save_mod_settings(
                self.cfg, self.mod(), ModInstallSettings("custom", str(self.custom), "copy", layout="contents"),
            )

    def test_custom_display_name_changes_only_presentation_and_keeps_installed_copy_owned(self):
        self.add_mods("sample.pak")
        settings = self.customize()
        self.assertEqual(self.change("install").errors, 0)
        before = self.mod()
        self.assertTrue(before.installed)
        save_mod_settings(self.cfg, before, replace(settings, display_name="  Display name  "))
        named = self.mod()
        self.assertEqual(named.display_name, "Display name")
        self.assertEqual(filter_items_by_query([named], "display name"), [named])
        self.assertEqual(filter_items_by_query([named], "sample.pak"), [named])
        self.assertEqual((named.name, named.src, named.dest), (before.name, before.src, before.dest))
        self.assertEqual(named.custom_copies, before.custom_copies)
        self.assertTrue(named.installed)
        self.assertEqual(self.change("uninstall").errors, 0)
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings())
        automatic = self.mod()
        self.assertEqual(automatic.display_name, "sample.pak")
        self.assertEqual(filter_items_by_query([automatic], "display name"), [])
        self.assertEqual(automatic.custom_settings.display_name, "Display name")
        save_mod_settings(self.cfg, automatic, replace(automatic.custom_settings, mode="custom"))
        named = self.mod()
        self.assertEqual(named.display_name, "Display name")
        save_mod_settings(self.cfg, named, replace(named.custom_settings, display_name=""))
        self.assertEqual(self.mod().display_name, "sample.pak")

    def test_settings_are_scoped_by_profile_and_survive_label_edits(self):
        self.add_mods("sample.pak")
        self.customize()
        second_cfg = deepcopy(self.cfg)
        second = storage.create_game_profile("Second", {
            "mods_source_dir": str(self.source), "game_mods_dir": str(self.game), "install_mode": "copy",
        }, second_cfg)
        storage.set_active_game_profile(second_cfg, second["id"])
        self.assertEqual(self.mod(cfg=second_cfg).dest, self.game / "sample.pak")
        with storage_policy(config=self.cfg):
            storage.save_labels({"sample.pak": "Manual"})
            self.assertEqual(storage.load_labels(), {"sample.pak": "Manual"})
            storage.save_labels({})
            self.assertEqual(storage.load_labels(), {})
        self.assertEqual(self.mod().dest, self.custom / "sample.pak")

    def test_same_named_files_in_different_source_folders_keep_separate_settings(self):
        storage.update_game_profile(self.cfg, "test-game", {
            "mod_extensions": ".pak", "mod_recursive_scan": True,
        })
        for subfolder in ("one", "two"):
            (self.source / subfolder).mkdir()
            (self.source / subfolder / "sample.pak").write_text(subfolder, encoding="utf-8")
        selected = next(mod for mod in discover_mods(self.cfg) if mod.src.parent.name == "two")
        save_mod_settings(self.cfg, selected, ModInstallSettings("custom", str(self.custom), "copy"))
        destinations = {mod.src.parent.name: mod.dest for mod in discover_mods(self.cfg)}
        self.assertEqual(destinations, {"one": self.game / "sample.pak", "two": self.custom / "sample.pak"})

    def test_group_uses_custom_copy_method_even_when_profile_uses_links(self):
        storage.update_game_profile(self.cfg, "test-game", {
            "mod_group_extensions": ".pak,.utoc", "install_mode": "link",
        })
        self.add_mods("sample.pak", "sample.utoc")
        self.customize()
        self.assertEqual(self.change("install").errors, 0)
        installed = self.mod()
        self.assertTrue(installed.installed)
        for name in ("sample.pak", "sample.utoc"):
            self.assertEqual((self.custom / name).read_text(encoding="utf-8"), name)
            self.assertFalse((self.game / name).exists())
        with self.assertRaises(ValueError):
            save_mod_settings(self.cfg, installed, ModInstallSettings())
        self.assertEqual(self.change("uninstall").errors, 0)
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings())
        self.assertEqual(list(self.custom.iterdir()), [])
        self.assertEqual({path.name for path in self.source.iterdir()}, {"sample.pak", "sample.utoc"})

    def test_partial_group_retains_owned_members_and_leaves_conflicts_untouched(self):
        storage.update_game_profile(self.cfg, "test-game", {"mod_group_extensions": ".pak,.utoc"})
        self.add_mods("sample.pak", "sample.utoc")
        self.customize()
        other = self.custom / "sample.utoc"
        other.write_text("unrelated", encoding="utf-8")
        self.assertEqual([Path(path) for path in existing_targets([self.mod()])], [other])
        self.assertEqual(self.change("install").errors, 1)
        record = storage.load_mod_records()["sample.pak"]
        self.assertFalse(record.get("custom_install", {}).get(self.mod().custom_install_key, {}).get("deployment"))
        conflict, = plan_install_conflicts([self.mod()])
        self.assertEqual(self.change("install", decisions={conflict: "skip"}).errors, 0)
        partial = self.mod()
        self.assertFalse(partial.installed)
        self.assertTrue(partial.partially_installed)
        self.assertTrue((self.custom / "sample.pak").is_file())
        self.assertEqual(len(partial.deployment_receipt["files"]), 1)
        with self.assertRaises(ValueError):
            save_mod_settings(self.cfg, partial, ModInstallSettings())
        self.assertEqual(self.change("uninstall").errors, 0)
        self.assertFalse((self.custom / "sample.pak").exists())
        self.assertEqual(other.read_text(encoding="utf-8"), "unrelated")

    def test_replacing_a_deployed_copy_does_not_transfer_ownership(self):
        self.add_mods("sample.pak")
        self.customize()
        self.assertEqual(self.change("install").errors, 0)
        deployed = self.mod()
        deployed.dest.rename(self.custom / "previous-copy.pak")
        deployed.dest.write_text("unrelated", encoding="utf-8")
        self.assertFalse(self.mod().installed)
        with storage_policy(config=self.cfg):
            self.assertFalse(deactivate_mod(deployed)[0])
        self.assertEqual(deployed.dest.read_text(encoding="utf-8"), "unrelated")

    def test_invalid_or_missing_custom_folder_does_not_fall_back(self):
        self.add_mods("sample.pak")
        with self.assertRaises(ValueError):
            self.customize(folder=self.source)
        self.assertEqual(self.mod().dest, self.game / "sample.pak")
        self.customize()
        self.custom.rmdir()
        self.assertEqual(self.change("install").errors, 1)
        self.assertFalse(self.custom.exists())
        self.assertEqual(list(self.game.iterdir()), [])
        save_mod_settings(self.cfg, self.mod(), ModInstallSettings())
        self.assertEqual(self.mod().dest, self.game / "sample.pak")

    def test_cli_preset_uses_both_folders_and_rejects_stale_review(self):
        self.add_mods("sample.pak", "regular.pak")
        self.customize()
        with storage_policy(config=self.cfg):
            storage.save_presets({"Mixed": ["sample.pak", "regular.pak"]})
            stale = plan_presets(self.cfg, ["Mixed"])
            moved = self.root / "different"
            moved.mkdir()
            self.customize(folder=moved)
            with self.assertRaises(ValueError):
                execute_preset_plan(stale)
            self.assertEqual(list(self.game.iterdir()), [])
            self.assertEqual(list(self.custom.iterdir()), [])
            self.customize()
        code, _output, error = self.request(["presets", "toggle", "1"])
        self.assertEqual((code, error), (0, ""))
        self.assertEqual({path.name for path in self.game.iterdir()}, {"regular.pak"})
        self.assertEqual({path.name for path in self.custom.iterdir()}, {"sample.pak"})
        self.assertEqual(self.request(["presets", "toggle", "1"])[0], 0)
        self.assertEqual(list(self.game.iterdir()), [])
        self.assertEqual(list(self.custom.iterdir()), [])

    def test_rename_and_trash_restore_keep_individual_settings(self):
        self.add_mods("sample.pak")
        self.customize()
        self.assertEqual(self.change("install").errors, 0)
        rename_mod(self.cfg, self.mod(), "renamed.pak")
        renamed = self.mod("renamed.pak")
        self.assertTrue(renamed.installed)
        self.assertEqual(renamed.dest, self.custom / "renamed.pak")
        self.assertFalse((self.custom / "sample.pak").exists())
        trash_mod(self.cfg, renamed)
        self.assertFalse(renamed.dest.exists())
        entry, = list_entries(self.cfg)
        restore_entry(self.cfg, entry, "restored.pak")
        restored = self.mod("restored.pak")
        self.assertEqual(restored.dest, self.custom / "restored.pak")
        self.assertFalse(restored.installed)
        self.assertEqual(restored.src.read_text(encoding="utf-8"), "sample.pak")

    def test_cleanup_finds_broken_custom_links(self):
        source = self.source / "Folder"
        source.mkdir()
        self.customize("Folder", "link")
        self.assertEqual(self.change("install", "Folder").errors, 0)
        destination = self.mod("Folder").dest
        source.rename(self.source / "Moved")
        broken, = list_broken_links(self.cfg)
        self.assertEqual(broken.dest, destination)
        self.assertTrue(unlink_broken_link(broken.dest)[0])
        self.assertTrue((self.source / "Moved").is_dir())
