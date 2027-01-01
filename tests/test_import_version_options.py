from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets

from mod_manager import storage
from mod_manager.imports import PlannedMod, publish_plan, regular_import_plans
from mod_manager.models import ModFile
from mod_manager.custom_mod_settings import ModInstallSettings
from mod_manager.mods import discover_mods
from mod_manager.ui.dialogs.import_version_options import ImportVersionOptionsDialog
from mod_manager.ui.controllers.import_options import choose_import_plans
from mod_manager.versions import list_versions, version_snapshot
from tests.cli_support import CliEnvironment
from tests.qt_support import dispose, qt_app
from tests.window_fixture import mod_item


def test_version_dialog_searches_all_target_fields_and_preserves_each_import_choice(tmp_path):
    qt_app()
    target = mod_item("legacy.pak")
    target.src = tmp_path / "Nested collection" / "legacy.pak"
    target.custom_settings = ModInstallSettings(mode="custom", display_name="Custom display title")
    target.files = (
        ModFile(target.src, target.dest, False),
        ModFile(target.src.with_name("different.utoc"), target.dest.with_suffix(".utoc"), False),
    )
    plans = [
        PlannedMod(name, (
            (tmp_path / name, Path(name)),
            (tmp_path / Path(name).with_suffix(".utoc"), Path(name).with_suffix(".utoc")),
        ), False, version="1.0.0")
        for name in ("incoming.pak", "second.pak")
    ]
    dialog = ImportVersionOptionsDialog(None, {"mods_source_dir": str(tmp_path)}, plans, [mod_item("unrelated.pak"), target])
    try:
        options = dialog.options
        assert options.action.currentData() == "new"
        assert options.number.text() == "1.0.0"
        options.action.setCurrentIndex(options.action.findData("keep"))
        dialog.accept()
        assert dialog.result() != QtWidgets.QDialog.Accepted
        for query in ("CuStoM display", "different.utoc", "Nested collection"):
            options.search.setText(query)
            assert options.proxy.rowCount() == 1
        options.target_view.setCurrentIndex(options.proxy.index(0, 0))
        assert options.number.text() == "1.0.1"
        options.number.setText("1.0.0")
        dialog.accept()
        assert dialog.result() != QtWidgets.QDialog.Accepted
        options.number.setText("1.2.3")
        options.incoming.setCurrentIndex(1)
        assert options.action.currentData() == "new"
        assert options.number.text() == "1.0.0"
        options.incoming.setCurrentIndex(0)
        assert options.action.currentData() == "keep"
        assert options.number.text() == "1.2.3"
        dialog.accept()
        assert dialog.result() == QtWidgets.QDialog.Accepted
        assert [(plan.target, plan.version_mode, plan.version) for plan in dialog.plans] == [
            (target, "keep", "1.2.3"), (None, "new", "1.0.0"),
        ]
        assert dialog.plans[0].reviewed_destinations == (target.src, target.files[1].src)
    finally:
        dispose(dialog)


def test_import_plan_suggestion_seeds_new_version_field(tmp_path, monkeypatch):
    from mod_manager.ui.controllers import import_options

    incoming = tmp_path / "Incoming v2.4.1.pak"
    incoming.write_bytes(b"payload")
    plan = PlannedMod(
        incoming.name, ((incoming, Path(incoming.name)),), False, suggested_version="2.4.1",
    )
    monkeypatch.setattr(import_options.prompts, "choose_import_versions", lambda _parent, _cfg, plans, _targets: plans)
    chosen, = choose_import_plans(None, {"mods_source_dir": str(tmp_path)}, [plan], [])
    assert chosen.version == "2.4.1"
    assert chosen.suggested_version == "2.4.1"
    assert chosen.name.endswith("(1).pak")


def test_version_suggestion_seeds_selected_update_and_keeps_mode_drafts(tmp_path):
    qt_app()
    target = mod_item("existing.pak")
    incoming = tmp_path / "Plugin v2.4.1.pak"
    plan = PlannedMod(
        incoming.name, ((incoming, Path(incoming.name)),), False, version="2.4.1", suggested_version="2.4.1",
    )
    dialog = ImportVersionOptionsDialog(None, {"mods_source_dir": str(tmp_path)}, [plan], [target])
    try:
        options = dialog.options
        assert options.number.text() == "2.4.1"
        options.action.setCurrentIndex(options.action.findData("keep"))
        options.target_view.setCurrentIndex(options.proxy.index(0, 0))
        assert options.number.text() == "2.4.1"
        options.number.setText("4.5.6")
        options.action.setCurrentIndex(options.action.findData("new"))
        assert options.number.text() == "2.4.1"
        options.action.setCurrentIndex(options.action.findData("keep"))
        assert options.number.text() == "4.5.6"
        assert options.plans[0].target is target
    finally:
        dispose(dialog)


class VersionImportTests(CliEnvironment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.cfg = storage.load_config()
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()

    def test_inferred_import_version_is_published_to_catalog(self):
        source = self.incoming / "Plugin v2.4.1.pak"
        source.write_bytes(b"versioned payload")
        plan, = regular_import_plans(self.cfg, [source])
        self.assertEqual(plan.suggested_version, "2.4.1")
        with patch("mod_manager.ui.controllers.import_options.prompts.choose_import_versions",
                   side_effect=lambda _parent, _cfg, plans, _targets: plans):
            chosen, = choose_import_plans(None, self.cfg, [plan], [])
        imported, message = publish_plan(self.cfg, chosen)
        self.assertTrue(imported, message)
        mod, = discover_mods(self.cfg)
        self.assertIsNotNone(version_snapshot(self.cfg, mod))
        self.assertEqual([version.number for version in list_versions(self.cfg, mod)], ["2.4.1"])
