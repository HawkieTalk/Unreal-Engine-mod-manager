from __future__ import annotations

import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mod_manager import install_transaction, windows_link_batch
from mod_manager.mods import apply_mods_batch_result, discover_mods
from mod_manager.platform_utils import is_junction
from mod_manager.preset_plan import execute_preset_plan, plan_presets
from mod_manager.presets import apply_preset_result, deactivate_preset_result, save_preset
from mod_manager.progress import reporting
from mod_manager.storage import load_config
from mod_manager.storage_policy import storage_policy
from tests.cli_support import CliEnvironment


UNICODE_TOKENS = ("中文", "😀", "кирилиця", "space !% marker")


def prepare_link_batch_fixture(environment: CliEnvironment, count: int = 120):
    profile = environment.cfg["game_profiles"][0]
    profile.update(install_mode="link", mod_extensions=".pak,folders", mod_group_extensions=".pak,.utoc")
    expected = {}
    for index in range(count):
        token = UNICODE_TOKENS[index % len(UNICODE_TOKENS)]
        if index % 2:
            name = f"{index:03d} {token} !% mod.pak"
            source = environment.source / name
            source.write_bytes(name.encode("utf-8"))
            is_dir = False
            destinations = [name]
            if index == 117:
                sibling = source.with_suffix(".utoc")
                sibling.write_bytes(b"grouped sibling")
                destinations.append(sibling.name)
        else:
            name = f"{index:03d} {token} folder !%"
            source = environment.source / name
            source.mkdir()
            (source / "payload.bin").write_bytes(name.encode("utf-8"))
            is_dir = True
            destinations = [name]
        expected[name] = (source, is_dir, destinations)
    environment.write_config()
    return expected


