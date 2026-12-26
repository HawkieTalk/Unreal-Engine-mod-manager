from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_manager.presets import save_preset
from mod_manager.storage import load_preset_records, save_presets
from mod_manager.storage_policy import storage_policy


class PresetStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.legacy_path = self.root / "presets.json"
        self.profile_dir = self.root / "profiles"
        self.config = {
            "active_game_profile_id": "active",
            "game_profiles": [
                {"id": "active", "name": "Active", "created_at": "now"},
                {"id": "inactive", "name": "Inactive", "created_at": "then"},
            ],
        }
        self.paths = (
            patch("mod_manager.storage.PRESETS_PATH", self.legacy_path),
            patch("mod_manager.storage.PROFILE_DATA_DIR", self.profile_dir),
        )
        for path in self.paths:
            path.start()
            self.addCleanup(path.stop)
        self.policy = storage_policy(config=self.config)
        self.policy.__enter__()
        self.addCleanup(self.policy.__exit__, None, None, None)

    def test_saves_order_inactive_members_and_deduplicates_exact_names(self):
        save_presets({"Existing": ["old.pak"]})

        result = save_preset("  Selected  ", ["z.pak", "a.pak", "z.pak", "Z.pak"])

        self.assertTrue(result[0])
        records = load_preset_records()
        self.assertEqual(records["Selected"]["mods"], ["z.pak", "a.pak", "Z.pak"])
        self.assertEqual(records["Selected"]["state"], "saved")
        path = self.profile_dir / "active-presets.json"
        self.assertTrue(path.is_file())
        self.assertFalse(self.legacy_path.exists())

    def test_empty_members_and_blank_name_do_not_write(self):
        with patch("mod_manager.presets.save_presets") as save:
            self.assertFalse(save_preset("Empty", [])[0])
            self.assertFalse(save_preset("  ", ["z.pak"])[0])
        save.assert_not_called()

    def test_same_name_replaces_members_in_active_profile(self):
        save_presets({"Selected": ["old.pak"]})

        self.assertTrue(save_preset("Selected", ["new.pak"])[0])

        self.assertEqual(load_preset_records()["Selected"]["mods"], ["new.pak"])

    def test_legacy_preset_records_remain_visible_in_first_profile_scope(self):
        self.legacy_path.write_text(json.dumps({"Legacy": ["old.pak"]}), encoding="utf-8")
        self.assertEqual(load_preset_records()["Legacy"]["mods"], ["old.pak"])


if __name__ == "__main__":
    unittest.main()
