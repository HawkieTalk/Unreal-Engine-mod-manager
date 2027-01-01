from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ..motion import motion_for
from ..theme import tokens
from ..widgets.overlay_scrollbar import OverlayScrollArea


class InteractionController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.overlays: dict[int, OverlayScrollArea] = {}
        self.closed = False
        QtWidgets.QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QtCore.QEvent.Polish, QtCore.QEvent.Show, QtCore.QEvent.EnabledChange):
            if isinstance(obj, QtWidgets.QWidget) and motion_for(obj) is self.window.motion:
                if isinstance(obj, (QtWidgets.QAbstractButton, QtWidgets.QComboBox)):
                    obj.setCursor(QtCore.Qt.PointingHandCursor if obj.isEnabled() else QtCore.Qt.ArrowCursor)
                if (isinstance(obj, QtWidgets.QAbstractScrollArea) and not isinstance(obj, QtWidgets.QHeaderView)
                        and not hasattr(obj, "_overlay_scrollbars")):
                    obj._overlay_scrollbars = None
                    QtCore.QTimer.singleShot(tokens.IMMEDIATE_MS, obj, lambda area=obj: self._attach_area(area))
                if isinstance(obj, QtWidgets.QAbstractItemView):
                    obj.setMouseTracking(True)
                    if not obj.isEnabled():
                        obj.viewport().setCursor(QtCore.Qt.ArrowCursor)
                overlay = getattr(obj, "_overlay_scrollbars", None)
                if overlay is not None:
                    self._track_overlay(overlay)
        elif kind == QtCore.QEvent.MouseMove and isinstance(obj, QtWidgets.QWidget):
            view = obj.parentWidget()
            if isinstance(view, QtWidgets.QAbstractItemView) and obj is view.viewport() and motion_for(view) is self.window.motion:
                index = view.indexAt(event.position().toPoint())
                actionable = (view.isEnabled() and index.isValid()
                              and bool(index.flags() & QtCore.Qt.ItemIsEnabled)
                              and bool(index.flags() & (QtCore.Qt.ItemIsSelectable | QtCore.Qt.ItemIsUserCheckable)))
                obj.setCursor(QtCore.Qt.PointingHandCursor if actionable else QtCore.Qt.ArrowCursor)
        return False

    def _attach_area(self, area):
        if self.closed or not isValid(area):
            return
        if area._overlay_scrollbars is None:
            area._overlay_scrollbars = OverlayScrollArea(area)
        self._track_overlay(area._overlay_scrollbars)

    def _track_overlay(self, overlay: OverlayScrollArea) -> None:
        key = id(overlay)
        if key not in self.overlays:
            self.overlays[key] = overlay
            overlay.destroyed.connect(lambda _object=None: self.overlays.pop(key, None))

    def shutdown(self):
        self.closed = True
        QtWidgets.QApplication.instance().removeEventFilter(self)
        for overlay in tuple(self.overlays.values()):
            if isValid(overlay) and isValid(overlay.area):
                overlay.shutdown()
        self.overlays.clear()
