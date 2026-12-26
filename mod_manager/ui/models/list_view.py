from __future__ import annotations

from PySide6 import QtCore, QtWidgets


class ModListView(QtWidgets.QListView):
    zoomRequested = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image_arrow_press = None

    def event(self, event) -> bool:
        if event.type() == QtCore.QEvent.ShortcutOverride and self._image_key_step(event):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        step = self._image_key_step(event)
        if step:
            index = self.currentIndex()
            self.itemDelegate().advance_image(index, step)
            self.viewport().update(self.visualRect(index))
            event.accept()
            return
        super().keyPressEvent(event)

    def _image_key_step(self, event) -> int:
        key = event.key()
        if (event.modifiers() == QtCore.Qt.ControlModifier and key in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right)
                and self.currentIndex().isValid() and self.itemDelegate().can_navigate_image(self.currentIndex())):
            return -1 if key == QtCore.Qt.Key_Left else 1
        return 0

    def viewportEvent(self, event) -> bool:
        kind = event.type()
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                    QtCore.QEvent.MouseButtonDblClick) and event.button() == QtCore.Qt.LeftButton:
            if self._handle_image_arrow(event, kind):
                return True
        return super().viewportEvent(event)

    def _handle_image_arrow(self, event, kind) -> bool:
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        item_rect = self.visualRect(index)
        delegate = self.itemDelegate()
        action = delegate.navigation_at(index, delegate.preview_rect(item_rect), pos) if index.isValid() else None
        if kind == QtCore.QEvent.MouseButtonRelease:
            pressed, self._image_arrow_press = self._image_arrow_press, None
            if pressed is None:
                return False
            if action and pressed == (QtCore.QPersistentModelIndex(index), action[0]):
                delegate.advance_image(index, action[0])
                self.viewport().update(item_rect)
            return True
        self._image_arrow_press = None
        if action:
            step = action[0] if kind == QtCore.QEvent.MouseButtonPress else 0
            self._image_arrow_press = (QtCore.QPersistentModelIndex(index), step)
        return action is not None

    def wheelEvent(self, event) -> None:
        if event.modifiers() & QtCore.Qt.ControlModifier:
            self.zoomRequested.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)
