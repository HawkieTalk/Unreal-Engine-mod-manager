from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ..theme import tokens
from .buttons import icon_button
from .image_navigation import IMAGE_DIRECTIONS, arrow_rects


class DetailImageLabel(QtWidgets.QLabel):
    def __init__(self, pixmap: QtGui.QPixmap, parent=None):
        super().__init__(parent)
        self._source_pixmap = pixmap
        self._target_size: QtCore.QSize | None = None
        self.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
        self.setMinimumWidth(0)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_scaled_pixmap()

    def set_source_pixmap(self, pixmap: QtGui.QPixmap) -> None:
        self._source_pixmap = pixmap
        self._target_size = None
        self.update_scaled_pixmap()

    def fitted_height(self, target: QtCore.QSize) -> int:
        if self._source_pixmap.isNull():
            return target.height()
        ratio = self._source_pixmap.devicePixelRatio()
        image_height = max(1, round(self._scaled_pixel_size(target).height() / ratio))
        return max(image_height, self.reserved_control_height())

    def reserved_control_height(self) -> int:
        return 0

    def _scaled_pixel_size(self, target: QtCore.QSize) -> QtCore.QSize:
        ratio = self._source_pixmap.devicePixelRatio()
        pixel_size = self._source_pixmap.size().scaled(target * ratio, QtCore.Qt.KeepAspectRatio)
        return QtCore.QSize(max(1, pixel_size.width()), max(1, pixel_size.height()))

    def _display_pixmap(self) -> QtGui.QPixmap:
        return self._source_pixmap

    def update_scaled_pixmap(self, size: QtCore.QSize | None = None, *, force: bool = False) -> None:
        if self._source_pixmap.isNull():
            return
        target = size or self._target_size or QtCore.QSize(self.width(), self._source_pixmap.height())
        target = QtCore.QSize(max(1, target.width()), max(1, target.height()))
        if not force and target == self._target_size:
            return
        self._target_size = target
        scaled = self._display_pixmap().scaled(
            self._scaled_pixel_size(target),
            QtCore.Qt.IgnoreAspectRatio,
            QtCore.Qt.SmoothTransformation,
        )
        self.setPixmap(scaled)
        height = max(1, round(scaled.deviceIndependentSize().height()), self.reserved_control_height())
        if height != self.minimumHeight() or height != self.maximumHeight():
            self.setFixedHeight(height)


