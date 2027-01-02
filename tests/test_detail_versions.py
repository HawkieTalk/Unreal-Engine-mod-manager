from __future__ import annotations

import unittest

from mod_manager.i18n import t
from mod_manager.ui.theme import colors, tokens
from mod_manager.ui.theme.stylesheet import build_stylesheet
from tests.qt_support import dispose, qt_app, qt_available

if qt_available():
    from PySide6 import QtCore, QtTest, QtWidgets

    from mod_manager.ui.widgets.detail_versions import DetailVersionsWidget


@unittest.skipUnless(qt_available(), "PySide6 is not installed")
class DetailVersionsWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        self.calls = {"activate": [], "edit": [], "trash": [], "status": []}
        self.versions = [
            {"id": "legacy", "number": "1.0.0", "status": "issues", "active": True},
            {"id": "next", "number": "2.1.0", "status": "issues", "active": False},
        ]
        self.widget = DetailVersionsWidget(
            self.versions,
            "legacy",
            lambda version_id: self.calls["activate"].append(version_id),
            lambda version_id: self.calls["edit"].append(version_id),
            lambda version_id: self.calls["trash"].append(version_id),
            lambda status: self.calls["status"].append(status),
        )
        self.addCleanup(dispose, self.widget)

    def open_menu(self):
        self.widget.show()
        self.app.processEvents()
        QtTest.QTest.mouseClick(self.widget.version_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        menu = self.widget.version_menu
        self.assertTrue(menu.isVisible())
        return menu

    def test_dropdown_identifies_current_version_without_expanding_details(self):
        self.widget.show()
        self.app.processEvents()
        before = self.widget.sizeHint()
        menu = self.open_menu()
        versions = {action.data(): action for action in menu.actions() if action.data()}
        self.assertEqual({key: action.text() for key, action in versions.items()},
                         {"legacy": "v1.0.0", "next": "v2.1.0"})
        self.assertTrue(versions["legacy"].isChecked())
        self.assertFalse(versions["next"].isChecked())
        self.assertEqual(self.widget.sizeHint(), before)
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.calls["activate"], [])

    def test_keyboard_activates_the_chosen_version(self):
        self.widget.show()
        self.widget.version_button.setFocus()
        QtTest.QTest.keyClick(self.widget.version_button, QtCore.Qt.Key_Space)
        menu = self.widget.version_menu
        self.assertTrue(menu.isVisible())
        menu.setActiveAction(next(action for action in menu.actions() if action.data() == "next"))
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_Return)
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.calls["activate"], ["next"])

    def test_click_outside_dismisses_dropdown_without_activating(self):
        menu = self.open_menu()
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=QtCore.QPoint(-1, -1))
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.calls["activate"], [])

    def test_hiding_details_closes_the_dropdown(self):
        menu = self.open_menu()
        self.widget.hide()
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.calls["activate"], [])

    def test_manage_menu_edits_and_trashes_only_an_inactive_version(self):
        menu = self.open_menu()
        management = next(action.menu() for action in menu.actions() if action.menu())
        self.assertEqual([action.text() for action in management.actions()], ["v2.1.0"])
        commands = {action.text(): action for action in management.actions()[0].menu().actions()}
        commands[t("version_number_help")].trigger()
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.calls["edit"], ["next"])
        self.open_menu()
        commands[t("version_trash")].trigger()
        self.assertFalse(menu.isVisible())
        self.assertEqual(self.calls["trash"], ["next"])
        self.assertEqual(self.calls["activate"], [])

    def test_version_button_stays_compact_in_a_wide_panel(self):
        self.widget.show()
        width = 2 * tokens.DETAIL_PANEL_MIN_WIDTH
        self.widget.resize(width, self.widget.sizeHint().height())
        self.app.processEvents()
        button = self.widget.version_button
        compact_width = button.width()
        self.assertEqual(button.text(), "v1.0.0")
        self.assertLess(compact_width, width // 2)
        self.widget.resize(2 * width, self.widget.height())
        self.app.processEvents()
        self.assertEqual(button.width(), compact_width)
        edit = self.widget.edit_button
        self.assertTrue(button.geometry().contains(edit.geometry()))
        self.assertEqual(edit.geometry().right(), button.geometry().right())
        self.assertEqual(self.widget.status.x(), button.mapTo(self.widget, QtCore.QPoint()).x()
                         + button.width() + tokens.SPACE_SM)

    def test_version_edit_overlay_reveals_without_moving_the_controls(self):
        self.widget.show()
        button, edit, status = self.widget.version_button, self.widget.edit_button, self.widget.status
        status.setFocus()
        edit_center = edit.mapTo(self.widget, edit.rect().center())
        QtTest.QTest.mouseMove(self.widget, status.geometry().center())
        self.app.processEvents()
        self.assertIs(self.widget.childAt(edit_center), button)
        before = [control.geometry() for control in (button, edit, status)]
        QtTest.QTest.mouseMove(self.widget, button.mapTo(self.widget, button.rect().center()))
        self.app.processEvents()
        self.assertIs(self.widget.childAt(edit_center), edit)
        self.assertEqual([control.geometry() for control in (button, edit, status)], before)
        QtTest.QTest.mouseClick(edit, QtCore.Qt.LeftButton)
        self.assertEqual(self.calls["edit"], ["legacy"])
        self.assertFalse(self.widget.version_menu.isVisible())

    def test_status_selector_preserves_current_status_and_emits_clear(self):
        status = self.widget.status
        self.assertEqual(status.currentData(), "issues")
        self.assertEqual(status.width(), tokens.ICON_BUTTON_SIZE)
        self.assertEqual(status.accessibleName(), t("version_status"))
        self.assertIn(t("version_status_issues"), status.toolTip())
        labels = [t(key) for key in ("version_status_clear", "version_status_works",
                                     "version_status_issues", "version_status_crashes")]
        self.assertEqual([status.itemText(index) for index in range(status.count())], labels)
        for index in range(status.count()):
            self.assertFalse(status.itemIcon(index).isNull())
        self.widget.show()
        status.setFocus()
        QtTest.QTest.keyClick(status, QtCore.Qt.Key_F4)
        self.assertTrue(status.view().isVisible())
        QtTest.QTest.keyClick(status.view(), QtCore.Qt.Key_Home)
        QtTest.QTest.keyClick(status.view(), QtCore.Qt.Key_Return)
        self.assertFalse(status.view().isVisible())
        self.assertIn(t("version_status_clear"), status.toolTip())
        self.assertEqual(self.calls["status"], [""])

    def test_status_popup_highlight_has_matching_horizontal_insets(self):
        theme = colors.build_palette("dark")
        self.widget.setStyleSheet(build_stylesheet(theme))
        self.widget.show()
        status = self.widget.status
        status.showPopup()
        self.app.processEvents()
        view = status.view()
        self.assertTrue(view.isVisible())
        viewport = view.viewport()
        row = view.visualRect(view.currentIndex())
        image = viewport.grab().toImage()
        scale = image.devicePixelRatio()
        y = int((row.top() + 1) * scale)
        background = image.pixelColor(0, y)
        selected = [x for x in range(image.width()) if image.pixelColor(x, y) != background]
        self.assertTrue(selected)
        self.assertEqual(selected[0], int(tokens.SPACE_SM * scale))
        self.assertLessEqual(abs(selected[0] - (image.width() - selected[-1] - 1)), 1,
                             (row, image.width(), selected[0], selected[-1]))
        status.hidePopup()

    def test_single_version_cannot_open_a_menu_but_can_be_edited(self):
        widget = DetailVersionsWidget(
            self.versions[:1], "legacy", self.calls["activate"].append, self.calls["edit"].append,
            self.calls["trash"].append, self.calls["status"].append,
        )
        self.addCleanup(dispose, widget)
        self.assertEqual(widget.version_button.text(), "v1.0.0")
        self.assertFalse(widget.version_button.isEnabled())
        self.assertIsNone(widget.version_menu)
        widget.version_button.click()
        self.assertEqual(self.calls["activate"], [])
        widget.show()
        widget.status.setFocus()
        self.app.processEvents()
        edit = widget.edit_button
        self.assertTrue(edit.isEnabled())
        QtTest.QTest.keyClick(widget.status, QtCore.Qt.Key_Backtab)
        self.assertTrue(edit.hasFocus())
        self.assertIs(widget.childAt(edit.mapTo(widget, edit.rect().center())), edit)
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Space)
        self.assertEqual(self.calls["edit"], ["legacy"])
        self.assertTrue(widget.status.isEnabled())

    def test_long_version_elides_in_a_narrow_panel_and_fits_when_widened(self):
        number = "10000000000000000000.10000000000000000000.10000000000000000000"
        versions = [{**self.versions[0], "number": number}, self.versions[1]]
        widget = DetailVersionsWidget(versions, "legacy", lambda _version_id: None, lambda _version_id: None,
                                      lambda _version_id: None, lambda _status: None)
        self.addCleanup(dispose, widget)
        widget.setStyleSheet(build_stylesheet(colors.build_palette("light")))
        font = widget.font()
        font.setPointSize(20)
        widget.setFont(font)
        widget.resize(tokens.DETAIL_PANEL_MIN_WIDTH - 2 * tokens.DETAIL_MARGIN, widget.sizeHint().height())
        widget.show()
        self.app.processEvents()
        active = widget.version_button
        full_label = "v" + number
        self.assertIn(full_label, active.accessibleName())
        self.assertIn(full_label, active.toolTip())
        self.assertIn("…", active.text(), active.geometry())
        edit = widget.edit_button
        for control in (active, edit, widget.status):
            bounds = QtCore.QRect(control.mapTo(widget, QtCore.QPoint()), control.size())
            self.assertTrue(widget.rect().contains(bounds), bounds)
        style_option = QtWidgets.QStyleOptionButton()
        active.initStyleOption(style_option)
        content = active.style().subElementRect(QtWidgets.QStyle.SE_PushButtonContents, style_option, active)
        self.assertLess(content.right(), edit.x())
        wide_width = active.fontMetrics().horizontalAdvance(full_label) + 2 * tokens.DETAIL_PANEL_MIN_WIDTH
        widget.resize(wide_width, widget.height())
        self.app.processEvents()
        self.assertEqual(active.text(), full_label)
