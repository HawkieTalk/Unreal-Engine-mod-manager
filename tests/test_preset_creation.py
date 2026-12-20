from __future__ import annotations

import unittest
from types import SimpleNamespace

from tests.qt_support import qt_available
from tests.window_fixture import WindowTestCase


@unittest.skipUnless(qt_available(), "PySide6 is not installed")
class PresetCreationTests(WindowTestCase):
    def setUp(self):
        super().setUp()
        from PySide6 import QtCore, QtTest
        from mod_manager.ui.dialogs.preset_creation import PresetCreationDialog

        self.QtCore = QtCore
        self.QtTest = QtTest
        self.PresetCreationDialog = PresetCreationDialog

    def snapshot(self):
        from mod_manager.labels import AUTOMATIC, LabelDefinition, LabelState, ResolvedLabels

        def mod(name, display, installed=False):
            return SimpleNamespace(name=name, display_name=display, installed=installed)

        state = LabelState(
            definitions={
                "Combat": LabelDefinition(),
                "Favorites": LabelDefinition(),
                "Trending": LabelDefinition(mode=AUTOMATIC, terms=["Gamma"]),
            },
            assignments={"Alpha": ["Combat", "Favorites"], "Beta": ["Combat"]},
        )
        labels = ResolvedLabels(state, ("Alpha", "Beta", "Gamma"))
        return SimpleNamespace(
            items=(mod("Alpha", "Alpha custom", True), mod("Beta", "Beta"), mod("Gamma", "Gamma"), mod("Delta", "Delta")),
            labels=labels,
            installed=frozenset({"Alpha"}),
        )

    def test_groups_preserve_identity_initial_checks_and_synchronize_overlaps(self):
        dialog = self.PresetCreationDialog(None, self.snapshot())
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.model.rowCount(), 4)
        self.assertEqual(dialog.model.item(0).text(), "Combat")
        self.assertEqual(dialog.model.item(1).text(), "Favorites")
        self.assertEqual(dialog.selected_mod_names, ("Alpha",))
        dialog.name_edit.setText("  My preset  ")
        self.assertEqual(dialog.preset_name, "My preset")
        self.assertTrue(dialog.create_button.isEnabled())
        combat_alpha = dialog.model.item(0).child(0)
        dialog.view.setCurrentIndex(combat_alpha.index())
        self.QtTest.QTest.keyClick(dialog.view, self.QtCore.Qt.Key_Space)
        self.assertEqual(dialog.selected_mod_names, ())
        self.assertFalse(dialog.create_button.isEnabled())
        favorites_alpha = dialog.model.item(1).child(0)
        self.assertEqual(favorites_alpha.checkState(), self.QtCore.Qt.Unchecked)

    def test_unlabeled_group_is_last_and_name_or_selection_is_required(self):
        dialog = self.PresetCreationDialog(None, self.snapshot())
        self.addCleanup(dialog.deleteLater)
        from mod_manager.i18n import t

        self.assertEqual(dialog.model.item(3).text(), t("unlabeled_mods"))
        self.assertFalse(dialog.create_button.isEnabled())
        dialog.name_edit.setText("Preset")
        self.assertTrue(dialog.create_button.isEnabled())
