from __future__ import annotations

import unittest

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from mod_manager.ui.widgets.operation_progress import OperationProgressDialog, OperationProgressStrip, ProgressStep
from tests.qt_support import dispose, qt_app


class OperationProgressWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def dialog(self):
        dialog = OperationProgressDialog(None, "Applying presets", cancel_text="Cancel",
                                         hide_text="Keep running", close_text="Close")
        self.addCleanup(dispose, dialog)
        return dialog

    def _geometry_dialog(self):
        self.addCleanup(self.app.setFont, self.app.font())
        self.app.setFont(QtGui.QFont("Segoe UI", 10))
        return self.dialog()

    def _wait_for_layout(self, predicate):
        deadline = QtCore.QDeadlineTimer(1000)
        while not predicate() and not deadline.hasExpired():
            QtTest.QTest.qWait(10)
        return predicate()

    def test_steps_are_immutable_and_validate_state_and_counts(self):
        step = ProgressStep("Install item", "current", "Preparing", 1, 3)
        self.assertEqual(step.state, "current")
        with self.assertRaises((AttributeError, TypeError)):
            step.state = "completed"
        for kwargs in ({"state": "unknown"}, {"completed": -1}, {"completed": 4, "total": 3}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ProgressStep("Install item", **kwargs)

    def test_dialog_displays_steps_progress_and_cancel_availability(self):
        dialog = self.dialog()
        dialog.set_steps((ProgressStep("Preset A", "completed"),
                          ProgressStep("Mod B", "current", "Installing", 2, 5)))
        dialog.set_summary("Installing 2 of 5 mods")
        dialog.set_cancel_available(True)
        self.assertEqual(dialog.steps[1].completed, 2)
        self.assertEqual(dialog.rows_layout.count(), 3)
        self.assertFalse(dialog.cancel_button.isHidden())
        self.assertFalse(dialog.hide_button.isHidden())
        self.assertTrue(dialog.close_button.isHidden())
        self.assertEqual(dialog.summary.text(), "Installing 2 of 5 mods")
        row = dialog._rows[1]
        dialog.set_steps((ProgressStep("Preset A", "completed"),
                          ProgressStep("<b>Mod B</b>", "running", "<i>Preparing</i>")))
        self.assertIs(dialog._rows[1], row)
        self.assertEqual(row.title.text(), "<b>Mod B</b>")
        self.assertEqual(row.title.textFormat(), QtCore.Qt.TextFormat.PlainText)
        self.assertEqual(row.detail.textFormat(), QtCore.Qt.TextFormat.PlainText)

    def test_active_close_collapses_and_terminal_escape_dismisses(self):
        dialog = self.dialog()
        collapsed = QtTest.QSignalSpy(dialog.collapseRequested)
        dismissed = QtTest.QSignalSpy(dialog.dismissed)
        dialog.show()
        self.app.processEvents()
        dialog.close()
        self.assertEqual(collapsed.count(), 1)
        self.assertEqual(dismissed.count(), 0)
        self.assertFalse(dialog.isVisible())
        dialog.set_active(False)
        dialog.show()
        self.app.processEvents()
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
        self.assertEqual(dismissed.count(), 1)
        self.assertFalse(dialog.isVisible())

    def test_cancel_and_hide_buttons_emit_owner_signals(self):
        dialog = self.dialog()
        canceled = QtTest.QSignalSpy(dialog.cancelRequested)
        collapsed = QtTest.QSignalSpy(dialog.collapseRequested)
        dialog.set_cancel_available(True)
        dialog.cancel_button.click()
        dialog.hide_button.click()
        self.assertEqual(canceled.count(), 1)
        self.assertEqual(collapsed.count(), 1)

    def test_native_minimize_requests_collapse_without_cancelling(self):
        dialog = self.dialog()
        collapsed = QtTest.QSignalSpy(dialog.collapseRequested)
        cancelled = QtTest.QSignalSpy(dialog.cancelRequested)
        dialog.show()
        self.app.processEvents()
        dialog.showMinimized()
        self.app.processEvents()
        self.assertEqual(collapsed.count(), 1)
        self.assertEqual(cancelled.count(), 0)

    def test_dialog_grows_for_wrapping_and_scrolls_only_when_out_of_room(self):
        dialog = self._geometry_dialog()
        step = ProgressStep("Install item", "running", "Preparing files")
        dialog.set_steps((step,))
        dialog.show()
        self.app.processEvents()
        scrollbar = dialog.scroll.verticalScrollBar()
        self.assertFalse(scrollbar.isVisible())
        self.assertEqual(scrollbar.maximum(), 0)
        compact = dialog.size()

        detail = "A longer description of the current item and its install destination. " * 6
        dialog.set_steps((ProgressStep(step.title, step.state, detail),))
        self.assertTrue(self._wait_for_layout(
            lambda: dialog.height() > compact.height()
            and not scrollbar.isVisible()
            and scrollbar.maximum() == 0
            and dialog.content.height() <= dialog.scroll.viewport().height(),
        ))
        wrapped = dialog.height()
        self.assertEqual(dialog.width(), compact.width())
        self.assertGreater(wrapped, compact.height())
        self.assertFalse(dialog.scroll.verticalScrollBar().isVisible())

        dialog.set_summary("Details from the operation summary. " * 400)
        self.assertTrue(self._wait_for_layout(lambda: dialog.height() > wrapped and scrollbar.isVisible()))
        self.assertGreater(dialog.height(), wrapped)
        self.assertTrue(dialog.scroll.verticalScrollBar().isVisible())
        self.assertGreater(scrollbar.maximum(), 0)
        self.assertFalse(dialog.scroll.horizontalScrollBar().isVisible())
        self.assertTrue(dialog.screen().availableGeometry().contains(dialog.frameGeometry()))
        self.assertTrue(dialog.rect().contains(dialog.hide_button.geometry()))

        dialog.set_summary("")
        dialog.set_steps((step,))
        self.assertTrue(self._wait_for_layout(
            lambda: dialog.size() == compact and not scrollbar.isVisible() and scrollbar.maximum() == 0,
        ))
        self.assertEqual(dialog.size(), compact)
        self.assertFalse(dialog.scroll.verticalScrollBar().isVisible())

    def test_larger_font_refits_a_visible_dialog(self):
        dialog = self._geometry_dialog()
        dialog.set_steps((ProgressStep("Apply presets", "running", "Install and remove mods"),))
        dialog.show()
        self.app.processEvents()
        height = dialog.height()
        font = self.app.font()
        font.setPointSize(24)
        self.app.setFont(font)
        self.app.setStyleSheet(self.app.styleSheet())
        self.assertTrue(self._wait_for_layout(
            lambda: dialog.height() > height and not dialog.scroll.verticalScrollBar().isVisible(),
        ))
        self.assertGreater(dialog.height(), height)
        self.assertFalse(dialog.scroll.verticalScrollBar().isVisible())

    def test_strip_exposes_progress_and_restores_with_mouse_or_keyboard(self):
        strip = OperationProgressStrip()
        self.addCleanup(dispose, strip)
        restored = QtTest.QSignalSpy(strip.restoreRequested)
        strip.set_progress("Installing presets", 3, 7, accessible_name="Restore operation details")
        self.assertEqual(strip.bar.maximum(), 7)
        self.assertEqual(strip.bar.value(), 3)
        self.assertEqual(strip.accessibleName(), "Restore operation details")
        self.assertIn("3 / 7", strip.accessibleDescription())
        strip.show()
        strip.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(strip, QtCore.Qt.Key.Key_Return)
        self.assertEqual(restored.count(), 1)
        QtTest.QTest.mouseClick(strip, QtCore.Qt.MouseButton.LeftButton)
        self.assertEqual(restored.count(), 2)

    def test_strip_without_total_uses_busy_progress(self):
        strip = OperationProgressStrip()
        self.addCleanup(dispose, strip)
        strip.set_progress("Preparing files")
        self.assertEqual(strip.bar.minimum(), 0)
        self.assertEqual(strip.bar.maximum(), 0)
        self.assertEqual(strip.accessibleName(), "Preparing files")

    def test_motion_disabled_uses_static_indeterminate_bars(self):
        dialog = self.dialog()
        dialog.set_steps((ProgressStep("Current step", "running"),))
        dialog.set_motion_enabled(False)
        self.assertEqual(dialog._rows[0].progress.maximum(), 1)
        self.assertEqual(dialog._rows[0].progress.value(), 0)
        strip = OperationProgressStrip()
        self.addCleanup(dispose, strip)
        strip.set_progress("Preparing files")
        strip.set_motion_enabled(False)
        self.assertEqual(strip.bar.maximum(), 1)
        self.assertEqual(strip.bar.value(), 0)


if __name__ == "__main__":
    unittest.main()
