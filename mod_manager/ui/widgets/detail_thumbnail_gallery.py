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

    def fitted_grid(self, width: int, height: int, spare_height: int, outer_spacing: int) -> tuple[int, int, bool]:
        spacing = self._grid.spacing()
        thumbnail_width = tokens.DETAIL_THUMBNAIL_WIDTH
        row_extent = tokens.DETAIL_THUMBNAIL_HEIGHT + spacing
        columns = (width + spacing) // (thumbnail_width + spacing)
        rows = min(2, max(0, (spare_height - outer_spacing + spacing) // row_extent))
        side_rows = (height + spacing) // row_extent
        side_image_width = width - tokens.DETAIL_IMAGE_INSET - outer_spacing - thumbnail_width
        side = (
            columns * rows < 2 and side_rows >= 2 and side_image_width >= 2 * thumbnail_width
        )
        if side:
            return 1, side_rows, side
        return columns, rows, side

    def set_grid(self, columns: int, rows: int, side: bool) -> None:
        if (columns, rows) != (self._columns, self._rows):
            self._columns, self._rows = columns, rows
            horizontal_policy = QtWidgets.QSizePolicy.Fixed if side else QtWidgets.QSizePolicy.Ignored
            self.setSizePolicy(horizontal_policy, QtWidgets.QSizePolicy.Fixed)
            self.capacityChanged.emit()

    def show_frames(self, frames: list[tuple[Path, int, QtGui.QPixmap | None]], current: Path | None) -> None:
        if sum(pixmap is not None for _, _, pixmap in frames) < 2:
            frames = []
        arrangement = self._columns, tuple(path for path, _, _ in frames)
        focus = QtWidgets.QApplication.focusWidget()
        had_focus = focus in self._buttons.values()
        if self._arrangement != arrangement:
            self._arrange(frames)
            self._arrangement = arrangement
        for path, _, pixmap in frames:
            button = self._buttons[path]
            button.show_preview(pixmap)
            button.setChecked(path == current)
        self.setVisible(bool(frames))
        if had_focus and focus not in self._buttons.values():
            current_button = self._buttons.get(current) if current is not None else None
            if current_button is not None and current_button.isEnabled():
                current_button.setFocus(QtCore.Qt.OtherFocusReason)
            else:
                self.parentWidget().setFocus(QtCore.Qt.OtherFocusReason)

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
