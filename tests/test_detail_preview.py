from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import isValid

from mod_manager.artwork import write_artwork
from mod_manager.i18n import t
from mod_manager.mod_artwork import mod_image_paths
from mod_manager.settings_schema import MOD_IMAGE_INTERVAL
from mod_manager.ui.controllers.detail_carousel_controller import NANOSECONDS_PER_MILLISECOND
from mod_manager.ui.theme import tokens
from mod_manager.ui.theme.colors import blend, build_palette, button_surface, color_channels
from mod_manager.ui.theme.stylesheet import build_stylesheet
from mod_manager.ui.widgets.detail_thumbnail_gallery import DetailThumbnailButton
from mod_manager.ui.widgets.detail_view import DetailImageLabel, DetailPanel
from mod_manager.ui.widgets.image_navigation import arrow_rects
from tests.gif_fixture import GIF_BYTES
from tests.gui_background import DeferredRunner
from tests.qt_support import dispose, qt_app
from tests.window_fixture import WindowTestCase


def artwork(width: int, height: int) -> QtGui.QPixmap:
    image = QtGui.QPixmap(width, height)
    image.fill(QtGui.QColor("red"))
    painter = QtGui.QPainter(image)
    painter.fillRect(width // 2, 0, width - width // 2, height, QtGui.QColor("blue"))
    painter.end()
    return image


def settle(app) -> None:
    for _ in range(12):
        app.processEvents()


class DetailPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def panel(self, source_size=(80, 160), panel_size=(420, 800)):
        panel = DetailPanel()
        self.addCleanup(dispose, panel)
        panel.resize(*panel_size)
        panel.add_heading("Preview mod", lambda: None)
        panel.add_text_row("Status", "Not installed")
        image = DetailImageLabel(artwork(*source_size))
        panel.add_widget(image)
        panel.add_stretch()
        panel.show()
        settle(self.app)
        return panel, image

    def assert_fits(self, panel, image, source_size):
        pixmap = image.pixmap()
        self.assertFalse(pixmap.isNull())
        size = pixmap.deviceIndependentSize()
        self.assertLessEqual(size.width(), panel.available_width())
        bottom = image.mapTo(panel.viewport(), QtCore.QPoint(0, image.height())).y()
        self.assertLessEqual(bottom, panel.viewport().height() - tokens.DETAIL_MARGIN)
        if source_size[0] >= source_size[1]:
            self.assertAlmostEqual(size.height(), size.width() * source_size[1] / source_size[0], delta=1)
        else:
            self.assertAlmostEqual(size.width(), size.height() * source_size[0] / source_size[1], delta=1)
        self.assertEqual(image.alignment(), QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
        pixels = pixmap.toImage()
        self.assertEqual(pixels.pixelColor(0, 0), QtGui.QColor("red"))
        self.assertEqual(pixels.pixelColor(pixels.width() - 1, pixels.height() - 1), QtGui.QColor("blue"))

    def test_danger_button_hover_uses_red_surface_in_both_themes(self):
        for mode in ("light", "dark"):
            with self.subTest(mode=mode):
                palette = build_palette(mode)
                background, border, _foreground = button_surface(
                    palette, "danger", True, False, True, False, False,
                )
                self.assertEqual(background, color_channels(blend(palette.state_bad, palette.panel, 0.22)))
                self.assertEqual(border, color_channels(palette.state_bad))

    def test_small_images_enlarge_beyond_old_height_limit_without_cropping(self):
        for size in ((80, 160), (160, 80), (80, 80)):
            with self.subTest(size=size):
                panel, image = self.panel(size)
                self.assertGreater(image.pixmap().height(), 180)
                self.assertGreater(image.pixmap().width(), size[0])
                self.assert_fits(panel, image, size)
                panel.hide()

    def test_portrait_uses_remaining_height_and_landscape_uses_available_width(self):
        portrait, portrait_image = self.panel((400, 1600), (420, 650))
        self.assert_fits(portrait, portrait_image, (400, 1600))
        bottom = portrait_image.mapTo(portrait.viewport(), QtCore.QPoint(0, portrait_image.height())).y()
        self.assertAlmostEqual(bottom, portrait.viewport().height() - tokens.DETAIL_MARGIN, delta=1)
        landscape, landscape_image = self.panel((1600, 400))
        self.assert_fits(landscape, landscape_image, (1600, 400))
        self.assertAlmostEqual(landscape_image.pixmap().width(), landscape.available_width() - tokens.DETAIL_IMAGE_INSET, delta=1)

    def test_resize_shrinks_and_restores_preview_without_layout_oscillation(self):
        panel, image = self.panel((400, 1600), (420, 800))
        original = image.pixmap().size()
        original_pixels = image.pixmap().toImage()
        for _ in range(3):
            panel.resize(300, 400)
            settle(self.app)
            self.assertLess(image.pixmap().height(), original.height())
            self.assert_fits(panel, image, (400, 1600))
            panel.resize(420, 800)
            settle(self.app)
            self.assertEqual(image.pixmap().size(), original)
            self.assertEqual(image.pixmap().toImage(), original_pixels)
            self.assert_fits(panel, image, (400, 1600))
        geometry = (image.geometry(), panel.viewport().size(), panel.verticalScrollBar().maximum())
        settle(self.app)
        self.assertEqual((image.geometry(), panel.viewport().size(), panel.verticalScrollBar().maximum()), geometry)
        self.assertEqual(panel.verticalScrollBar().maximum(), 0)

    def test_width_changes_resize_landscape_preview(self):
        panel, image = self.panel((1600, 400), (420, 800))
        original = image.pixmap().size()
        panel.resize(300, 800)
        settle(self.app)
        self.assertLess(image.pixmap().width(), original.width())
        self.assert_fits(panel, image, (1600, 400))
        panel.resize(420, 800)
        settle(self.app)
        self.assertEqual(image.pixmap().size(), original)

    def test_wrapped_metadata_and_font_changes_reduce_available_image_height(self):
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setFont, self.app.font())
        for theme in (None, "light", "dark"):
            with self.subTest(theme=theme):
                stylesheet = build_stylesheet(build_palette(theme)) if theme else ""
                font = self.app.font()
                font.setPointSize(10)
                self.app.setFont(font)
                self.app.setStyleSheet(stylesheet)
                panel, image = self.panel((400, 1600), (420, 900))
                original = image.height()
                panel.layout.insertWidget(2, QtWidgets.QLabel("A long mod description " * 12))
                description = panel.layout.itemAt(2).widget()
                description.setWordWrap(True)
                settle(self.app)
                self.assertEqual(description.font().pointSize(), 10)
                self.assertLess(image.height(), original)
                before_font = image.height()
                font.setPointSize(16)
                self.app.setFont(font)
                self.app.setStyleSheet(stylesheet)
                settle(self.app)
                self.assertEqual(description.font().pointSize(), 16)
                self.assertLess(image.height(), before_font)
                self.assert_fits(panel, image, (400, 1600))
                self.assertGreaterEqual(description.height(), description.heightForWidth(description.width()))
                panel.hide()

    def test_long_heading_wraps_without_overlapping_preview(self):
        panel, image = self.panel((400, 1600), (300, 800))
        original = image.height()
        heading = panel.layout.itemAt(0).layout().itemAt(0).widget()
        heading.setText("Long mod name with several words " * 5)
        settle(self.app)
        self.assertLess(image.height(), original)
        self.assertGreaterEqual(heading.height(), heading.heightForWidth(heading.width()))
        self.assert_fits(panel, image, (400, 1600))

    def test_metadata_overflow_still_scrolls_and_scrolling_does_not_rescale(self):
        panel, image = self.panel((400, 1600), (300, 120))
        for index in range(12):
            panel.layout.insertWidget(index, QtWidgets.QPushButton(f"Action {index}"))
        settle(self.app)
        self.assertGreater(panel.verticalScrollBar().maximum(), 0)
        self.assertEqual(panel.image_target_size(image).height(), 1)
        size = image.pixmap().size()
        self.assertFalse(image.pixmap().isNull())
        panel.verticalScrollBar().setValue(panel.verticalScrollBar().maximum())
        settle(self.app)
        self.assertEqual(image.pixmap().size(), size)
        for button in panel.frame.findChildren(QtWidgets.QPushButton):
            self.assertGreaterEqual(button.height(), button.minimumSizeHint().height())
        panel.resize(420, 1000)
        settle(self.app)
        self.assertGreater(image.height(), 180)
        self.assert_fits(panel, image, (400, 1600))

    def test_one_pixel_target_does_not_fall_back_to_source_height(self):
        image = DetailImageLabel(artwork(80, 160))
        self.addCleanup(dispose, image)
        image.update_scaled_pixmap(QtCore.QSize(300, 1))
        self.assertLessEqual(image.pixmap().height(), 1)
        self.assertFalse(image.pixmap().isNull())

    def test_high_dpi_pixmap_fits_logical_area(self):
        panel, image = self.panel()
        source = artwork(160, 320)
        source.setDevicePixelRatio(2)
        panel.clear()
        image = DetailImageLabel(source)
        panel.add_widget(image)
        settle(self.app)
        self.assertEqual(image.height(), round(image.pixmap().deviceIndependentSize().height()))
        self.assert_fits(panel, image, (160, 320))


class DetailPreviewWindowTests(WindowTestCase):
    def test_preview_fits_after_view_switch_hiding_and_reopening(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preview.png"
            self.assertTrue(artwork(80, 160).save(str(path)))
            with patch("mod_manager.ui.app.mod_image_path", return_value=path):
                self.window.images.invalidate("combat.pak")
                self.window.resize(1200, 1100)
                self.window.show()
                self.select_mod_rows(0)
                settle(self.qt_app)
                image = self.window.detail_frame.findChild(DetailImageLabel)
                self.assertIsNotNone(image)
                self.assertGreater(image.height(), 180)
                for mode in ("tiles", "list"):
                    self.window._set_view_mode(mode)
                    self.window.details_button.click()
                    self.window.resize(1000, 950)
                    self.window.details_button.click()
                    settle(self.qt_app)
                    image = self.window.detail_frame.findChild(DetailImageLabel)
                    self.assertFalse(image.pixmap().isNull())
                    panel = self.window.detail_scroll
                    bottom = image.mapTo(panel.viewport(), QtCore.QPoint(0, image.height())).y()
                    self.assertLessEqual(bottom, panel.viewport().height() - tokens.DETAIL_MARGIN)
                    self.assertEqual(panel.verticalScrollBar().maximum(), 0)


class LibraryCarouselTests(WindowTestCase):
    config_overrides = {"mod_view_mode": "list", "gui_animations_enabled": False}

    def setUp(self) -> None:
        super().setUp()
        self.now_ns = 0
        self.enterContext(patch(
            "mod_manager.ui.controllers.detail_carousel_controller.monotonic_ns",
            side_effect=lambda: self.now_ns,
        ))

    def elapse(self, milliseconds: int) -> None:
        self.now_ns += milliseconds * NANOSECONDS_PER_MILLISECOND
        self.window.detail_carousel.timer.timeout.emit()

    def show_gallery(self, colors: tuple[str | None, ...], image_size: tuple[int, int] = (48, 48)):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        paths = []
        for index, color in enumerate(colors):
            path = Path(directory.name) / f"preview-{index}.png"
            if color is None:
                path.write_bytes(b"unreadable image")
            else:
                pixmap = QtGui.QPixmap(*image_size)
                pixmap.fill(QtGui.QColor(color))
                self.assertTrue(pixmap.save(str(path)))
            paths.append(path)
        return self.show_gallery_paths(paths)

    def show_gallery_paths(self, paths):
        self.window.library.snapshot = replace(
            self.window.library.snapshot, artwork={self.mods[0].name: tuple(paths)},
        )
        self.window._apply_library_snapshot()
        self.window.resize(1350, 1100)
        self.window.show()
        self.select_mod_rows(0)
        settle(self.qt_app)
        return self.window.detail_carousel.image

    def owned_gallery(self, image_size=(48, 48)):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        images = root / "images"
        gallery = images / ".gallery" / self.mods[0].name
        gallery.mkdir(parents=True)
        paths = (images / f"{self.mods[0].name}.mmimg", gallery / f"1.mmimg")
        for path, color in zip(paths, ("red", "blue")):
            raw = root / f"{color}.png"
            image = QtGui.QPixmap(*image_size)
            image.fill(QtGui.QColor(color))
            self.assertTrue(image.save(str(raw)))
            write_artwork(path, raw.read_bytes())
        self.window.cfg["mods_source_dir"] = str(root)
        return paths

    def test_owned_preview_delete_button_is_always_visible_at_image_bottom_right(self):
        paths = self.owned_gallery()
        image = self.show_gallery_paths(paths)
        button = image.remove_button

        self.assertTrue(button.isVisible())
        self.assertEqual(button.accessibleName(), t("remove_mod_image"))
        self.assertGreaterEqual(button.x(), 0)
        self.assertGreaterEqual(button.y(), 0)
        self.assertLessEqual(button.geometry().right(), image.width() - tokens.SPACE_SM)
        self.assertLessEqual(button.geometry().bottom(), image.height() - tokens.SPACE_SM)
        pixmap = image.pixmap()
        left = (image.width() - pixmap.deviceIndependentSize().toSize().width()) // 2
        self.assertGreaterEqual(button.x(), left)
        for mode in ("light", "dark"):
            self.window.theme.cfg["gui_theme"] = mode
            self.window.theme.apply()
            settle(self.qt_app)
            QtTest.QTest.mouseMove(button, button.rect().center())
            settle(self.qt_app)
            feedback = button._motion_feedback
            self.assertTrue(feedback.hovered)
            self.assertEqual(feedback.surface, button_surface(
                self.window.theme.palette, "danger", True, False, True, False, False,
            ))

    def test_internal_preview_icon_does_not_show_artwork_removal(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        icon = Path(directory.name) / "internal-icon.png"
        self.assertTrue(artwork(48, 48).save(str(icon)))

        image = self.show_gallery_paths((icon,))

        self.assertFalse(image.remove_button.isVisible())

    def test_panorama_preview_reserves_a_clickable_remove_button_height(self):
        paths = self.owned_gallery((600, 12))
        image = self.show_gallery_paths(paths)
        button = image.remove_button

        self.assertTrue(button.isVisible())
        self.assertGreaterEqual(image.height(), button.height() + 2 * tokens.SPACE_SM)
        self.assertLessEqual(button.geometry().bottom(), image.height() - tokens.SPACE_SM)
        pixmap = image.pixmap()
        expected_height = round(pixmap.width() * 12 / 600)
        self.assertLessEqual(abs(pixmap.height() - expected_height), 1)

    def test_confirmed_preview_delete_removes_only_the_captured_slide_and_refreshes_details(self):
        paths = self.owned_gallery()
        image = self.show_gallery_paths(paths)
        selected = paths[0]
        initial_snapshot = self.window.library.snapshot

        def refreshed_snapshot(cfg):
            return replace(initial_snapshot, artwork={self.mods[0].name: mod_image_paths(cfg, self.mods[0].name)})

        def confirm_after_navigation(*_args, **_kwargs):
            image.imageRequested.emit(1)
            return True

        with patch("mod_manager.ui.dialogs.prompts.ask_yes_no", side_effect=confirm_after_navigation) as confirm, patch(
            "mod_manager.ui.controllers.library_controller.load_library_snapshot", side_effect=refreshed_snapshot,
        ):
            image.remove_button.click()

        confirm.assert_called_once_with(
            self.window, t("remove_mod_image"), t("remove_mod_image_confirm", image=selected.name), default_no=True,
        )
        self.assertFalse(selected.exists())
        self.assertTrue(paths[1].exists())
        self.assertEqual(self.window.detail_carousel.cursor.paths, (paths[1],))
        self.assertEqual(self.window.detail_carousel._displayed_path, paths[1])
        self.assertTrue(self.window.detail_carousel.image.remove_button.isVisible())

    def test_cancelled_preview_delete_keeps_artwork_and_current_frame(self):
        paths = self.owned_gallery()
        image = self.show_gallery_paths(paths)
        selected = paths[0]
        with patch("mod_manager.ui.dialogs.prompts.ask_yes_no", return_value=False) as confirm:
            image.remove_button.click()

        confirm.assert_called_once()
        self.assertTrue(selected.exists())
        self.assertEqual(self.window.detail_carousel._displayed_path, selected)

    def assert_frame(self, image, color: str) -> None:
        self.assertFalse(image.pixmap().isNull())
        self.assertEqual(image.pixmap().toImage().pixelColor(0, 0), QtGui.QColor(color))

    def wait_for_frame(self, image, color: str) -> None:
        deadline = QtCore.QDeadlineTimer(2000)
        expected = QtGui.QColor(color)
        while not deadline.hasExpired():
            pixmap = image.pixmap()
            if not pixmap.isNull() and pixmap.toImage().pixelColor(0, 0) == expected:
                return
            QtTest.QTest.qWait(10)
        self.assert_frame(image, color)

    def test_detail_animates_plain_and_wrapped_gif(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = root / "preview.gif"
            raw.write_bytes(GIF_BYTES)
            wrapped = root / "preview.mmimg"
            write_artwork(wrapped, GIF_BYTES)
            for path in (raw, wrapped):
                with self.subTest(path=path.name):
                    image = self.show_gallery_paths((path,))
                    self.wait_for_frame(image, "red")
                    size = image.pixmap().size()
                    self.wait_for_frame(image, "blue")
                    self.assertEqual(image.pixmap().size(), size)
                    self.wait_for_frame(image, "red")

    def test_gif_pauses_when_hidden_and_is_released_on_navigation_and_close(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            animated = root / "animated.gif"
            animated.write_bytes(GIF_BYTES)
            unreadable = root / "unreadable.gif"
            unreadable.write_bytes(b"GIF89a")
            still = root / "still.png"
            pixmap = QtGui.QPixmap(48, 24)
            pixmap.fill(QtGui.QColor("green"))
            self.assertTrue(pixmap.save(str(still)))
            image = self.show_gallery_paths((animated, unreadable, still))
            self.wait_for_frame(image, "blue")

            movie = image.findChild(QtGui.QMovie)
            self.assertIsNotNone(movie)
            frames = QtTest.QSignalSpy(movie.frameChanged)
            self.window.detail_scroll.hide()
            QtTest.QTest.qWait(200)
            self.assertEqual(frames.count(), 0)
            self.assert_frame(image, "blue")
            self.window.detail_scroll.show()
            self.wait_for_frame(image, "red")
            self.wait_for_frame(image, "blue")
            self.assertIs(image.findChild(QtGui.QMovie), movie)

            self.elapse(5000)
            self.assert_frame(image, "green")
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertFalse(isValid(movie))

            image.imageRequested.emit(-1)
            self.wait_for_frame(image, "blue")
            movie = image.findChild(QtGui.QMovie)
            self.assertIsNotNone(movie)
            self.window.close()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertFalse(isValid(movie))

    def thumbnail_buttons(self) -> list[DetailThumbnailButton]:
        buttons = self.window.detail_frame.findChildren(DetailThumbnailButton)
        return sorted((button for button in buttons if button.isVisible()), key=lambda button: (button.y(), button.x()))

    def test_thumbnail_rows_fill_only_spare_height(self):
        image = self.show_gallery(('red',) * 16, image_size=(480, 180))
        panel = self.window.detail_scroll
        original_size = image.pixmap().size()
        minimum_height = panel.height() - (panel.image_target_size(image).height() - image.height())
        row_height = tokens.DETAIL_THUMBNAIL_HEIGHT + panel.layout.spacing()
        for rows, spare in ((2, row_height * 3), (1, row_height + 2), (2, row_height * 2 + 2)):
            with self.subTest(rows=rows):
                panel.setFixedHeight(minimum_height + spare)
                settle(self.qt_app)
                buttons = self.thumbnail_buttons()
                self.assertEqual(len({button.y() for button in buttons}), rows)
                self.assertEqual(image.pixmap().size(), original_size)
                self.assertEqual(panel.verticalScrollBar().maximum(), 0)
                if buttons:
                    top = buttons[0].mapTo(panel.viewport(), QtCore.QPoint()).y()
                    self.assertGreaterEqual(top, image.mapTo(panel.viewport(), QtCore.QPoint(0, image.height())).y())

    def test_thumbnails_move_to_the_right_and_back_with_the_current_frame(self):
        image = self.show_gallery(('red', 'green', 'blue'), image_size=(480, 180))
        panel = self.window.detail_scroll
        viewport = panel.viewport()
        full_image_size = image.pixmap().size()
        image_height = panel.height() - (panel.image_target_size(image).height() - image.height())
        row_height = tokens.DETAIL_THUMBNAIL_HEIGHT + panel.layout.spacing()
        chosen = self.thumbnail_buttons()[-1]
        chosen.setFocus()
        QtTest.QTest.keyClick(chosen, QtCore.Qt.Key_Space)

        for side, spare in ((True, row_height - 2), (False, row_height + 2), (True, row_height - 2)):
            with self.subTest(side=side):
                panel.setFixedHeight(image_height + spare)
                settle(self.qt_app)
                buttons = self.thumbnail_buttons()
                self.assertGreaterEqual(len(buttons), 2)
                self.assertIn(chosen, buttons)
                self.assertTrue(chosen.isChecked())
                self.assertTrue(chosen.hasFocus())
                self.assert_frame(image, 'blue')
                self.assertTrue(all(button.isEnabled() for button in buttons))
                image_size = image.pixmap().deviceIndependentSize()
                self.assertLessEqual(image_size.width(), image.width())
                self.assertEqual(panel.horizontalScrollBar().maximum(), 0)
                self.assertEqual(panel.verticalScrollBar().maximum(), 0)
                if side:
                    right = image.mapTo(viewport, QtCore.QPoint(image.width(), 0)).x()
                    self.assertTrue(all(button.mapTo(viewport, QtCore.QPoint()).x() >= right for button in buttons))
                    self.assertEqual(len({button.x() for button in buttons}), 1)
                    self.assertEqual(len({button.y() for button in buttons}), len(buttons))
                    self.assertLess(image.pixmap().size().width(), full_image_size.width())
                else:
                    bottom = image.mapTo(viewport, QtCore.QPoint(0, image.height())).y()
                    self.assertTrue(all(button.mapTo(viewport, QtCore.QPoint()).y() >= bottom for button in buttons))
                    self.assertEqual(image.pixmap().size(), full_image_size)
                geometry = (image.geometry(), [button.geometry() for button in buttons])
                settle(self.qt_app)
                self.assertEqual((image.geometry(), [button.geometry() for button in buttons]), geometry)

    def test_narrow_preview_keeps_image_navigation_when_thumbnails_do_not_fit(self):
        image = self.show_gallery(('red', 'blue'), image_size=(480, 180))
        panel = self.window.detail_scroll
        panel.setFixedWidth(3 * tokens.DETAIL_THUMBNAIL_WIDTH + 2 * tokens.DETAIL_MARGIN)
        settle(self.qt_app)
        full_image_size = image.pixmap().size()
        image_height = panel.height() - (panel.image_target_size(image).height() - image.height())
        panel.setFixedHeight(image_height + tokens.DETAIL_THUMBNAIL_HEIGHT)
        settle(self.qt_app)

        self.assertEqual(self.thumbnail_buttons(), [])
        self.assertEqual(image.pixmap().size(), full_image_size)
        self.assertEqual(panel.horizontalScrollBar().maximum(), 0)
        QtTest.QTest.keyClick(image, QtCore.Qt.Key_Left)
        self.assert_frame(image, 'blue')

    def test_sidebar_reserves_no_width_when_only_one_image_is_readable(self):
        image = self.show_gallery(('red', None), image_size=(480, 180))
        panel = self.window.detail_scroll
        full_image_size = image.pixmap().size()
        image_height = panel.height() - (panel.image_target_size(image).height() - image.height())
        panel.setFixedHeight(image_height + tokens.DETAIL_THUMBNAIL_HEIGHT)
        settle(self.qt_app)

        self.assertEqual(self.thumbnail_buttons(), [])
        self.assertEqual(image.pixmap().size(), full_image_size)
        self.assertEqual(panel.horizontalScrollBar().maximum(), 0)

    def test_thumbnails_skip_invalid_images_and_track_manual_and_automatic_navigation(self):
        image = self.show_gallery(('red', None, 'blue'))
        cover, blue = self.thumbnail_buttons()
        self.assertTrue(cover.isChecked())
        self.assertFalse(blue.isChecked())
        self.assertEqual(blue.accessibleName(), t('show_mod_image_number', number=3))
        blue.setFocus()
        QtTest.QTest.keyClick(blue, QtCore.Qt.Key_Space)
        self.assert_frame(image, 'blue')
        self.assertTrue(blue.isChecked())
        self.assertFalse(cover.isChecked())
        self.elapse(3000)
        QtTest.QTest.mouseClick(blue, QtCore.Qt.LeftButton)
        self.elapse(2000)
        self.assert_frame(image, 'blue')
        self.elapse(3000)
        self.assert_frame(image, 'red')
        self.assertTrue(cover.isChecked())
        panel = self.window.detail_scroll
        panel.hide()
        panel.show()
        settle(self.qt_app)
        self.assertEqual(self.thumbnail_buttons(), [cover, blue])

    def test_thumbnail_overflow_keeps_the_current_frame_visible(self):
        colors = ('red',) * 19 + ('blue',)
        image = self.show_gallery(colors, image_size=(480, 180))
        initial = self.thumbnail_buttons()
        self.assertGreater(len(initial), 1)
        self.assertLess(len(initial), len(colors))
        QtTest.QTest.keyClick(image, QtCore.Qt.Key_Left)
        settle(self.qt_app)
        self.assert_frame(image, 'blue')
        last_page = self.thumbnail_buttons()
        self.assertEqual(len(last_page), len(initial))
        self.assertEqual(last_page[-1].accessibleName(), t('show_mod_image_number', number=len(colors)))
        self.assertTrue(last_page[-1].isChecked())

    def test_detail_plays_visible_gallery_and_skips_an_unreadable_frame(self):
        image = self.show_gallery(("red", None, "blue"))
        timer = self.window.detail_carousel.timer
        self.assert_frame(image, "red")
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), 5000)

        previous = next(button for button in image.findChildren(QtWidgets.QPushButton)
                        if button.accessibleName() == t("previous_mod_image"))
        following = next(button for button in image.findChildren(QtWidgets.QPushButton)
                         if button.accessibleName() == t("next_mod_image"))
        self.assertFalse(following.isVisible())
        QtTest.QTest.mouseMove(image, image.rect().center())
        self.assertTrue(previous.isVisible())
        self.assertTrue(following.isVisible())
        QtTest.QTest.mouseClick(following, QtCore.Qt.LeftButton)
        self.assert_frame(image, "blue")
        self.assertTrue(timer.isActive())

        self.elapse(5000)
        self.assert_frame(image, "red")
        self.window.detail_scroll.hide()
        self.assertFalse(timer.isActive())
        timer.timeout.emit()
        self.assert_frame(image, "red")
        self.window.detail_scroll.show()
        settle(self.qt_app)
        self.assertTrue(timer.isActive())

    def test_long_interval_advances_only_after_the_full_duration(self):
        seconds = 3_000_000
        self.window.cfg[MOD_IMAGE_INTERVAL] = seconds
        image = self.show_gallery(("red", "blue"))
        timer = self.window.detail_carousel.timer
        self.assertTrue(timer.isActive())
        first_chunk = timer.interval()
        self.assertEqual(first_chunk, 2**31 - 1)

        self.elapse(first_chunk)
        self.assert_frame(image, "red")
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), seconds * 1000 - first_chunk)

        self.elapse(timer.interval() - 1)
        self.assert_frame(image, "red")
        self.assertEqual(timer.interval(), 1)
        self.elapse(1)
        self.assert_frame(image, "blue")
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), first_chunk)

    def test_tile_navigation_keeps_selection_and_details_frame(self):
        self.show_gallery(("red", "blue"))
        self.window._set_view_mode("tiles")
        settle(self.qt_app)
        view = self.window.tiles_view
        delegate = self.window.tile_delegate
        index = self.window.mods_model.index(0, 0)
        image_rect = delegate.preview_rect(view.visualRect(index))
        previous, following = arrow_rects(image_rect)
        self.assertEqual(self.window._selected_mod_names(), [self.mods[0].name])
        QtTest.QTest.mouseMove(view.viewport(), following.center())
        QtTest.QTest.mouseClick(view.viewport(), QtCore.Qt.LeftButton, pos=following.center())
        tile = delegate._pixmap_for(self.mods[0], image_rect.size())
        self.assertEqual(tile.toImage().pixelColor(0, 0), QtGui.QColor("blue"))
        self.assert_frame(self.window.detail_carousel.image, "red")
        self.assertEqual(self.window._selected_mod_names(), [self.mods[0].name])
        view.selectionModel().setCurrentIndex(index, QtCore.QItemSelectionModel.NoUpdate)
        view.setFocus()
        QtTest.QTest.keyClick(view, QtCore.Qt.Key_Left, QtCore.Qt.ControlModifier)
        tile = delegate._pixmap_for(self.mods[0], image_rect.size())
        self.assertEqual(tile.toImage().pixelColor(0, 0), QtGui.QColor("red"))
        self.assertEqual(view.currentIndex(), index)
        self.assertEqual(self.window._selected_mod_names(), [self.mods[0].name])
        with patch.object(self.window, "_toggle_selected_mods") as toggle:
            QtTest.QTest.mouseDClick(view.viewport(), QtCore.Qt.LeftButton, pos=previous.center())
            toggle.assert_not_called()

    def test_delayed_frame_completion_cannot_replace_the_current_frame(self):
        image = self.show_gallery(("red", "green", "blue"))
        runner = DeferredRunner()
        self.window.images.runner = runner
        image.imageRequested.emit(1)
        image.imageRequested.emit(1)
        self.assertEqual(len(runner.jobs), 2)
        runner.complete()
        self.assert_frame(image, "red")
        runner.complete()
        self.assert_frame(image, "blue")
