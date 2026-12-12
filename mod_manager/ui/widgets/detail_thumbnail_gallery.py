from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ..theme import tokens
from .style_utils import apply_margins


_VERTICAL_PADDING, _HORIZONTAL_PADDING = tokens.BUTTON_PADDING
_ICON_SIZE = QtCore.QSize(
    tokens.DETAIL_THUMBNAIL_WIDTH - 2 * (_HORIZONTAL_PADDING + tokens.BORDER_WIDTH),
    tokens.DETAIL_THUMBNAIL_HEIGHT - 2 * (_VERTICAL_PADDING + tokens.BORDER_WIDTH),
)


class DetailThumbnailButton(QtWidgets.QPushButton):
    def __init__(self, number: int, parent=None):
        super().__init__(parent)
        label = t('show_mod_image_number', number=number)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setFixedSize(tokens.DETAIL_THUMBNAIL_WIDTH, tokens.DETAIL_THUMBNAIL_HEIGHT)
        self.setIconSize(_ICON_SIZE)
        self._pixmap_key = None

    def nextCheckState(self) -> None:
        pass

    def show_preview(self, pixmap: QtGui.QPixmap | None) -> None:
        available = pixmap is not None
        if self.property('actionAvailable') is not available:
            self.setProperty('actionAvailable', available)
            self.setEnabled(available)
        key = None if pixmap is None else pixmap.cacheKey()
        if key == self._pixmap_key:
            return
        self._pixmap_key = key
        if pixmap is not None:
            pixmap = QtGui.QPixmap(pixmap)
            pixmap.setDevicePixelRatio(self.devicePixelRatioF())
        self.setIcon(QtGui.QIcon() if pixmap is None else QtGui.QIcon(pixmap))


class DetailThumbnailGallery(QtWidgets.QWidget):
    capacityChanged = QtCore.Signal()
    frameRequested = QtCore.Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName(t('mod_image_gallery'))
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self._grid = apply_margins(QtWidgets.QGridLayout(self), spacing=tokens.SPACE_SM)
        self._grid.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
        self._buttons: dict[Path, DetailThumbnailButton] = {}
        self._arrangement = (0, ())
        self._columns = 0
        self._rows = 0
        self.hide()

    @property
    def capacity(self) -> int:
        return self._columns * self._rows

    def image_size(self) -> QtCore.QSize:
        return _ICON_SIZE * self.devicePixelRatioF()

    def fit(self, width: int, spare_height: int, outer_spacing: int) -> None:
        spacing = self._grid.spacing()
        columns = (width + spacing) // (tokens.DETAIL_THUMBNAIL_WIDTH + spacing)
        rows = min(2, max(0, (spare_height - outer_spacing + spacing)
                              // (tokens.DETAIL_THUMBNAIL_HEIGHT + spacing)))
        if (columns, rows) != (self._columns, self._rows):
            self._columns, self._rows = columns, rows
            self.capacityChanged.emit()

    def show_frames(self, frames: list[tuple[Path, int, QtGui.QPixmap | None]], current: Path | None) -> None:
        if sum(pixmap is not None for _, _, pixmap in frames) < 2:
            frames = []
        arrangement = self._columns, tuple(path for path, _, _ in frames)
        if self._arrangement != arrangement:
            self._arrange(frames)
            self._arrangement = arrangement
        for path, _, pixmap in frames:
            button = self._buttons[path]
            button.show_preview(pixmap)
            button.setChecked(path == current)
        self.setVisible(bool(frames))

    def _arrange(self, frames: list[tuple[Path, int, QtGui.QPixmap | None]]) -> None:
        for button in self._buttons.values():
            self._grid.removeWidget(button)
        paths = {path for path, _, _ in frames}
        for path in self._buttons.keys() - paths:
            button = self._buttons.pop(path)
            button.hide()
            button.deleteLater()
        for position, (path, number, _) in enumerate(frames):
            button = self._buttons.get(path)
            if button is None:
                button = DetailThumbnailButton(number, self)
                button.clicked.connect(lambda _checked=False, selected=path: self.frameRequested.emit(selected))
                self._buttons[path] = button
            row, column = divmod(position, self._columns)
            self._grid.addWidget(button, row, column)
        if frames:
            rows = (len(frames) + self._columns - 1) // self._columns
            self.setFixedHeight(rows * tokens.DETAIL_THUMBNAIL_HEIGHT + (rows - 1) * self._grid.spacing())
