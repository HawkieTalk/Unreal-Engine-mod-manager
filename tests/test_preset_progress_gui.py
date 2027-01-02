from __future__ import annotations

from unittest import skipUnless
from unittest.mock import patch

from mod_manager.models import OperationItem, OperationResult
from mod_manager.progress import report
from tests.qt_support import qt_available
from tests.window_fixture import WindowTestCase, mod_item

if qt_available():
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets


@skipUnless(qt_available(), "PySide6 is not installed")
class PresetProgressGuiTests(WindowTestCase):
    def setUp(self):
        super().setUp()
        self.mods.extend([mod_item("effects.pak"), mod_item("interface.pak")])
        self.presets["ui"] = ["ui.pak", "effects.pak", "interface.pak"]
        self.window.show()

    def _apply(self, worker):
        with patch.object(self.window, "_choose_install_conflicts", return_value={}), patch(
            "mod_manager.ui.app.execute_preset_plan", side_effect=worker,
        ):
            self.window._toggle_selected_presets(["ui"])

    def _dialog_text(self):
        dialog = self.window.preset_progress.dialog
        return "\n".join(label.text() for label in dialog.findChildren(QtWidgets.QLabel))

    def _deliver(self, stage, name="", **fields):
        report(stage, name, **fields)
        self.window.runner.poll()

    def test_close_keeps_working_and_keyboard_restores_current_progress(self):
        progress = self.window.preset_progress
        first = OperationItem("ui.pak", "installed", True, "")
        second = OperationItem("effects.pak", "skipped", True, "")
        third = OperationItem("interface.pak", "installed", False, "Synthetic failure")
        checks = []

        def work(_plan, *, decisions, should_cancel):
            self._deliver("preset_execution_validated")
            self._deliver("toggling_presets", preset_name="ui", preset_state="started")
            self._deliver("progress_installing", first.name, item_action="install", item_state="started")
            dialog = progress.dialog
            checks.append(("Installing ui.pak (1 of 3)" in self._dialog_text(), True))
            dialog.close()
            checks.extend(((dialog.isVisible(), False), (progress.strip.isVisible(), True), (should_cancel(), False)))
            self._deliver("progress_installing", first.name, item_action="install", item_state="finished", item_result=first)
            self._deliver("progress_installing", second.name, item_action="install", item_state="started")
            point = QtCore.QPointF(progress.strip.rect().center())
            QtWidgets.QApplication.sendEvent(progress.strip, QtGui.QEnterEvent(point, point, point))
            self.qt_app.processEvents()
            self.qt_app.processEvents()
            checks.append((self.window.main_status.rect().contains(progress.strip.geometry()), True))
            checks.append((progress.strip.label.isVisible(), True))
            checks.append(("Remaining: 2" in progress.strip.accessibleDescription(), True))
            QtTest.QTest.keyClick(progress.strip, QtCore.Qt.Key.Key_Space)
            checks.extend(((progress.dialog is dialog, True), (dialog.isVisible(), True), (progress.strip.isVisible(), False)))
            checks.append(("Installing effects.pak (2 of 3)" in self._dialog_text(), True))
            checks.append(("Installed: 1 · Remaining: 2" in self._dialog_text(), True))
            self._deliver("progress_installing", second.name, item_action="install", item_state="finished", item_result=second)
            self._deliver("progress_installing", third.name, item_action="install", item_state="started")
            self._deliver("progress_installing", third.name, item_action="install", item_state="finished", item_result=third)
            return OperationResult((first, second, third))

        self._apply(work)
        self.assertTrue(checks)
        for index, (actual, expected) in enumerate(checks):
            self.assertEqual(actual, expected, f"Preset progress transition check {index}")
        self.assertIn("Installed: 1 · Remaining: 0", self._dialog_text())
        self.assertIn("Skipped: 1", self._dialog_text())
        self.assertIn("Failed: 1", self._dialog_text())
        self.assertIn("Completed with issues", self._dialog_text())
        self.assertFalse(progress.dialog.isVisible())
        self.assertTrue(progress.strip.isVisible())
        self.assertIn("Completed with issues", progress.strip.accessibleDescription())

    def test_cancel_automatically_collapses_and_leaves_the_same_result_available(self):
        progress = self.window.preset_progress
        installed = OperationItem("ui.pak", "installed", True, "")
        stop_status = []
        dialogs = []

        def work(_plan, *, decisions, should_cancel):
            dialogs.append(progress.dialog)
            self._deliver("preset_execution_validated")
            self._deliver("toggling_presets", preset_name="ui", preset_state="started")
            self._deliver("progress_installing", installed.name, item_action="install", item_state="started")
            cancel = next(button for button in progress.dialog.findChildren(QtWidgets.QPushButton)
                          if button.text() == "Cancel")
            cancel.click()
            stop_status.append(should_cancel())
            self._deliver("progress_installing", installed.name, item_action="install",
                          item_state="finished", item_result=installed)
            return OperationResult((installed,), cancelled=should_cancel())

        self._apply(work)
        self.assertEqual(stop_status, [True])
        self.assertTrue(progress.strip.isVisible())
        self.assertFalse(progress.dialog.isVisible())
        QtTest.QTest.keyClick(progress.strip, QtCore.Qt.Key.Key_Space)
        self.assertIs(progress.dialog, dialogs[0])
        self.assertTrue(progress.dialog.isVisible())
        self.assertIn("Cancelled", self._dialog_text())
        self.assertIn("Installed: 1 · Remaining: 2", self._dialog_text())
        progress.dialog.close()
        self.assertIsNone(progress.dialog)
        self.assertFalse(progress.strip.isVisible())

    def test_worker_error_finishes_dialog_and_preserves_error_history(self):
        def work(_plan, *, decisions, should_cancel):
            self._deliver("preset_execution_validated")
            raise OSError("Synthetic preset error")

        self._apply(work)
        progress = self.window.preset_progress
        self.assertFalse(progress.dialog.isVisible())
        self.assertTrue(progress.strip.isVisible())
        self.assertIn("Failed", progress.strip.accessibleDescription())
        progress.strip.click()
        self.assertTrue(progress.dialog.isVisible())
        self.assertIn("Failed", self._dialog_text())
        self.assertIn("Synthetic preset error", self._dialog_text())
        self.assertEqual(self.window.errors.model.rowCount(), 1)
        self.assertFalse(self.window.preset_progress.active)

    def test_success_automatically_collapses_and_restores_completed_result(self):
        item = OperationItem("ui.pak", "installed", True, "")
        progress = self.window.preset_progress
        dialogs = []

        def work(_plan, *, decisions, should_cancel):
            dialogs.append(progress.dialog)
            self._deliver("preset_execution_validated")
            return OperationResult((item,))

        self._apply(work)
        self.assertFalse(dialogs[0].isVisible())
        self.assertTrue(progress.strip.isVisible())
        progress.strip.click()
        self.assertIs(progress.dialog, dialogs[0])
        self.assertTrue(progress.dialog.isVisible())
        self.assertFalse(progress.strip.isVisible())
        self.assertEqual(progress.dialog.summary.text(), "Completed")
        self.assertFalse(progress.dialog.close_button.isHidden())
