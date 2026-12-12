from __future__ import annotations

from PySide6 import QtCore

from ...settings_schema import mod_image_interval_seconds
from ..theme import tokens
from ..widgets.detail_view import DetailPreviewImage
from ..widgets.image_navigation import ImageCursor


class DetailCarouselController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.panel = None
        self.image = None
        self.mod_name = None
        self.cursor = None
        self._loaded = False
        self._refreshing = False
        self._size = QtCore.QSize(tokens.DETAIL_DECODE_SIZE, tokens.DETAIL_DECODE_SIZE)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._play)

    def attach(self, panel) -> None:
        self.panel = panel
        self.window.installEventFilter(self)
        panel.installEventFilter(self)
        panel.verticalScrollBar().valueChanged.connect(self._sync_timer)

    def open(self, name: str, paths) -> None:
        if self.mod_name != name or self.cursor is None or self.cursor.paths != paths:
            self.mod_name = name
            self.cursor = ImageCursor(paths)
        image = DetailPreviewImage(self.panel.frame)
        self.image = image
        image.imageRequested.connect(self.advance)
        image.installEventFilter(self)
        self.panel.add_widget(image)
        self.refresh()

    def detach(self) -> None:
        self.timer.stop()
        self._remove_image()
        self._loaded = False

    def _remove_image(self) -> None:
        image, self.image = self.image, None
        if image is not None:
            image.removeEventFilter(self)
            image.imageRequested.disconnect(self.advance)
            self.panel.layout.removeWidget(image)
            image.hide()
            image.setParent(None)
            image.deleteLater()

    def reset_cursor(self) -> None:
        self.timer.stop()
        self.mod_name = None
        self.cursor = None

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind == QtCore.QEvent.Hide:
            self.timer.stop()
        elif kind in (QtCore.QEvent.Show, QtCore.QEvent.Resize, QtCore.QEvent.WindowStateChange):
            self._sync_timer()
        return False

    def _can_play(self) -> bool:
        return (self.image is not None and self._loaded and self.cursor is not None
                and self.cursor.can_navigate and self.image.isVisible()
                and not self.window.isMinimized() and not self.image.visibleRegion().isEmpty())

    def _sync_timer(self, *_args) -> None:
        if self._can_play():
            if not self.timer.isActive():
                self.timer.start(mod_image_interval_seconds(self.window.cfg) * 1000)
        else:
            self.timer.stop()

    def interval_changed(self) -> None:
        self.timer.stop()
        self._sync_timer()

    def _play(self) -> None:
        if self._can_play():
            self.advance(1)

    def advance(self, step: int) -> None:
        if self.cursor is not None and self.cursor.advance(step):
            self.timer.stop()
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
                self.window.cfg, self.mod_name, self._size, priority=True, path=path,
            ))
            self._loaded = pixmap is not None and not pixmap.isNull()
            self.image.set_navigation_available(self.cursor.can_navigate)
            if self._loaded:
                self.image.show()
                if self.image.show_frame(pixmap):
                    self.panel.rescale_images()
                    activity = getattr(self.window, "activity", None)
                    if activity is not None and activity.detail_cover.frame is not None:
                        activity.detail_cover.refresh_content()
                    else:
                        self.window.motion.fade_in(self.image)
            elif pixmap is not None:
                self._remove_image()
            self._sync_timer()
        finally:
            self._refreshing = False

    def shutdown(self) -> None:
        self.detach()
        self.reset_cursor()
        self.window.removeEventFilter(self)
        self.panel.removeEventFilter(self)
        self.panel.verticalScrollBar().valueChanged.disconnect(self._sync_timer)
