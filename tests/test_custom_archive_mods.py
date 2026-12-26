from __future__ import annotations

import unittest
from dataclasses import replace

from mod_manager import storage
from mod_manager.custom_mod_settings import custom_import_targets, register_custom_import, save_mod_settings
from mod_manager.mods import change_mods, discover_mods, list_broken_links
from mod_manager.preset_plan import execute_preset_plan, plan_presets
from mod_manager.renames import rename_mod
from mod_manager.storage_policy import storage_policy
from mod_manager.trash import list_entries, restore_entry, trash_mod
from tests.cli_support import CliEnvironment


class CustomArchiveModsTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()
        storage.update_game_profile(self.cfg, "test-game", {
            "mod_mode": "directories", "mod_extensions": ".pak",
        })

    def register_group(self):
        self.add_mods("sample.odd", "sample.extra")
        register_custom_import(self.cfg, "sample.odd", ("sample.odd", "sample.extra"), "standard")

    def mod(self, name):
        return next(mod for mod in discover_mods(self.cfg) if mod.name == name)

    def change(self, mod, action):
        with storage_policy(config=self.cfg):
            self.assertEqual(change_mods([mod], action).errors, 0)

    def test_standard_group_remains_manageable_in_directory_profile(self):
        self.register_group()
        self.add_mods("unrelated.odd")
        folder = self.source / "Folder"
        folder.mkdir()
        (folder / "assets").write_text("payload", encoding="utf-8")
        register_custom_import(self.cfg, "Folder", ("Folder",), "directories")
        self.assertEqual({mod.name for mod in discover_mods(self.cfg)}, {"sample.odd", "Folder"})
        loose = self.mod("sample.odd")
        self.assertEqual(loose.custom_mod_mode, "standard")
        self.assertEqual(loose.custom_settings.mode, "custom")
        self.assertEqual(tuple(member.src.name for member in loose.install_files), ("sample.odd", "sample.extra"))
        self.change(loose, "install")
        self.change(self.mod("Folder"), "install")
        self.assertEqual((self.game / "sample.extra").read_text(encoding="utf-8"), "sample.extra")
        self.assertEqual((self.game / "Folder" / "assets").read_text(encoding="utf-8"), "payload")
        self.change(self.mod("sample.odd"), "uninstall")
        save_mod_settings(self.cfg, self.mod("sample.odd"), replace(loose.custom_settings, mode="automatic"))
        self.assertEqual(self.mod("sample.odd").custom_settings.mode, "automatic")
        self.assertEqual(self.mod("sample.odd").custom_mod_mode, "standard")
        self.assertEqual(set(custom_import_targets(self.cfg)), {("Folder",), ("sample.odd", "sample.extra")})

    def test_configured_source_switch_keeps_registrations_separate(self):
        self.register_group()
        alternate = self.root / "alternate"
        alternate.mkdir()
        (alternate / "sample.odd").write_text("alternate", encoding="utf-8")
        storage.update_game_profile(self.cfg, "test-game", {"mods_source_dir": str(alternate)})
        self.assertEqual(discover_mods(self.cfg), [])
        register_custom_import(self.cfg, "sample.odd", ("sample.odd",), "standard")
        self.assertEqual(custom_import_targets(self.cfg), (("sample.odd",),))
        storage.update_game_profile(self.cfg, "test-game", {"mods_source_dir": str(self.source)})
        self.assertEqual(custom_import_targets(self.cfg), (("sample.odd", "sample.extra"),))

    def test_preset_applies_and_removes_custom_group_at_its_configured_destination(self):
        self.register_group()
        (self.source / "OrdinaryFolder").mkdir()
        alternate = self.root.resolve() / "alternate"
        alternate.mkdir()
        group = self.mod("sample.odd")
        save_mod_settings(self.cfg, group, replace(group.custom_settings, folder=str(alternate)))
        with storage_policy(config=self.cfg):
            storage.save_presets({"Mixed": ["sample.odd", "OrdinaryFolder"]})
            self.assertEqual(execute_preset_plan(plan_presets(self.cfg, ["Mixed"])).errors, 0)
            self.assertEqual({path.name for path in alternate.iterdir()}, {"sample.odd", "sample.extra"})
            self.assertTrue((self.game / "OrdinaryFolder").is_dir())
            self.assertEqual(execute_preset_plan(plan_presets(self.cfg, ["Mixed"])).errors, 0)
            self.assertEqual(list(alternate.iterdir()), [])
            self.assertEqual(list(self.game.iterdir()), [])

    def test_rename_and_trash_restore_keep_registered_members(self):
        self.register_group()
        self.change(self.mod("sample.odd"), "install")
        with storage_policy(config=self.cfg):
            rename_mod(self.cfg, self.mod("sample.odd"), "renamed.odd")
            renamed = self.mod("renamed.odd")
            self.assertTrue(renamed.installed)
            self.assertEqual(custom_import_targets(self.cfg), (("renamed.odd", "renamed.extra"),))
            trash_mod(self.cfg, renamed)
            self.assertFalse(custom_import_targets(self.cfg))
            entry, = list_entries(self.cfg)
            restore_entry(self.cfg, entry, "restored.odd")
        restored = self.mod("restored.odd")
        self.assertEqual(restored.custom_mod_mode, "standard")
        self.assertEqual(custom_import_targets(self.cfg), (("restored.odd", "restored.extra"),))
        self.assertEqual(restored.install_files[1].src.read_text(encoding="utf-8"), "sample.extra")
        self.assertEqual(list(self.game.iterdir()), [])

    def test_replacing_registered_group_preserves_existing_mode_name_and_copies(self):
        self.register_group()
        previous = self.mod("sample.odd")
        save_mod_settings(self.cfg, previous, replace(previous.custom_settings, display_name="Personal name"))
        self.change(self.mod("sample.odd"), "install")
        deployed = self.mod("sample.odd")
        register_custom_import(self.cfg, deployed.name, ("sample.odd", "sample.extra"),
                               "standard", replace_existing=True)
        self.assertEqual(self.mod(deployed.name).display_name, "Personal name")
        self.assertEqual(self.mod(deployed.name).custom_copies, deployed.custom_copies)
        self.assertTrue(self.mod(deployed.name).installed)
        with self.assertRaises(ValueError):
            register_custom_import(self.cfg, deployed.name, ("sample.odd",), "standard", replace_existing=True)
        self.assertEqual(custom_import_targets(self.cfg), (("sample.odd", "sample.extra"),))

    def test_replacing_an_ordinary_installed_file_preserves_automatic_settings(self):
        storage.update_game_profile(self.cfg, "test-game", {"mod_mode": "standard", "mod_extensions": ".odd"})
        self.add_mods("sample.odd")
        self.change(self.mod("sample.odd"), "install")
        register_custom_import(self.cfg, "sample.odd", ("sample.odd",), "standard", replace_existing=True)
        mod = self.mod("sample.odd")
        self.assertEqual(mod.custom_mod_mode, "standard")
        self.assertEqual(mod.custom_settings.mode, "automatic")
        self.assertTrue(mod.installed)
        self.change(mod, "uninstall")
        self.assertFalse((self.game / "sample.odd").exists())
        self.assertTrue((self.source / "sample.odd").exists())

    def test_cleanup_finds_missing_member_after_profile_group_extensions_change(self):
        storage.update_game_profile(self.cfg, "test-game", {"install_mode": "link", "link_prefix": "_mod"})
        custom = self.root.resolve() / "custom"
        custom.mkdir()
        self.register_group()
        mod = self.mod("sample.odd")
        save_mod_settings(self.cfg, mod, replace(mod.custom_settings, folder=str(custom)))
        secondary = custom / "sample_mod.extra"
        secondary.symlink_to(self.source / "sample.extra")
        (self.source / "sample.extra").unlink()
        self.assertEqual([mod.dest for mod in list_broken_links(self.cfg)], [secondary])
