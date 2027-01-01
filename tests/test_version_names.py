from pathlib import Path
import unittest

from mod_manager import storage
from mod_manager.imports import PlannedMod
from mod_manager.mods import discover_mods
from mod_manager.versions import (
    activate_version, detect_version_from_name, list_versions, register_new_version, set_mod_version,
    set_version_status, update_mod_version,
)
from tests.cli_support import CliEnvironment


class VersionNameParserTests(unittest.TestCase):
    def test_accepts_clear_trailing_version_tokens(self):
        cases = (
            ("Some Mod 1.2.3", False, "1.2.3"),
            ("Some Mod-v01_2_3", False, "1.2.3"),
            ("Some Mod_1-2-3", False, "1.2.3"),
            ("Some Mod (V1.6.1)", False, "1.6.1"),
            ("Some Mod[1.6.1]", False, "1.6.1"),
            ("SomeMod(V1_6_1)", False, "1.6.1"),
            ("Game 2 v1.6.1", False, "1.6.1"),
            ("v161", False, "1.6.1"),
            ("SomeMod-v161.pak", True, "1.6.1"),
            ("SomeMod-v1.6.1", True, "1.6.1"),
            ("SomeMod-1.2.3", True, "1.2.3"),
        )
        for name, is_file, expected in cases:
            with self.subTest(name=name, is_file=is_file):
                self.assertEqual(detect_version_from_name(name, is_file=is_file), expected)

    def test_rejects_ambiguous_incomplete_and_longer_tails(self):
        cases = (
            ("123", False),
            ("Some Mod 2024-01-02", False),
            ("Some Mod 2024.01.02", False),
            ("Some Mod 1.2", False),
            ("Some Mod 1.2.3.4", False),
            ("Some Mod 1-2-3-4", False),
            ("Some Mod 1-2.3.4", False),
            ("Some Mod (1.2.3]", False),
            ("Some Mod 1.2.3.pak", False),
        )
        for name, is_file in cases:
            with self.subTest(name=name, is_file=is_file):
                self.assertIsNone(detect_version_from_name(name, is_file=is_file))


class InferredVersionTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()

    def mod(self):
        mod, = discover_mods(self.cfg)
        return mod

    def import_plan(self):
        source = self.root / "incoming.pak"
        source.write_bytes(b"updated")
        return PlannedMod("Incoming", ((source, Path("incoming.pak")),), False)

    def test_read_is_implicit_and_status_materializes_the_inferred_number(self):
        self.add_mods("Base-v2_3_4.pak")
        mod = self.mod()
        inferred, = list_versions(self.cfg, mod)
        self.assertEqual((inferred.id, inferred.number, inferred.active), ("legacy", "2.3.4", True))
        self.assertFalse((self.source / ".mod-versions").exists())

        set_version_status(self.cfg, mod, inferred.id, "working")
        saved, = list_versions(self.cfg, mod)
        self.assertEqual((saved.number, saved.status, saved.active), ("2.3.4", "working", True))
        self.assertTrue((self.source / ".mod-versions" / "catalog.json").is_file())

    def test_explicit_catalog_number_wins_and_legacy_does_not_target_it(self):
        self.add_mods("Base-v2_3_4.pak")
        mod = self.mod()
        register_new_version(self.cfg, mod, "5.0.0")
        explicit, = list_versions(self.cfg, mod)
        self.assertEqual(explicit.number, "5.0.0")
        with self.assertRaises(ValueError):
            set_mod_version(self.cfg, mod, "legacy", "6.0.0")
        with self.assertRaises(ValueError):
            activate_version(self.cfg, mod, "legacy")

    def test_update_keeps_the_inferred_outgoing_number(self):
        self.add_mods("Base-v2_3_4.pak")
        update_mod_version(self.cfg, self.mod(), self.import_plan(), "3.0.0", "keep")
        active, outgoing = list_versions(self.cfg, self.mod())
        self.assertEqual((active.number, active.active), ("3.0.0", True))
        self.assertEqual((outgoing.number, outgoing.active), ("2.3.4", False))
