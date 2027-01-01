from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.cli_support import CliEnvironment
from mod_manager import storage
from mod_manager.artwork import ARTWORK_SUFFIX, read_artwork
from mod_manager.import_registry import directory_mods, register_directory_mod
from mod_manager.imports import PlannedMod
from mod_manager.labels import LabelDefinition, LabelState
from mod_manager.mods import append_mod_image, discover_mods, import_mod_image, mod_image_path, mod_image_paths
from mod_manager.mods import change_mods
from mod_manager.renames import rename_mod
from mod_manager.storage_policy import storage_policy
from mod_manager.trash import (
    TRASH_DIRECTORY, delete_entry, list_entries, preview_path, purge_entries, restore_entry, trash_mod, trash_version,
)
from mod_manager.versions import activate_version, list_versions, set_version_status, update_mod_version


class TrashTests(CliEnvironment, unittest.TestCase):
    def test_remaining_days_rounds_up_and_uses_the_utc_expiry_boundary(self):
        from mod_manager.trash import TrashEntry, remaining_days

        expires = datetime(2026, 1, 2, tzinfo=timezone.utc)
        entry = TrashEntry(self.source, "synthetic", {"expires_at": expires.isoformat()})
        self.assertEqual(remaining_days(entry, expires - timedelta(days=1, seconds=1)), 2)
        self.assertEqual(remaining_days(entry, expires - timedelta(seconds=1)), 1)
        self.assertEqual(remaining_days(entry, expires), 0)
        self.assertEqual(remaining_days(entry, expires + timedelta(seconds=1)), 0)

    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def mods(self):
        return discover_mods(self.cfg)

    def _publish_revision(self, number: str, mode: str = "keep"):
        mod, = self.mods()
        incoming = self.root / "different-name.pak"
        incoming.write_text(number, encoding="utf-8")
        plan = PlannedMod(incoming.name, ((incoming, Path(incoming.name)),), False)
        update_mod_version(self.cfg, mod, plan, number, mode)
        return self.mods()[0]

    def test_inactive_version_round_trip_preserves_status_and_current_payload(self):
        self.add_mods("sample.pak")
        mod, = self.mods()
        legacy, = list_versions(self.cfg, mod)
        set_version_status(self.cfg, mod, legacy.id, "crashes")
        mod = self._publish_revision("1.1.0")
        active, inactive = list_versions(self.cfg, mod)
        with self.assertRaises(ValueError):
            trash_version(self.cfg, mod, active.id, self.now)
        trash_version(self.cfg, mod, inactive.id, self.now)
        entry, = list_entries(self.cfg)
        self.assertTrue(entry.is_mod_version)
        self.assertEqual(entry.display_name, "sample.pak · v1.0.0")
        self.assertEqual(list_versions(self.cfg, mod), (active,))
        restore_entry(self.cfg, entry)
        self.assertEqual(list_versions(self.cfg, mod), (active, inactive))
        self.assertEqual(mod.src.read_text(encoding="utf-8"), "1.1.0")
        self.assertEqual(list_entries(self.cfg), [])

    def test_replace_version_can_be_restored_after_whole_mod_restore_under_new_name(self):
        self.add_mods("sample.pak")
        mod = self._publish_revision("2.0.0", "replace")
        previous, = list_entries(self.cfg)
        self.assertTrue(previous.is_mod_version)
        trash_mod(self.cfg, mod, self.now)
        with self.assertRaisesRegex(ValueError, "Restore the original mod"):
            restore_entry(self.cfg, previous)
        whole_mod = next(entry for entry in list_entries(self.cfg) if not entry.is_mod_version)
        restore_entry(self.cfg, whole_mod, "renamed.pak")
        mod, = self.mods()
        restore_entry(self.cfg, previous)
        active, inactive = list_versions(self.cfg, mod)
        self.assertTrue(active.active)
        self.assertFalse(inactive.active)
        activate_version(self.cfg, mod, inactive.id)
        self.assertEqual(mod.src.read_text(encoding="utf-8"), "sample.pak")
        self.assertFalse((self.source / "sample.pak").exists())

    def test_whole_mod_trash_carries_inactive_version_payloads(self):
        self.add_mods("sample.pak")
        mod = self._publish_revision("1.1.0")
        versions = list_versions(self.cfg, mod)
        trash_mod(self.cfg, mod, self.now)
        self.assertEqual(self.mods(), [])
        whole_mod, = list_entries(self.cfg)
        restore_entry(self.cfg, whole_mod, "restored.pak")
        restored, = self.mods()
        self.assertEqual(list_versions(self.cfg, restored), versions)
        inactive = next(version for version in versions if not version.active)
        activate_version(self.cfg, restored, inactive.id)
        self.assertEqual(restored.src.read_text(encoding="utf-8"), "sample.pak")

    def test_inactive_trash_catalog_failure_restores_the_archived_payload(self):
        self.add_mods("sample.pak")
        mod = self._publish_revision("1.1.0")
        before = list_versions(self.cfg, mod)
        inactive = next(version for version in before if not version.active)
        with patch("mod_manager.trash.remove_inactive_version", side_effect=PermissionError("catalog locked")):
            with self.assertRaises(PermissionError):
                trash_version(self.cfg, mod, inactive.id, self.now)
        self.assertEqual(list_versions(self.cfg, mod), before)
        self.assertEqual(list_entries(self.cfg), [])
        activate_version(self.cfg, mod, inactive.id)
        self.assertEqual(mod.src.read_text(encoding="utf-8"), "sample.pak")

    def test_active_copy_round_trip_preserves_payload_artwork_and_metadata(self):
        self.add_mods("sample.pak")
        art = self.source / "images" / "sample.pak.png"
        art.parent.mkdir()
        art.write_bytes(b"synthetic-artwork")
        with storage_policy(config=self.cfg):
            self.assertEqual(change_mods(self.mods(), "install").errors, 0)
            storage.save_label_state(LabelState({"Test": LabelDefinition()}, {"sample.pak": ["Test"]}))
            storage.update_favorites(self.cfg, ["sample.pak"], True)
            storage.save_presets({"core": ["sample.pak"]})
            trash_mod(self.cfg, self.mods()[0], self.now)
            self.assertFalse((self.source / "sample.pak").exists())
            self.assertFalse((self.game / "sample.pak").exists())
            self.assertFalse(art.exists())
            self.assertEqual(self.mods(), [])
            self.assertNotIn("sample.pak", storage.load_mod_records())
            self.assertEqual(storage.load_presets()["core"], [])
            entry, = list_entries(self.cfg)
            self.assertEqual(entry.data["expires_at"], (self.now + timedelta(days=14)).isoformat())
            restore_entry(self.cfg, entry)
            self.assertEqual((self.source / "sample.pak").read_text(), "sample.pak")
            self.assertEqual(art.read_bytes(), b"synthetic-artwork")
            self.assertFalse((self.game / "sample.pak").exists())
            self.assertEqual(storage.load_label_state().assignments["sample.pak"], ["Test"])
            self.assertEqual(storage.load_favorites(self.cfg), {"sample.pak"})
            self.assertEqual(storage.load_presets()["core"], ["sample.pak"])
            self.assertEqual(list_entries(self.cfg), [])

    def test_private_preview_survives_rename_trash_and_restore_under_a_new_name(self):
        self.add_mods("sample.pak")
        ok, message = import_mod_image(self.cfg, "sample.pak", b"private preview")
        self.assertTrue(ok, message)
        renamed = rename_mod(self.cfg, self.mods()[0], "renamed.pak").new_name
        art = mod_image_path(self.cfg, renamed)
        self.assertEqual(art.name, renamed + ARTWORK_SUFFIX)
        self.assertEqual(read_artwork(art), b"private preview")
        trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertFalse(art.exists())
        entry, = list_entries(self.cfg)
        self.assertEqual(read_artwork(preview_path(entry, self.cfg)), b"private preview")
        restore_entry(self.cfg, entry, "restored.pak")
        restored = mod_image_path(self.cfg, "restored.pak")
        self.assertEqual(restored.name, "restored.pak" + ARTWORK_SUFFIX)
        self.assertEqual(read_artwork(restored), b"private preview")

    def test_gallery_survives_rename_trash_and_restore_in_order(self):
        self.add_mods("sample.pak")
        images = [b"first image", b"second image", b"third image"]
        for data in images:
            ok, message = append_mod_image(self.cfg, "sample.pak", data)
            self.assertTrue(ok, message)
        old_paths = mod_image_paths(self.cfg, "sample.pak")
        renamed = rename_mod(self.cfg, self.mods()[0], "renamed.pak").new_name
        self.assertEqual(renamed, "renamed.pak")
        self.assertTrue(all(not path.exists() for path in old_paths))
        new_paths = mod_image_paths(self.cfg, renamed)
        self.assertEqual([read_artwork(path) for path in new_paths], images)

        trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertTrue(all(not path.exists() for path in new_paths))
        entry, = list_entries(self.cfg)
        self.assertEqual(read_artwork(preview_path(entry, self.cfg)), images[0])
        restore_entry(self.cfg, entry, "restored.pak")
        restored = mod_image_paths(self.cfg, "restored.pak")
        self.assertEqual([read_artwork(path) for path in restored], images)

    def test_group_move_failure_rolls_back_every_member(self):
        self.cfg["mod_group_extensions"] = ".pak,.utoc"
        self.add_mods("sample.pak", "sample.utoc")
        mod, = self.mods()
        rename = Path.rename

        def fail_second(source, target):
            if source == self.source / "sample.utoc":
                raise PermissionError("synthetic locked file")
            return rename(source, target)

        with patch.object(Path, "rename", fail_second):
            with self.assertRaises(PermissionError):
                trash_mod(self.cfg, mod, self.now)
        self.assertEqual((self.source / "sample.pak").read_text(), "sample.pak")
        self.assertEqual((self.source / "sample.utoc").read_text(), "sample.utoc")
        self.assertEqual(list_entries(self.cfg), [])

    def test_directory_registration_and_contents_round_trip(self):
        folder = self.source / "Folder"
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "mod.pak").write_bytes(b"nested")
        register_directory_mod(self.cfg, "Folder")
        trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertEqual(directory_mods(self.cfg), set())
        entry, = list_entries(self.cfg)
        restore_entry(self.cfg, entry)
        self.assertEqual((folder / "nested" / "mod.pak").read_bytes(), b"nested")
        self.assertEqual(directory_mods(self.cfg), {"folder"})

    def test_retention_uses_utc_boundary_and_never_deletes_active_library(self):
        self.add_mods("old.pak", "kept.pak")
        mod = next(mod for mod in self.mods() if mod.name == "old.pak")
        trash_mod(self.cfg, mod, self.now)
        self.assertFalse(purge_entries(self.cfg, expired_only=True, now=self.now + timedelta(days=14, microseconds=-1)).items)
        result = purge_entries(self.cfg, expired_only=True, now=self.now + timedelta(days=14))
        self.assertEqual([item.success for item in result.items], [True])
        self.assertEqual(list_entries(self.cfg), [])
        self.assertEqual((self.source / "kept.pak").read_text(), "kept.pak")

    def test_restore_conflict_preserves_both_copies_and_supports_new_name(self):
        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        (self.source / "sample.pak").write_bytes(b"replacement")
        with self.assertRaises(FileExistsError):
            restore_entry(self.cfg, entry)
        restore_entry(self.cfg, entry, "restored.pak")
        self.assertEqual((self.source / "sample.pak").read_bytes(), b"replacement")
        self.assertEqual((self.source / "restored.pak").read_text(), "sample.pak")

    def test_manual_partial_and_complete_removal_are_reconciled(self):
        self.cfg["mod_group_extensions"] = ".pak,.utoc"
        self.add_mods("sample.pak", "sample.utoc")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        (entry.path / entry.data["files"][0]["stored"]).unlink()
        partial, = list_entries(self.cfg)
        self.assertEqual(len(partial.missing), 1)
        with self.assertRaises(FileNotFoundError):
            restore_entry(self.cfg, partial)
        (entry.path / entry.data["files"][1]["stored"]).unlink()
        self.assertEqual(list_entries(self.cfg), [])

    def test_uninstall_failure_keeps_the_source_out_of_trash(self):
        self.add_mods("sample.pak")
        with storage_policy(config=self.cfg):
            self.assertEqual(change_mods(self.mods(), "install").errors, 0)
        with patch("mod_manager.install_transaction._move_no_replace", side_effect=PermissionError("synthetic locked destination")):
            with self.assertRaises(OSError):
                trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertTrue((self.source / "sample.pak").is_file())
        self.assertTrue((self.game / "sample.pak").is_file())
        self.assertEqual(list_entries(self.cfg), [])

    def test_trashing_mod_keeps_an_unverified_game_file_even_when_the_name_matches(self):
        self.add_mods("sample.pak")
        (self.game / "sample.pak").write_bytes(b"external")
        trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertEqual((self.game / "sample.pak").read_bytes(), b"external")
        self.assertFalse((self.source / "sample.pak").exists())

    def test_restore_metadata_failure_returns_files_to_trash(self):
        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        with patch("mod_manager.trash._restore_metadata", side_effect=PermissionError("synthetic metadata lock")):
            with self.assertRaises(PermissionError):
                restore_entry(self.cfg, entry)
        self.assertFalse((self.source / "sample.pak").exists())
        recovered, = list_entries(self.cfg)
        self.assertFalse(recovered.missing)
        restore_entry(self.cfg, recovered)
        self.assertTrue((self.source / "sample.pak").is_file())

    def test_deleted_profile_keeps_trash_visible_and_blocks_restore(self):
        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        cfg = {"game_profiles": [], "active_game_profile_id": ""}
        entry, = list_entries(cfg)
        with self.assertRaises(ValueError):
            restore_entry(cfg, entry)
        self.assertTrue(entry.path.is_dir())
        delete_entry(entry)
        self.assertEqual(list_entries(cfg), [])

    def test_invalid_original_path_never_restores_outside_library(self):
        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        entry.data["files"][0]["original"] = "../outside.pak"
        storage.save_json(entry.path / "entry.json", entry.data)
        with self.assertRaises(ValueError):
            list_entries(self.cfg)
        self.assertFalse((self.root / "outside.pak").exists())

    def test_cli_requires_confirmation_and_restores_without_installation(self):
        self.add_mods("sample.pak")
        self.assertEqual(self.request(["mods", "delete", "1"])[0], 1)
        self.assertTrue((self.source / "sample.pak").exists())
        self.assertEqual(self.request(["mods", "delete", "1", "--yes"])[0], 0)
        entry, = list_entries(self.cfg)
        code, listing, _errors = self.request(["trash", "list"])
        self.assertEqual(code, 0)
        self.assertIn(entry.identifier, listing)
        self.assertEqual(self.request(["trash", "delete", entry.identifier])[0], 1)
        self.assertEqual(self.request(["trash", "restore", entry.identifier])[0], 0)
        self.assertTrue((self.source / "sample.pak").exists())
        self.assertFalse((self.game / "sample.pak").exists())

    def test_failed_rollback_retains_original_payload_when_source_name_was_recreated(self):
        self.cfg["mod_group_extensions"] = ".pak,.utoc"
        self.add_mods("sample.pak", "sample.utoc")
        rename = Path.rename

        def collide_during_second_move(source, target):
            if source == self.source / "sample.utoc":
                (self.source / "sample.pak").write_bytes(b"new-user-file")
                raise PermissionError("synthetic second member lock")
            return rename(source, target)

        with patch.object(Path, "rename", collide_during_second_move):
            with self.assertRaises(FileExistsError):
                trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = (self.source / TRASH_DIRECTORY).iterdir()
        data = storage.load_json(entry / "entry.json", {})
        self.assertEqual((entry / data["files"][0]["stored"]).read_bytes(), b"sample.pak")
        self.assertEqual((self.source / "sample.pak").read_bytes(), b"new-user-file")
        self.assertEqual((self.source / "sample.utoc").read_bytes(), b"sample.utoc")

    def test_preparing_journal_recovers_files_and_metadata_after_restart(self):
        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        data = {**entry.data, "state": "preparing"}
        storage.save_json(entry.path / "entry.json", data)
        self.assertEqual(list_entries(self.cfg), [])
        self.assertEqual((self.source / "sample.pak").read_bytes(), b"sample.pak")

    def test_restoring_journal_returns_interrupted_moves_to_trash(self):
        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        member = entry.data["files"][0]
        (entry.path / member["stored"]).rename(self.source / member["original"])
        data = {**entry.data, "state": "restoring", "restore_moves": [member]}
        storage.save_json(entry.path / "entry.json", data)
        recovered, = list_entries(self.cfg)
        self.assertFalse((self.source / "sample.pak").exists())
        self.assertFalse(recovered.missing)
        restore_entry(self.cfg, recovered)
        self.assertEqual((self.source / "sample.pak").read_bytes(), b"sample.pak")

    def test_import_cannot_replace_the_application_trash_directory(self):
        from mod_manager.imports import PlannedMod, publish_plan, resolve_plans

        self.add_mods("sample.pak")
        trash_mod(self.cfg, self.mods()[0], self.now)
        entry, = list_entries(self.cfg)
        payload = self.root / "incoming.pak"
        payload.write_bytes(b"incoming")
        plan = PlannedMod(TRASH_DIRECTORY, ((payload, Path("incoming.pak")),), True, replace_existing=True)
        ok, _message = publish_plan(self.cfg, plan)
        self.assertFalse(ok)
        resolved, = resolve_plans(self.cfg, [plan], lambda _name: "replace")
        self.assertNotEqual(resolved.name, TRASH_DIRECTORY)
        self.assertTrue(entry.path.exists())

    def test_folder_link_deactivation_never_deletes_its_source(self):
        from mod_manager.links import mklink

        folder = self.source / "Linked"
        folder.mkdir()
        (folder / "mod.pak").write_bytes(b"linked-payload")
        register_directory_mod(self.cfg, "Linked")
        self.cfg["install_mode"] = "link"
        ok, message = mklink(folder, self.game / "Linked")
        self.assertTrue(ok, message)
        trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertFalse((self.game / "Linked").exists())
        entry, = list_entries(self.cfg)
        restore_entry(self.cfg, entry)
        self.assertEqual((folder / "mod.pak").read_bytes(), b"linked-payload")

    def test_overlapping_game_directory_cannot_remove_source_before_trashing(self):
        self.add_mods("sample.pak")
        self.cfg["game_mods_dir"] = str(self.source)
        self.cfg["install_mode"] = "copy"
        with self.assertRaises(ValueError):
            trash_mod(self.cfg, self.mods()[0], self.now)
        self.assertEqual((self.source / "sample.pak").read_bytes(), b"sample.pak")
        self.assertEqual(list_entries(self.cfg), [])

    def test_unconfigured_game_directory_skips_deactivation(self):
        self.add_mods("sample.pak")
        (self.game / "sample.pak").write_bytes(b"unrelated-file")
        mod, = self.mods()
        self.cfg["game_mods_dir"] = ""
        trash_mod(self.cfg, mod, self.now)
        self.assertEqual((self.game / "sample.pak").read_bytes(), b"unrelated-file")
        entry, = list_entries(self.cfg)
        self.assertEqual((entry.path / entry.data["files"][0]["stored"]).read_bytes(), b"sample.pak")
