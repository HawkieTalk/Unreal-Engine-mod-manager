from __future__ import annotations

import unittest

from mod_manager.preset_plan import execute_preset_plan, plan_presets
from mod_manager.presets import save_preset
from mod_manager.progress import reporting
from mod_manager.storage import load_config, load_mod_records, load_preset_records
from mod_manager.storage_policy import storage_policy
from tests.cli_support import CliEnvironment


class PresetExecutionProgressTests(CliEnvironment, unittest.TestCase):
    def test_install_progress_reports_real_member_order_and_results(self):
        self.add_mods("first.pak", "second.pak")
        self.assertTrue(save_preset("Loadout", ("first.pak", "second.pak"))[0])
        cfg = load_config()
        events = []
        with storage_policy(config=cfg), reporting(events.append):
            result = execute_preset_plan(plan_presets(cfg, ["Loadout"]))

        details = [event for event in events if event.item_action]
        self.assertEqual(
            [(event.name, event.item_action, event.item_state) for event in details],
            [(name, "install", state) for name in ("first.pak", "second.pak")
             for state in ("started", "finished")],
        )
        self.assertEqual([event.item_result for event in details if event.item_state == "finished"], list(result.items))
        self.assertTrue(all(event.mod_names == () for event in details))
        self.assertEqual(sum(event.stage == "preset_execution_validated" for event in events), 1)
        self.assertEqual(sum(event.stage == "preset_install_batch" for event in events), 0)
        self.assertFalse(result.cancelled)

    def test_cancel_after_current_mod_keeps_success_and_does_not_mark_partial_preset(self):
        self.add_mods("first.pak", "second.pak", "third.pak")
        self.assertTrue(save_preset("Loadout", ("first.pak", "second.pak", "third.pak"))[0])
        first_destination = self.game / "first.pak"
        cfg = load_config()

        with storage_policy(config=cfg):
            plan = plan_presets(cfg, ["Loadout"])
            result = execute_preset_plan(plan, should_cancel=first_destination.exists)

        self.assertTrue(result.cancelled)
        self.assertEqual([item.name for item in result.items], ["first.pak"])
        self.assertTrue(result.items[0].success)
        self.assertTrue(first_destination.is_file())
        self.assertFalse((self.game / "second.pak").exists())
        self.assertFalse((self.game / "third.pak").exists())
        self.assertEqual(load_mod_records()["first.pak"]["state"], "installed")
        self.assertNotEqual(load_preset_records()["Loadout"]["state"], "applied")

    def test_cancelled_deactivation_keeps_preset_managed_state(self):
        self.add_mods("first.pak", "second.pak")
        self.assertTrue(save_preset("Loadout", ("first.pak", "second.pak"))[0])
        cfg = load_config()
        first_destination = self.game / "first.pak"

        with storage_policy(config=cfg):
            install = execute_preset_plan(plan_presets(cfg, ["Loadout"]))
            self.assertFalse(install.errors)
            plan = plan_presets(cfg, ["Loadout"])
            result = execute_preset_plan(plan, should_cancel=lambda: not first_destination.exists())

        self.assertTrue(result.cancelled)
        self.assertEqual([item.name for item in result.items], ["first.pak"])
        self.assertFalse(first_destination.exists())
        self.assertTrue((self.game / "second.pak").is_file())
        self.assertEqual(load_mod_records()["first.pak"]["state"], "uninstalled")
        self.assertEqual(load_preset_records()["Loadout"]["state"], "applied")


if __name__ == "__main__":
    unittest.main()
