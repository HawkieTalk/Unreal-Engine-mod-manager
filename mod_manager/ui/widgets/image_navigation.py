from __future__ import annotations

from PySide6 import QtCore, QtGui

from ...i18n import t
from ..theme import tokens


IMAGE_DIRECTIONS = ((-1, "back", t("previous_mod_image")), (1, "forward", t("next_mod_image")))


def arrow_rects(area: QtCore.QRect) -> tuple[QtCore.QRect, ...]:
    size = tokens.ICON_BUTTON_SIZE
    inset = tokens.SPACE_SM
    if area.width() < (size + inset) * 2 or area.height() < size:
        return ()
    y = area.top() + (area.height() - size) // 2
    return (
        QtCore.QRect(area.left() + inset, y, size, size),
        QtCore.QRect(area.right() + 1 - inset - size, y, size, size),
    )


class ImageCursor:
    def __init__(self, paths):
        self.paths = tuple(paths)
        self.available = list(self.paths)
        self.index = 0
        self.step = 1

    @property
    def path(self):
        return self.available[self.index] if self.available else None

    @property
    def can_navigate(self) -> bool:
        return len(self.available) > 1

    def advance(self, step: int) -> bool:
        if not self.can_navigate:
            return False
        self.step = step
        self.index = (self.index + step) % len(self.available)
        return True

    def select(self, path) -> bool:
        if path == self.path or path not in self.available:
            return False
        self.step = 1
        self.index = self.available.index(path)
        return True

    def pixmap(self, request) -> QtGui.QPixmap | None:
        if not self.paths:
            return request(None)
        while self.available:
            pixmap = request(self.path)
            if pixmap is None or not pixmap.isNull():
                return pixmap
            self.available.pop(self.index)
            if self.available:
                self.index = (self.index + min(0, self.step)) % len(self.available)
        return QtGui.QPixmap()
