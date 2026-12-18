from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_manager import install_conflicts, install_transaction, storage
from mod_manager.custom_mod_settings import ModInstallSettings, save_mod_settings
from mod_manager.install_conflicts import plan_install_conflicts
from mod_manager.mods import apply_mods_batch_result, deactivate_mod_result, discover_mods
from tests.cli_support import CliEnvironment


class InstallTransactionTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()

    def mod(self, name: str):
        return next(mod for mod in discover_mods(self.cfg) if mod.name == name)

    def contents(self):
        source = self.source / "Bundle"
        (source / "shared").mkdir(parents=True)
        (source / "empty").mkdir()
        (source / "shared" / "conflict.txt").write_text("new")
        (source / "shared" / "fresh.txt").write_text("fresh")
        current = self.mod("Bundle")
        save_mod_settings(self.cfg, current, ModInstallSettings("custom", str(self.game), "copy", layout="contents"))
        return self.mod("Bundle")

    def test_contents_partial_install_and_uninstall_keep_unmanaged_paths(self):
        mod = self.contents()
        shared = self.game / "shared"
        shared.mkdir()
        (shared / "conflict.txt").write_text("old")
        (shared / "unmanaged.txt").write_text("keep")
        (conflict,) = plan_install_conflicts([mod])
        self.assertEqual((conflict.source_size, conflict.destination_size), (3, 3))
        self.assertTrue(conflict.replaceable)

        result = apply_mods_batch_result([mod], decisions={conflict: "skip"})

        self.assertEqual(result.items[0].action, "partial")
        self.assertTrue(self.mod("Bundle").partially_installed)
        self.assertEqual((shared / "fresh.txt").read_text(), "fresh")
        self.assertTrue((self.game / "empty").is_dir())
        self.assertTrue(deactivate_mod_result(self.mod("Bundle")).success)
        self.assertEqual({path.name for path in shared.iterdir()}, {"conflict.txt", "unmanaged.txt"})
        self.assertFalse((self.game / "empty").exists())
        self.assertEqual((mod.src / "shared" / "fresh.txt").read_text(), "fresh")

    def test_changed_approval_blocks_all_members_before_publication(self):
        mod = self.contents()
        shared = self.game / "shared"
        shared.mkdir()
        target = shared / "conflict.txt"
        target.write_text("old")
        (conflict,) = plan_install_conflicts([mod])
        target.write_text("different")

        result = apply_mods_batch_result([mod], decisions={conflict: "replace"})

        self.assertFalse(result.items[0].success)
        self.assertEqual(target.read_text(), "different")
        self.assertFalse((shared / "fresh.txt").exists())
        self.assertFalse((self.game / "empty").exists())

    def test_skip_remains_in_effect_when_reviewed_file_is_removed(self):
        mod = self.contents()
        shared = self.game / "shared"
        shared.mkdir()
        target = shared / "conflict.txt"
        target.write_text("old")
        (conflict,) = plan_install_conflicts([mod])
        target.unlink()

        result = apply_mods_batch_result([mod], decisions={conflict: "skip"})

        self.assertEqual(result.items[0].action, "partial")
        self.assertFalse(target.exists())

    def test_publication_failure_restores_old_file_and_removes_new_paths(self):
        mod = self.contents()
        shared = self.game / "shared"
        shared.mkdir()
        target = shared / "conflict.txt"
        target.write_text("old")
        (conflict,) = plan_install_conflicts([mod])
        original = install_transaction._move_no_replace

        def move(source: Path, destination: Path) -> None:
            if destination.name == "fresh.txt" and source.name.startswith("new-"):
                raise OSError("injected publication failure")
            original(source, destination)

        with patch.object(install_transaction, "_move_no_replace", side_effect=move):
            result = apply_mods_batch_result([mod], decisions={conflict: "replace"})

        self.assertFalse(result.items[0].success)
        self.assertEqual(target.read_text(), "old")
        self.assertEqual(set(self.game.iterdir()), {shared})
        self.assertFalse(self.mod("Bundle").has_installation)

    def test_receipt_failure_rolls_back_every_publication(self):
        mod = self.contents()
        shared = self.game / "shared"
        shared.mkdir()
        target = shared / "conflict.txt"
        target.write_text("old")
        (conflict,) = plan_install_conflicts([mod])

        with patch.object(install_transaction, "save_mod_records", side_effect=OSError("injected receipt failure")):
            result = apply_mods_batch_result([mod], decisions={conflict: "replace"})

        self.assertFalse(result.items[0].success)
        self.assertEqual(target.read_text(), "old")
        self.assertEqual(set(self.game.iterdir()), {shared})
        self.assertFalse(self.mod("Bundle").has_installation)

    def test_cleanup_failure_reports_retained_workspace_and_committed_install(self):
        self.add_mods("sample.pak")
        with patch.object(install_transaction.shutil, "rmtree", side_effect=PermissionError("workspace locked")):
            result = apply_mods_batch_result([self.mod("sample.pak")])

        self.assertTrue(result.items[0].success)
        self.assertTrue(self.mod("sample.pak").installed)
        (workspace,) = self.game.glob(".mod-deploy-*")
        self.assertIn(str(workspace), result.summary())
        self.assertIn("workspace locked", result.summary())

    def test_other_mod_receipt_protects_modified_destination(self):
        (self.source / "Bundle").mkdir()
        (self.source / "Bundle" / "same.txt").write_text("bundle")
        self.add_mods("same.txt")
        self.assertTrue(apply_mods_batch_result([self.mod("same.txt")]).items[0].success)
        target = self.game / "same.txt"
        target.write_text("changed externally")
        previous = self.mod("Bundle")
        save_mod_settings(self.cfg, previous, ModInstallSettings("custom", str(self.game), "copy", layout="contents"))
        mod = self.mod("Bundle")
        (conflict,) = plan_install_conflicts([mod])

        self.assertFalse(conflict.replaceable)
        self.assertFalse(apply_mods_batch_result([mod], overwrite=True).items[0].success)
        self.assertFalse(deactivate_mod_result(self.mod("same.txt")).success)
        self.assertEqual(target.read_text(), "changed externally")

    def test_other_mod_receipt_protects_destination_after_source_disappears(self):
        (self.source / "Bundle").mkdir()
        (self.source / "Bundle" / "Same.txt").write_text("bundle")
        self.add_mods("Same.txt")
        self.assertTrue(apply_mods_batch_result([self.mod("Same.txt")]).items[0].success)
        (self.source / "Same.txt").unlink()
        previous = self.mod("Bundle")
        save_mod_settings(self.cfg, previous, ModInstallSettings("custom", str(self.game), "copy", layout="contents"))
        bundle = self.mod("Bundle")

        (conflict,) = plan_install_conflicts([bundle])

        self.assertFalse(conflict.replaceable)
        self.assertFalse(apply_mods_batch_result([bundle], overwrite=True).items[0].success)
        self.assertEqual((self.game / "Same.txt").read_text(), "Same.txt")

    def test_install_refuses_file_swapped_after_ownership_check(self):
        self.add_mods("sample.pak")
        self.assertTrue(apply_mods_batch_result([self.mod("sample.pak")]).items[0].success)
        target = self.game / "sample.pak"
        replacement = self.root / "replacement"
        replacement.write_text("other")
        original = install_conflicts.receipt_snapshots

        def snapshots(mod):
            result = original(mod)
            os.replace(replacement, target)
            return result

        with patch.object(install_conflicts, "receipt_snapshots", side_effect=snapshots):
            result = apply_mods_batch_result([self.mod("sample.pak")])

        self.assertFalse(result.items[0].success)
        self.assertEqual(target.read_text(), "other")
        self.assertFalse(self.mod("sample.pak").installed)

    def test_copy_uninstall_refuses_file_swapped_after_ownership_check(self):
        self.add_mods("sample.pak")
        self.assertTrue(apply_mods_batch_result([self.mod("sample.pak")]).items[0].success)
        target = self.game / "sample.pak"
        replacement = self.root / "replacement"
        replacement.write_text("other")
        original = install_transaction.receipt_snapshots

        def snapshots(mod):
            result = original(mod)
            os.replace(replacement, target)
            return result

        with patch.object(install_transaction, "receipt_snapshots", side_effect=snapshots):
            result = deactivate_mod_result(self.mod("sample.pak"))

        self.assertFalse(result.success)
        self.assertEqual(target.read_text(), "other")
