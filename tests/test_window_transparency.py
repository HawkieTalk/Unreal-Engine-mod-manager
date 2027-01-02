from __future__ import annotations

import unittest
from copy import deepcopy
from threading import Event
from unittest.mock import patch

from mod_manager.preset_plan import PresetPlan
from mod_manager.settings_schema import BACKGROUND_TRANSPARENCY
from tests.qt_support import dispose, qt_available
from tests.window_fixture import WindowTestCase

if qt_available():
    from PySide6 import QtCore, QtGui

    from mod_manager.ui.app import ModManagerGui


@unittest.skipUnless(qt_available(), "PySide6 is not installed")
class WindowTransparencyTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.use_inline_runner()
        self.window._open_settings_page()
        self.window.show()

    def _reopen(self, config: dict) -> None:
        dispose(self.window)
        with patch("mod_manager.ui.app.load_config", return_value=deepcopy(config)):
            self.window = ModManagerGui()
        self.use_inline_runner()
        self.window._open_settings_page()
        self.window.show()
        self.qt_app.processEvents()

    def _save(self, transparency: int) -> None:
        self.window.settings.fields[BACKGROUND_TRANSPARENCY].setValue(transparency)
        with patch("mod_manager.storage.save_config") as save:
            self.window.settings.toolbar.buttons["save_settings"].click()
        saved, = save.call_args.args
        self.assertEqual(saved[BACKGROUND_TRANSPARENCY], transparency)

    def _sidebar_background(self) -> QtGui.QColor:
        self.qt_app.processEvents()
        sidebar = self.window.workspace.sidebar
        point = sidebar.rect().bottomLeft() + QtCore.QPoint(4, -4)
        return self._pixel_color(sidebar.mapTo(self.window, point))

    def _pixel_color(self, point: QtCore.QPoint) -> QtGui.QColor:
        pixmap = self.window.grab()
        return pixmap.toImage().pixelColor(point * pixmap.devicePixelRatio())

    def test_save_changes_background_in_the_same_standard_window(self):
        settings = self.window.settings
        field = settings.fields[BACKGROUND_TRANSPARENCY]
        self.assertEqual((field.minimum(), field.maximum(), field.singleStep(), field.suffix()), (0, 100, 1, "%"))
        opaque = self._sidebar_background()
        self.assertEqual(opaque.alpha(), 255)
        window_id = self.window.winId()
        geometry = self.window.geometry()
        settings_page = self.window.workspace.stack.currentWidget()
        field.setValue(50)
        self.assertEqual(settings.draft_status.text(), "Unsaved changes")
        self.assertEqual(self._sidebar_background(), opaque)
        settings.reset()
        self.assertEqual(field.value(), 0)

        for transparency, alpha in ((50, 128), (100, 1), (0, 255), (100, 1)):
            with self.subTest(transparency=transparency):
                self._save(transparency)
                self.assertEqual(self._sidebar_background().alpha(), alpha)
                if transparency == 0:
                    self.assertEqual(self._sidebar_background(), opaque)
                self.assertTrue(settings.transparency_notice.isHidden())
                self.assertEqual(settings.draft_status.text(), "All changes saved")
                self.assertIsNone(self.window.menuWidget())
                self.assertFalse(self.window.windowFlags() & QtCore.Qt.FramelessWindowHint)
                self.assertTrue(self.window.statusBar().isSizeGripEnabled())
                self.assertEqual(self.window.winId(), window_id)
                self.assertEqual(self.window.geometry(), geometry)
                self.assertIs(self.window.workspace.stack.currentWidget(), settings_page)
                save_button = settings.toolbar.buttons["save_settings"]
                point = save_button.mapTo(self.window, save_button.rect().center())
                self.assertEqual(self._pixel_color(point).alpha(), 255)

        self.window._navigate("library")
        self.qt_app.processEvents()
        viewport = self.window.mods_table.viewport()
        point = QtCore.QPoint(viewport.width() // 2, viewport.height() - 5)
        self.assertEqual(self._pixel_color(viewport.mapTo(self.window, point)).alpha(), 1)
        self.window._open_settings_page()
        self._save(0)
        self.assertEqual(self._sidebar_background(), opaque)

    def test_saved_transparency_is_applied_when_opening_the_standard_window(self):
        self._reopen({**self.cfg, BACKGROUND_TRANSPARENCY: 50})
        self.assertEqual(self.window.settings.fields[BACKGROUND_TRANSPARENCY].value(), 50)
        self.assertEqual(self._sidebar_background().alpha(), 128)
        self.assertIsNone(self.window.menuWidget())
        self.assertFalse(self.window.windowFlags() & QtCore.Qt.FramelessWindowHint)

    def test_preset_progress_reuses_the_saved_background_with_opaque_controls(self):
        self._save(50)
        progress = self.window.preset_progress
        progress.start(PresetPlan((), (), ()), Event())
        dialog = progress.dialog

        def alpha_at(widget, point):
            self.qt_app.processEvents()
            pixmap = dialog.grab()
            return pixmap.toImage().pixelColor(widget.mapTo(dialog, point) * pixmap.devicePixelRatio()).alpha()

        corner = QtCore.QPoint(4, 4)
        button = dialog.hide_button
        viewport = dialog.scroll.viewport()
        frame = dialog.winId()
        for transparency, alpha in ((50, 128), (100, 1), (0, 255)):
            with self.subTest(transparency=transparency):
                self._save(transparency)
                self.assertEqual(alpha_at(dialog, corner), alpha)
                viewport_corner = viewport.rect().topRight() + QtCore.QPoint(-4, 4)
                self.assertEqual(alpha_at(viewport, viewport_corner), alpha)
                self.assertEqual(alpha_at(button, button.rect().center()), 255)
                self.assertEqual(dialog.winId(), frame)
                self.assertFalse(dialog.windowFlags() & QtCore.Qt.FramelessWindowHint)
        progress.finish()
        self.assertFalse(dialog.isVisible())
        self._save(50)
        progress.strip.click()
        self.assertIs(progress.dialog, dialog)
        self.assertEqual(alpha_at(dialog, corner), 128)
        self.assertEqual(dialog.windowOpacity(), 1.0)

    def test_legacy_and_invalid_config_open_with_the_standard_frame(self):
        for stored in (None, -1, 101, "broken", True):
            with self.subTest(stored=stored):
                config = deepcopy(self.cfg)
                if stored is None:
                    config.pop(BACKGROUND_TRANSPARENCY, None)
                else:
                    config[BACKGROUND_TRANSPARENCY] = stored
                self._reopen(config)
                self.assertIsNone(self.window.menuWidget())
                self.assertEqual(self.window.settings.fields[BACKGROUND_TRANSPARENCY].value(), 0)
                self.assertEqual(self._sidebar_background().alpha(), 255)

    def test_unavailable_composition_keeps_an_opaque_background_and_the_saved_value(self):
        opaque = self._sidebar_background()
        with patch("mod_manager.ui.widgets.window_background.WindowBackground._set_composition", return_value=False):
            self._save(50)
        self.assertEqual(self.window.settings.fields[BACKGROUND_TRANSPARENCY].value(), 50)
        self.assertFalse(self.window.settings.transparency_notice.isHidden())
        self.assertEqual(self._sidebar_background(), opaque)
        self._save(0)
        self.assertTrue(self.window.settings.transparency_notice.isHidden())