class PresetLinkBatchTests(CliEnvironment, unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "the batch link runner requires Windows cmd.exe")
    def test_cancel_during_batch_staging_cleans_unpublished_links(self):
        expected = prepare_link_batch_fixture(self, count=4)
        self.assertTrue(save_preset("Batch links", expected)[0])
        cfg = load_config()
        original_batch = install_transaction.mklink_batch
        staged = []
        events = []

        def stage_and_cancel(requests):
            outcomes = original_batch(requests)
            self.assertTrue(all(success for success, _message in outcomes))
            staged.extend(destination for _source, destination, _is_dir in requests)
            self.assertTrue(all(path.exists() for path in staged))
            return outcomes

        with (
            storage_policy(config=cfg),
            reporting(events.append),
            patch.object(install_transaction, "mklink_batch", side_effect=stage_and_cancel),
        ):
            result = execute_preset_plan(plan_presets(cfg, ["Batch links"]), should_cancel=lambda: bool(staged))

        self.assertTrue(staged)
        self.assertEqual([event.total for event in events if event.stage == "preset_install_batch"], [4])
        self.assertTrue(result.cancelled)
        self.assertEqual(result.items, ())
        self.assertEqual(list(self.game.iterdir()), [])
        self.assertTrue(all(not path.exists() for path in staged))
        self.assertTrue(all(source.exists() for source, _is_dir, _destinations in expected.values()))

    @unittest.skipUnless(os.name == "nt", "the batch link runner requires Windows cmd.exe")
    def test_large_link_install_batches_real_links_and_deactivation_preserves_sources(self):
        expected = prepare_link_batch_fixture(self)
        cfg = load_config()
        mods = discover_mods(cfg)
        self.assertEqual(len(mods), len(expected))
        self.assertTrue(save_preset("Batch links", expected)[0])
        original_run = windows_link_batch.subprocess.run
        original_index = install_transaction.ownership_index
        with (patch.object(windows_link_batch.subprocess, "run", wraps=original_run) as run,
              patch.object(install_transaction, "ownership_index", wraps=original_index) as ownership):
            result = apply_preset_result(cfg, "Batch links")

        self.assertTrue(all(item.success for item in result.items), result.summary())
        self.assertEqual(run.call_count, 1)
        self.assertEqual(ownership.call_count, 1)
        self.assertEqual({path.name for path in self.game.iterdir()},
                         {name for _source, _is_dir, names in expected.values() for name in names})
        for mod in discover_mods(cfg):
            source, is_dir, destinations = expected[mod.name]
            self.assertTrue(os.path.samefile(source, mod.dest), mod.name)
            self.assertEqual(is_junction(mod.dest) if is_dir else mod.dest.is_symlink(), True, mod.name)
            for destination in destinations[1:]:
                self.assertTrue((self.game / destination).is_symlink(), destination)
        result = deactivate_preset_result(cfg, "Batch links")
        self.assertTrue(all(item.success for item in result.items), result.summary())
        self.assertEqual(list(self.game.iterdir()), [])
        for source, is_dir, _destinations in expected.values():
            payload = source / "payload.bin" if is_dir else source
            self.assertTrue(payload.is_file())

    @unittest.skipUnless(os.name == "nt", "the batch link runner requires Windows cmd.exe")
    def test_mixed_copy_and_link_modes_keep_conflicts_out_of_the_batch(self):
        profile = self.cfg["game_profiles"][0]
        profile.update(install_mode="link", mod_extensions=".pak")
        names = ("linked.pak", "sibling.pak", "copied.pak", "blocked.pak")
        for name in names:
            (self.source / name).write_bytes(name.encode("utf-8"))
        (self.game / "blocked.pak").write_bytes(b"user data")
        self.write_config()
        cfg = load_config()
        mods = {mod.name: mod for mod in discover_mods(cfg)}
        work = [mods["linked.pak"], mods["sibling.pak"],
                replace(mods["copied.pak"], copy_install=True), mods["blocked.pak"]]
        original_run = windows_link_batch.subprocess.run

        with patch.object(windows_link_batch.subprocess, "run", wraps=original_run) as run:
            result = apply_mods_batch_result(work)

        outcomes = {item.name: item for item in result.items}
        self.assertTrue(outcomes["linked.pak"].success, outcomes["linked.pak"].message)
        self.assertTrue(outcomes["sibling.pak"].success, outcomes["sibling.pak"].message)
        self.assertTrue(outcomes["copied.pak"].success, outcomes["copied.pak"].message)
        self.assertFalse(outcomes["blocked.pak"].success)
        self.assertEqual(run.call_count, 1)
        self.assertTrue(os.path.samefile(self.source / "linked.pak", self.game / "linked.pak"))
        self.assertTrue(os.path.samefile(self.source / "sibling.pak", self.game / "sibling.pak"))
        self.assertFalse((self.game / "copied.pak").is_symlink())
        self.assertEqual((self.game / "copied.pak").read_bytes(), b"copied.pak")
        self.assertEqual((self.game / "blocked.pak").read_bytes(), b"user data")

    @unittest.skipUnless(os.name == "nt", "the batch link runner requires Windows cmd.exe")
    def test_partial_cmd_failure_rolls_back_group_and_keeps_sibling_mod(self):
        profile = self.cfg["game_profiles"][0]
        profile.update(install_mode="link", mod_extensions=".pak", mod_group_extensions=".pak,.utoc")
        (self.source / "bundle.pak").write_bytes(b"bundle primary")
        (self.source / "bundle.utoc").write_bytes(b"bundle sibling")
        (self.source / "independent.pak").write_bytes(b"independent")
        self.write_config()
        cfg = load_config()
        mods = discover_mods(cfg)
        original_run = windows_link_batch.subprocess.run

        def fail_one_stage(*args, **kwargs):
            Path(kwargs["env"]["MM_DST_1"]).write_bytes(b"appeared during batch")
            return original_run(*args, **kwargs)

        with patch.object(windows_link_batch.subprocess, "run", side_effect=fail_one_stage):
            result = apply_mods_batch_result(mods)

        outcomes = {item.name: item for item in result.items}
        self.assertFalse(outcomes["bundle.pak"].success)
        self.assertTrue(outcomes["independent.pak"].success, outcomes["independent.pak"].message)
        self.assertFalse((self.game / "bundle.pak").exists())
        self.assertFalse((self.game / "bundle.utoc").exists())
        self.assertTrue(os.path.samefile(self.source / "independent.pak", self.game / "independent.pak"))
        self.assertFalse(next(mod for mod in discover_mods(cfg) if mod.name == "bundle.pak").installed)
        self.assertTrue(next(mod for mod in discover_mods(cfg) if mod.name == "independent.pak").installed)

    @unittest.skipUnless(os.name == "nt", "the batch link runner requires Windows cmd.exe")
    def test_destination_created_after_staging_is_preserved(self):
        profile = self.cfg["game_profiles"][0]
        profile.update(install_mode="link", mod_extensions=".pak")
        for name in ("racing.pak", "sibling.pak"):
            (self.source / name).write_bytes(name.encode("utf-8"))
        self.write_config()
        cfg = load_config()
        mods = discover_mods(cfg)
        original_run = windows_link_batch.subprocess.run

        def race_publish(*args, **kwargs):
            result = original_run(*args, **kwargs)
            Path(cfg["game_mods_dir"], "racing.pak").write_bytes(b"created after staging")
            return result

        with patch.object(windows_link_batch.subprocess, "run", side_effect=race_publish):
            result = apply_mods_batch_result(mods)

        outcomes = {item.name: item for item in result.items}
        self.assertFalse(outcomes["racing.pak"].success)
        self.assertTrue(outcomes["sibling.pak"].success, outcomes["sibling.pak"].message)
        self.assertEqual((self.game / "racing.pak").read_bytes(), b"created after staging")
        self.assertTrue(os.path.samefile(self.source / "sibling.pak", self.game / "sibling.pak"))


if __name__ == "__main__":
    unittest.main()
