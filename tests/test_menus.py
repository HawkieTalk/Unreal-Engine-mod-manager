from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_manager import menus, settings_schema
from mod_manager.cli_menu_io import choose_conflicts
from mod_manager.install_conflicts import InstallConflict

_ROOT = Path(tempfile.gettempdir())


class GameProfilePromptTests(unittest.TestCase):
    """The console prompt is generated from the schema, so it never drifts from the GUI."""

    def _run(self, answers: dict, existing: dict | None = None) -> dict | None:
        asked = []

        def fake_prompt(text: str) -> str:
            asked.append(text)
            for key, value in answers.items():
                if text.startswith(key):
                    return value
            return ""

        with patch("mod_manager.cli_menu_io.prompt", side_effect=fake_prompt):
            values = menus._prompt_game_profile(existing)
        self.asked = asked
        return values

    def test_the_prompt_covers_every_per_game_field(self):
        values = self._run({"Game name": "Stalker Two"})

        self.assertIsNotNone(values)
        for spec in settings_schema.MODS_FIELDS:
            self.assertIn(spec.key, values, spec.key)
            self.assertTrue(any(text.startswith(spec.label) for text in self.asked), spec.label)

    def test_the_install_method_and_grouping_answers_are_stored(self):
        values = self._run({
            "Game name": "Stalker Two",
            "Install method": "copy",
            "Grouped extensions": ".pak,.utoc,.ucas",
        })

        self.assertEqual(values["install_mode"], "copy")
        self.assertEqual(values["mod_group_extensions"], ".pak,.utoc,.ucas")

    def test_an_unknown_install_method_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Install method"):
            self._run({"Game name": "Stalker Two", "Install method": "teleport"})

    def test_empty_answers_keep_the_existing_profile_values(self):
        existing = {"name": "Old", "install_mode": "copy", "mod_group_extensions": ".pak"}

        values = self._run({}, existing)

        self.assertEqual(values["name"], "Old")
        self.assertEqual(values["install_mode"], "copy")
        self.assertEqual(values["mod_group_extensions"], ".pak")

    def test_an_empty_game_name_cancels(self):
        self.assertIsNone(self._run({}))


class ConfirmOverwriteTests(unittest.TestCase):
    def setUp(self):
        self.source = _ROOT / "source" / "weapon.pak"
        self.destination = _ROOT / "game" / "weapon.pak"

    def conflict(self, replaceable=True):
        incoming = (1, 1, "file", 12, 1_000_000_000, 0)
        existing = (1, 2, "file", 34, 2_000_000_000, 0)
        return InstallConflict(
            "weapon.pak", self.source, self.destination, replaceable,
            12, 34, 1_000_000_000, 2_000_000_000, (incoming, ()), (existing, (), ()), (),
        )

    def test_replace_choice_returns_a_decision_and_prints_comparison_metadata(self):
        conflict = self.conflict()
        with patch("mod_manager.cli_menu_io.prompt", return_value="r"), patch("sys.stdout", new_callable=io.StringIO) as out:
            decisions = choose_conflicts((conflict,))

        self.assertEqual(decisions, {conflict: "replace"})
        self.assertIn("Incoming: File, 12 bytes", out.getvalue())
        self.assertIn("Existing: File, 34 bytes", out.getvalue())
        self.assertIn("1970-01-01", out.getvalue())

    def test_protected_path_offers_skip_or_cancel_but_not_replace(self):
        conflict = self.conflict(replaceable=False)
        with patch("mod_manager.cli_menu_io.prompt", side_effect=["r", "s"]) as prompt:
            decisions = choose_conflicts((conflict,))

        self.assertEqual(decisions, {conflict: "skip"})
        self.assertEqual(prompt.call_count, 2)

    def test_cancel_stops_the_remaining_conflicts(self):
        with patch("mod_manager.cli_menu_io.prompt", return_value="c"):
            self.assertIsNone(choose_conflicts((self.conflict(), self.conflict())))


if __name__ == "__main__":
    unittest.main()
