from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from mod_manager import storage, version_switch
from mod_manager.custom_mod_settings import ModInstallSettings, custom_imports, load_install_records, register_custom_import, save_mod_settings
from mod_manager.imports import PlannedMod
from mod_manager.mods import change_mods, discover_mods
from mod_manager.renames import pending_renames, recover_renames, rename_mod
from mod_manager.storage_policy import storage_policy
from mod_manager.versions import (
    activate_version, list_versions, next_version, normalize_version, set_mod_version, set_version_status,
    update_mod_version, version_snapshot,
)
from tests.cli_support import CliEnvironment


class VersionTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()

    def import_plan(self, *names):
        files = []
        for name in names:
            source = self.incoming / name
            source.write_text(f"updated {name}", encoding="utf-8")
            files.append((source, Path(name)))
        return PlannedMod(names[0], tuple(files), False)

    def mod(self, cfg=None):
        mod, = discover_mods(cfg or self.cfg)
        return mod

    def install(self, cfg):
        with storage_policy(config=cfg):
            result = change_mods([self.mod(cfg)], "install")
            self.assertFalse(result.errors, result.items)
        self.assertTrue(self.mod(cfg).installed)

    def second_profile(self, mode):
        original = self.cfg["active_game_profile_id"]
        game = self.root / "second-game"
        game.mkdir()
        profile = storage.create_game_profile("Second", {"mods_source_dir": str(self.source),
                                              "game_mods_dir": str(game), "install_mode": mode}, self.cfg)
        cfg = deepcopy(self.cfg)
        storage.set_active_game_profile(self.cfg, original)
        storage.set_active_game_profile(cfg, profile["id"])
        return cfg, game

    def test_legacy_is_implicit_and_number_status_and_identity_are_independent(self):
        self.add_mods("base.pak")
        mod = self.mod()
        legacy, = list_versions(self.cfg, mod)
        self.assertEqual((legacy.number, legacy.status, legacy.active), ("1.0.0", "", True))
        self.assertEqual(next_version(self.cfg, mod), "1.0.1")
        self.assertFalse((self.source / ".mod-versions").exists())
        self.assertEqual(normalize_version(" v02.1.0 "), "2.1.0")
        with self.assertRaises(ValueError):
            normalize_version("2.1")
        second, _ = self.second_profile("copy")
        set_version_status(self.cfg, mod, legacy.id, "issues")
        materialized, = list_versions(self.cfg, mod)
        set_mod_version(self.cfg, mod, materialized.id, "v2.0.0")
        activated, = list_versions(second, mod)
        self.assertEqual((activated.id, activated.number, activated.status), (materialized.id, "2.0.0", ""))
        self.assertEqual(list_versions(self.cfg, mod)[0].status, "issues")
        self.assertEqual(self.mod().name, "base.pak")

    def test_group_update_and_keep_switch_in_copy_and_link_profiles(self):
        storage.update_game_profile(self.cfg, "test-game", {"mod_group_extensions": ".pak,.utoc,.ucas"})
        second, game2 = self.second_profile("link")
        storage.update_game_profile(second, second["active_game_profile_id"], {"mod_group_extensions": ".pak,.utoc,.ucas"})
        storage.update_game_profile(self.cfg, second["active_game_profile_id"], {"mod_group_extensions": ".pak,.utoc,.ucas"})
        self.add_mods("base.pak", "base.utoc")
        self.install(self.cfg)
        self.install(second)
        update_mod_version(self.cfg, self.mod(), self.import_plan("update.pak", "update.ucas"), "1.1.0", "keep")
        active, previous = list_versions(self.cfg, self.mod())
        self.assertEqual((active.number, active.active, previous.number, previous.active), ("1.1.0", True, "1.0.0", False))
        for folder in (self.source, self.game, game2):
            self.assertEqual((folder / "base.pak").read_text(encoding="utf-8"), "updated update.pak")
            self.assertEqual((folder / "base.ucas").read_text(encoding="utf-8"), "updated update.ucas")
            self.assertFalse((folder / "base.utoc").exists())
        self.assertTrue((game2 / "base.pak").samefile(self.source / "base.pak"))
        activate_version(self.cfg, self.mod(), previous.id)
        for folder in (self.source, self.game, game2):
            self.assertEqual((folder / "base.pak").read_text(encoding="utf-8"), "base.pak")
            self.assertEqual((folder / "base.utoc").read_text(encoding="utf-8"), "base.utoc")
            self.assertFalse((folder / "base.ucas").exists())

    def test_interruption_recovers_both_profiles_and_keeps_original_installation_identity(self):
        second, game2 = self.second_profile("copy")
        self.add_mods("base.pak")
        self.install(self.cfg)
        self.install(second)
        copies = [self.game / "base.pak", game2 / "base.pak"]
        identities = [path.stat().st_ino for path in copies]
        original_install = version_switch._install

        def interrupt(mod, *args):
            if mod.deployment_config["active_game_profile_id"] == second["active_game_profile_id"]:
                raise KeyboardInterrupt
            return original_install(mod, *args)

        with patch.object(version_switch, "_install", interrupt), self.assertRaises(KeyboardInterrupt):
            update_mod_version(self.cfg, self.mod(), self.import_plan("new.pak"), "1.0.1", "keep")
        self.assertTrue(pending_renames(self.cfg))
        with storage_policy(config=self.cfg):
            records = storage.load_mod_records()
            records["base.pak"]["labels"] = ["edited during interruption"]
            storage.save_mod_records(records, sync_legacy=False)
        recover_renames(self.cfg)
        self.assertFalse(pending_renames(self.cfg))
        self.assertEqual((self.source / "base.pak").read_text(encoding="utf-8"), "base.pak")
        self.assertEqual([path.stat().st_ino for path in copies], identities)
        self.assertTrue(self.mod().installed)
        self.assertTrue(self.mod(second).installed)
        self.assertEqual([record.number for record in list_versions(self.cfg, self.mod())], ["1.0.0"])
        with storage_policy(config=self.cfg):
            self.assertEqual(storage.load_mod_records()["base.pak"]["labels"], ["edited during interruption"])

    def test_update_refreshes_installed_sources_filtered_out_of_other_profiles(self):
        second, game = self.second_profile("copy")
        self.add_mods("base.pak")
        self.install(second)
        second_id = second["active_game_profile_id"]
        storage.update_game_profile(self.cfg, second_id, {"mod_extensions": ".txt"})
        storage.update_game_profile(second, second_id, {"mod_extensions": ".txt"})
        self.assertEqual(discover_mods(second), [])
        update_mod_version(self.cfg, self.mod(), self.import_plan("new.pak"), "1.0.1", "keep")
        self.assertEqual((game / "base.pak").read_text(encoding="utf-8"), "updated new.pak")
        self.assertFalse((self.game / "base.pak").exists())

    def test_foreign_destination_for_new_companion_rolls_back_the_whole_update(self):
        storage.update_game_profile(self.cfg, "test-game", {"mod_group_extensions": ".pak,.utoc"})
        self.add_mods("base.pak")
        self.install(self.cfg)
        foreign = self.game / "base.utoc"
        foreign.write_bytes(b"foreign")
        with self.assertRaises((OSError, ValueError)):
            update_mod_version(self.cfg, self.mod(), self.import_plan("new.pak", "new.utoc"), "1.0.1", "keep")
        self.assertEqual(foreign.read_bytes(), b"foreign")
        self.assertFalse((self.source / "base.utoc").exists())
        self.assertEqual((self.game / "base.pak").read_text(encoding="utf-8"), "base.pak")
        self.assertTrue(self.mod().installed)
        self.assertEqual([record.number for record in list_versions(self.cfg, self.mod())], ["1.0.0"])

    def test_custom_archive_groups_replace_members_across_registered_profiles_and_switch_back(self):
        second, game = self.second_profile("copy")
        self.add_mods("base.pak", "unused.utoc")
        for cfg in (self.cfg, second):
            register_custom_import(cfg, "base.pak", ("base.pak", "unused.utoc"), "standard")
        self.install(self.cfg)
        plan = self.import_plan("new.pak", "companion.ucas")

        with patch.object(version_switch, "_install", side_effect=OSError("synthetic install failure")):
            with self.assertRaisesRegex(OSError, "synthetic install failure"):
                update_mod_version(self.cfg, self.mod(), plan, "1.0.1", "keep")
        for cfg in (self.cfg, second):
            imported, = custom_imports(cfg, load_install_records(cfg))
            self.assertEqual(imported.targets, ("base.pak", "unused.utoc"))

        update_mod_version(self.cfg, self.mod(), plan, "1.0.1", "keep")
        self.assertTrue(self.mod().installed)
        self.assertEqual((self.game / "companion.ucas").read_text(encoding="utf-8"), "updated companion.ucas")
        self.assertFalse((self.game / "unused.utoc").exists())
        self.assertEqual(list(game.iterdir()), [])
        for cfg in (self.cfg, second):
            imported, = custom_imports(cfg, load_install_records(cfg))
            self.assertEqual(imported.targets, ("base.pak", "companion.ucas"))
            self.assertEqual([member.src.name for member in self.mod(cfg).install_files], list(imported.targets))

        old = next(record for record in list_versions(self.cfg, self.mod()) if not record.active)
        activate_version(self.cfg, self.mod(), old.id)
        self.assertTrue(self.mod().installed)
        self.assertEqual((self.game / "unused.utoc").read_text(encoding="utf-8"), "unused.utoc")
        self.assertFalse((self.game / "companion.ucas").exists())
        for cfg in (self.cfg, second):
            imported, = custom_imports(cfg, load_install_records(cfg))
            self.assertEqual(imported.targets, ("base.pak", "unused.utoc"))

    def test_selected_file_missing_from_new_folder_rolls_back_without_touching_neighbor(self):
        folder = self.source / "Folder"
        folder.mkdir()
        (folder / "selected.bin").write_bytes(b"original")
        (folder / "unused.bin").write_bytes(b"unused")
        (self.game / "external.bin").write_bytes(b"unrelated")
        edit = ModInstallSettings(selected_files=("selected.bin",))
        with storage_policy(config=self.cfg):
            save_mod_settings(self.cfg, self.mod(), edit)
        self.install(self.cfg)
        source = self.incoming / "unused.bin"
        source.write_bytes(b"new")
        plan = PlannedMod("Incoming", ((source, Path("unused.bin")),), True)
        with self.assertRaises((OSError, ValueError)):
            update_mod_version(self.cfg, self.mod(), plan, "1.1.0", "keep")
        self.assertTrue(self.mod().installed)
        self.assertEqual((folder / "selected.bin").read_bytes(), b"original")
        self.assertEqual((self.game / "Folder" / "selected.bin").read_bytes(), b"original")
        self.assertEqual((self.game / "external.bin").read_bytes(), b"unrelated")
        self.assertFalse(pending_renames(self.cfg))

    def test_rename_preserves_id_and_remaps_inactive_members(self):
        self.add_mods("base.pak")
        update_mod_version(self.cfg, self.mod(), self.import_plan("new.pak"), "2.0.0", "keep")
        before = version_snapshot(self.cfg, self.mod())
        old = next(record for record in list_versions(self.cfg, self.mod()) if not record.active)
        rename_mod(self.cfg, self.mod(), "renamed.pak")
        self.assertEqual(version_snapshot(self.cfg, self.mod())["id"], before["id"])
        activate_version(self.cfg, self.mod(), old.id)
        self.assertEqual(self.mod().name, "renamed.pak")
        self.assertEqual(self.mod().src.read_text(encoding="utf-8"), "base.pak")
