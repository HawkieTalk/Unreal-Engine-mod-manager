from __future__ import annotations

from pathlib import Path
from time import monotonic_ns

from PySide6 import QtCore

from ...mod_artwork import is_external_mod_image
from ...settings_schema import mod_image_interval_seconds
from ..theme import tokens
from ..widgets.detail_view import DetailGalleryPreview, DetailPreviewImage
from ..widgets.image_navigation import ImageCursor


NANOSECONDS_PER_MILLISECOND = 1_000_000
NANOSECONDS_PER_SECOND = 1_000_000_000
MAX_QT_TIMER_INTERVAL_MS = 2_147_483_647


class DetailCarouselController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.panel = None
        self.preview = None
        self.image = None
        self.thumbnails = None
        self.mod_name = None
        self.cursor = None
        self._displayed_path: Path | None = None
        self._removal_state: tuple[str, Path | None, bool] | None = None
        self._unreadable_thumbnails: set[Path] = set()
        self._loaded = False
        self._refreshing = False
        self._size = QtCore.QSize(tokens.DETAIL_DECODE_SIZE, tokens.DETAIL_DECODE_SIZE)
        self._deadline_ns: int | None = None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._play)

    def attach(self, panel) -> None:
        self.panel = panel
        self.window.installEventFilter(self)
        panel.installEventFilter(self)
        panel.verticalScrollBar().valueChanged.connect(self._sync_playback)

    def open(self, name: str, paths) -> None:
        if self.mod_name != name or self.cursor is None or self.cursor.paths != paths:
            self.mod_name = name
            self.cursor = ImageCursor(paths)
            self._unreadable_thumbnails.clear()
        image = DetailPreviewImage(self.panel.frame)
        preview = DetailGalleryPreview(image, self.panel.frame) if self.cursor.can_navigate else image
        self.preview = preview
        self.image = image
        image.imageRequested.connect(self.advance)
        image.imageRemoveRequested.connect(self._remove_displayed_image)
        image.installEventFilter(self)
        self.panel.add_widget(preview)
        self.thumbnails = preview.thumbnails if isinstance(preview, DetailGalleryPreview) else None
        if self.thumbnails is not None:
            self.thumbnails.capacityChanged.connect(self.refresh)
            self.thumbnails.frameRequested.connect(self.select)
        self.refresh()

    def detach(self) -> None:
        self._stop_timer()
        self._remove_image()
        self._loaded = False

    def _remove_image(self) -> None:
        preview, self.preview = self.preview, None
        image, self.image = self.image, None
        thumbnails, self.thumbnails = self.thumbnails, None
        self._displayed_path = None
        self._removal_state = None
        self.window.images.clear_detail()
        if image is not None:
            image.stop_animation()
            image.removeEventFilter(self)
            image.imageRequested.disconnect(self.advance)
            image.imageRemoveRequested.disconnect(self._remove_displayed_image)
        if thumbnails is not None:
            thumbnails.capacityChanged.disconnect(self.refresh)
            thumbnails.frameRequested.disconnect(self.select)
        if preview is not None:
            self.panel.layout.removeWidget(preview)
            preview.hide()
            preview.setParent(None)
            preview.deleteLater()

    def reset_cursor(self) -> None:
        self._stop_timer()
        if self.image is not None:
            self.image.stop_animation()
        self.window.images.clear_detail()
        self.mod_name = None
        self.cursor = None
        self._loaded = False
        self._removal_state = None
        if self.image is not None:
            self.image.set_removal_available(False)

    def _remove_displayed_image(self) -> None:
        if self.mod_name is not None and self._displayed_path is not None:
            self.window.previews.remove(self.mod_name, self._displayed_path)

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind == QtCore.QEvent.Hide:
            self._stop_timer()
            if self.image is not None:
                self.image.set_animation_visible(False)
        elif kind == QtCore.QEvent.Show and obj is self.panel:
            self.refresh()
        elif kind in (QtCore.QEvent.Show, QtCore.QEvent.Resize, QtCore.QEvent.WindowStateChange):
            self._sync_playback()
        return False

    def _preview_visible(self) -> bool:
        return (self.image is not None and self._loaded and self.image.isVisible()
                and not self.window.isMinimized() and not self.image.visibleRegion().isEmpty())

    def _can_rotate(self) -> bool:
        return self.cursor is not None and self.cursor.can_navigate

    def _sync_playback(self, *_args) -> None:
        visible = self._preview_visible()
        if self.image is not None:
            self.image.set_animation_visible(visible)
        if visible and self._can_rotate():
            if not self.timer.isActive():
                now = monotonic_ns()
                seconds = mod_image_interval_seconds(self.window.cfg)
                self._deadline_ns = now + seconds * NANOSECONDS_PER_SECOND
                self._start_timer_chunk(self._deadline_ns - now)
        else:
            self._stop_timer()

    def _start_timer_chunk(self, remaining_ns: int) -> None:
        milliseconds, remainder = divmod(remaining_ns, NANOSECONDS_PER_MILLISECOND)
        self.timer.start(min(milliseconds + bool(remainder), MAX_QT_TIMER_INTERVAL_MS))

    def _stop_timer(self) -> None:
        self._deadline_ns = None
        self.timer.stop()

    def interval_changed(self) -> None:
        self._stop_timer()
        self._sync_playback()

    def _play(self) -> None:
        if self._deadline_ns is None or not self._preview_visible() or not self._can_rotate():
            self._stop_timer()
            return
        remaining_ns = self._deadline_ns - monotonic_ns()
        if remaining_ns > 0:
            self._start_timer_chunk(remaining_ns)
        else:
            self.advance(1)

    def advance(self, step: int) -> None:
        if self.cursor is not None and self.cursor.advance(step):
            self._stop_timer()
            self.refresh()

    def select(self, path: Path) -> None:
        if self.cursor is not None and (self.cursor.select(path) or path == self._displayed_path):
            self._stop_timer()
            self.refresh()

    def image_ready(self, name: str) -> None:
        if name == self.mod_name:
            self.refresh()

    def refresh(self) -> None:
        if self.image is None or self.cursor is None or self._refreshing:
            return
        self._refreshing = True
        try:
            pixmap = self.cursor.pixmap(lambda path: self.window.images.request(
                self.window.cfg, self.mod_name, self._size, priority=True, path=path, animate=True,
            ))
            self._loaded = pixmap is not None and not pixmap.isNull()
            self.image.set_navigation_available(self.cursor.can_navigate)
            if self._loaded:
                self._displayed_path = self.cursor.path
                state = (self.mod_name, self._displayed_path)
                if self._removal_state is None or self._removal_state[:2] != state:
                    available = is_external_mod_image(self.window.cfg, self.mod_name, self._displayed_path)
                    self._removal_state = (*state, available)
                self.image.set_removal_available(self._removal_state[2])
                self.image.show()
                if self.image.show_frame(pixmap, self.window.images.detail_gif()):
                    self.panel.rescale_images()
                    activity = getattr(self.window, "activity", None)
                    if activity is not None and activity.detail_cover.frame is not None:
                        activity.detail_cover.refresh_content()
                    else:
                        self.window.motion.fade_in(self.image)
            elif pixmap is not None:
                self.image.set_removal_available(False)
                self._remove_image()
            self._refresh_thumbnails()
            self._sync_playback()
        finally:
            self._refreshing = False

    def _refresh_thumbnails(self) -> None:
        gallery = self.thumbnails
        if gallery is None:
            return
        frames = []
        if gallery.capacity >= 2 and self._displayed_path is not None and self.panel.isVisible():
            size = gallery.image_size()
            while True:
                page = self._thumbnail_page(gallery.capacity)
                frames = [(path, number, self.window.images.request(
                    self.window.cfg, self.mod_name, size, path=path,
                )) for path, number in page]
                unreadable = {path for path, _, pixmap in frames if pixmap is not None and pixmap.isNull()}
                if not unreadable:
                    break
                self._unreadable_thumbnails.update(unreadable)
        gallery.show_frames(frames, self._displayed_path)

    def _thumbnail_page(self, capacity: int) -> list[tuple[Path, int]]:
        entries = [(path, number) for number, path in enumerate(self.cursor.paths, start=1)
                   if path not in self._unreadable_thumbnails]
        index = next((index for index, (path, _) in enumerate(entries) if path == self._displayed_path), 0)
        page_start = index // capacity * capacity
        start = min(page_start, max(0, len(entries) - capacity))
        return entries[start:start + capacity]

    def shutdown(self) -> None:
        self.detach()
        self.reset_cursor()
        self.window.removeEventFilter(self)
        self.panel.removeEventFilter(self)
        self.panel.verticalScrollBar().valueChanged.disconnect(self._sync_playback)