class DetailPreviewImage(DetailImageLabel):
    imageRequested = QtCore.Signal(int)
    imageRemoveRequested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(QtGui.QPixmap(), parent)
        self._gif_movie: QtGui.QMovie | None = None
        self._gif_started = False
        self._can_navigate = False
        self._hovered = False
        self._can_remove = False
        self.setText(t("loading_preview"))
        self.setAccessibleName(t("mod_image"))
        self._arrows = []
        for direction, icon_name, tooltip in IMAGE_DIRECTIONS:
            arrow = icon_button(icon_name, tooltip, lambda step=direction: self.imageRequested.emit(step), self)
            arrow.setFocusPolicy(QtCore.Qt.NoFocus)
            arrow.hide()
            self._arrows.append(arrow)
        self.remove_button = icon_button(
            "delete", t("remove_mod_image_help"), self.imageRemoveRequested.emit, self,
            accessible_name=t("remove_mod_image"),
        )
        self.remove_button.setProperty("variant", "danger")
        self.remove_button.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.remove_button.hide()

    def show_frame(self, pixmap: QtGui.QPixmap, gif: bytes | None = None) -> bool:
        changed = self._source_pixmap.cacheKey() != pixmap.cacheKey()
        if changed:
            self.stop_animation()
            self.set_source_pixmap(pixmap)
            if gif is not None:
                self._prepare_animation(gif, pixmap.size())
        return changed

    def update_scaled_pixmap(self, size: QtCore.QSize | None = None, *, force: bool = False) -> None:
        super().update_scaled_pixmap(size, force=force)
        if hasattr(self, "remove_button"):
            self._update_remove_button()

    def _prepare_animation(self, gif: bytes, size: QtCore.QSize) -> None:
        buffer = QtCore.QBuffer(self)
        buffer.setData(gif)
        buffer.open(QtCore.QIODevice.ReadOnly)
        movie = QtGui.QMovie(buffer, b"gif", self)
        buffer.setParent(movie)
        movie.setScaledSize(size)
        if movie.isValid():
            self._gif_movie = movie
            movie.frameChanged.connect(self._show_animation_frame)
        else:
            movie.deleteLater()

    def set_animation_visible(self, visible: bool) -> None:
        movie = self._gif_movie
        if movie is None:
            return
        if visible:
            if not self._gif_started:
                self._gif_started = True
                movie.start()
            elif movie.state() == QtGui.QMovie.Paused:
                movie.setPaused(False)
        elif movie.state() == QtGui.QMovie.Running:
            movie.setPaused(True)

    def stop_animation(self) -> None:
        movie, self._gif_movie = self._gif_movie, None
        self._gif_started = False
        if movie is not None:
            movie.stop()
            movie.deleteLater()
            self.update_scaled_pixmap(force=True)

    def _show_animation_frame(self) -> None:
        self.update_scaled_pixmap(force=True)

    def _display_pixmap(self) -> QtGui.QPixmap:
        if self._gif_movie is not None:
            frame = self._gif_movie.currentPixmap()
            if not frame.isNull():
                frame.setDevicePixelRatio(self._source_pixmap.devicePixelRatio())
                return frame
        return super()._display_pixmap()

    def set_navigation_available(self, available: bool) -> None:
        self._can_navigate = available
        self.setFocusPolicy(QtCore.Qt.StrongFocus if available else QtCore.Qt.NoFocus)
        self._update_arrows()

    def set_removal_available(self, available: bool) -> None:
        if available == self._can_remove:
            return
        self._can_remove = available

        self.update_scaled_pixmap(force=True)

    def reserved_control_height(self) -> int:
        if not getattr(self, "_can_remove", False) or not hasattr(self, "remove_button"):
            return 0
        return self.remove_button.height() + 2 * tokens.SPACE_SM

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._hovered = True
        self._update_arrows()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hovered = False
        self._update_arrows()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._update_arrows()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._update_arrows()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if self._can_navigate and key in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right):
            self.imageRequested.emit(-1 if key == QtCore.Qt.Key_Left else 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def _update_arrows(self) -> None:
        rectangles = arrow_rects(self.rect())
        visible = self._can_navigate and (self._hovered or self.hasFocus()) and bool(rectangles)
        if not rectangles:
            for arrow in self._arrows:
                arrow.hide()
        for arrow, rect in zip(self._arrows, rectangles):
            if self._can_remove and rect.intersects(self.remove_button.geometry()):
                shifted = QtCore.QRect(rect)
                shifted.moveTop(self.remove_button.y() - rect.height() - tokens.SPACE_SM)
                if shifted.top() < 0:
                    shifted.moveTop(max(0, min(self.height() - rect.height(),
                                              self.remove_button.y() + self.remove_button.height() + tokens.SPACE_SM)))
                rect = shifted
            arrow.setGeometry(rect)
            arrow.setVisible(visible)

    def _update_remove_button(self) -> None:
        pixmap = self.pixmap()
        if pixmap is not None and not pixmap.isNull():
            size = self.remove_button.size()
            displayed = pixmap.deviceIndependentSize().toSize()
            left = (self.width() - displayed.width()) // 2
            x = min(max(left + displayed.width() - size.width() - tokens.SPACE_SM, 0),
                    max(0, self.width() - size.width()))
            y = min(max(displayed.height() - size.height() - tokens.SPACE_SM, 0),
                    max(0, self.height() - size.height()))
            geometry = QtCore.QRect(x, y, size.width(), size.height())
            if geometry != self.remove_button.geometry():
                self.remove_button.setGeometry(geometry)
        self.remove_button.setVisible(self._can_remove)
        if self._can_remove:
            self.remove_button.raise_()
        self._update_arrows()
