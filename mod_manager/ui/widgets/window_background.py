from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from .style_utils import PANEL, VARIANT_PROPERTY, repolish


_BACKGROUND_PROPERTY = "windowBackground"
_ALPHA_PLATFORMS = {"windows", "offscreen", "xcb", "wayland", "wayland-egl"}
_DWMWA_REDIRECTIONBITMAP_ALPHA = 39
_DWM_BB_ENABLE = 0x1
_DWM_BB_BLURREGION = 0x2


class _DwmBlurBehind(ctypes.Structure):
    _fields_ = [
        ("flags", wintypes.DWORD),
        ("enabled", wintypes.BOOL),
        ("region", wintypes.HRGN),
        ("transition_on_maximized", wintypes.BOOL),
    ]


def _set_windows_client_alpha(hwnd: int, enabled: bool) -> bool:
    dwm = ctypes.WinDLL("dwmapi")
    set_attribute = dwm.DwmSetWindowAttribute
    set_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD]
    set_attribute.restype = ctypes.c_long
    value = wintypes.BOOL(enabled)
    if set_attribute(hwnd, _DWMWA_REDIRECTIONBITMAP_ALPHA, ctypes.byref(value), ctypes.sizeof(value)) >= 0:
        return True

    set_blur = dwm.DwmEnableBlurBehindWindow
    set_blur.argtypes = [wintypes.HWND, ctypes.POINTER(_DwmBlurBehind)]
    set_blur.restype = ctypes.c_long
    if not enabled:
        return set_blur(hwnd, ctypes.byref(_DwmBlurBehind(_DWM_BB_ENABLE))) >= 0

    gdi = ctypes.WinDLL("gdi32")
    create_region = gdi.CreateRectRgn
    create_region.argtypes = [ctypes.c_int] * 4
    create_region.restype = wintypes.HRGN
    delete_region = gdi.DeleteObject
    delete_region.argtypes = [wintypes.HGDIOBJ]
    delete_region.restype = wintypes.BOOL
    region = create_region(0, 0, -1, -1)
    if not region:
        return False
    try:
        blur = _DwmBlurBehind(_DWM_BB_ENABLE | _DWM_BB_BLURREGION, True, region)
        return set_blur(hwnd, ctypes.byref(blur)) >= 0
    finally:
        delete_region(region)


class WindowBackground:
    def __init__(self, window: QtWidgets.QMainWindow) -> None:
        self.window = window
        self.transparency = 0
        self._platform = QtWidgets.QApplication.platformName()
        self._auto_fill: dict[QtWidgets.QWidget, bool] = {}
        if self._platform in _ALPHA_PLATFORMS:
            window.setAttribute(QtCore.Qt.WA_TranslucentBackground)
            window.setAttribute(QtCore.Qt.WA_NoSystemBackground, False)

    def apply(self, transparency: int) -> bool:
        if transparency == self.transparency:
            return True

        enabled = bool(transparency)
        if enabled != bool(self.transparency):
            if not self._set_composition(enabled) and enabled:
                return False
            self.window.setAttribute(QtCore.Qt.WA_NoSystemBackground, enabled)
            if enabled:
                self._expose_background()
            else:
                self._restore_surfaces()

        self.transparency = transparency
        self.window.update()
        return True

    def _set_composition(self, enabled: bool) -> bool:
        if self._platform == "windows":
            return _set_windows_client_alpha(int(self.window.winId()), enabled)
        return self._platform in _ALPHA_PLATFORMS

    def _expose_background(self) -> None:
        workspace = self.window.centralWidget()
        surfaces = [self.window, workspace, self.window.statusBar()]
        viewport_surfaces = []
        for widget in workspace.findChildren(QtWidgets.QWidget):
            if widget.window() is not self.window:
                continue
            if widget.property(VARIANT_PROPERTY) in {"sidebar", PANEL}:
                surfaces.append(widget)
            if isinstance(widget, QtWidgets.QAbstractItemView) and not isinstance(widget, QtWidgets.QHeaderView):
                surfaces.append(widget)
                viewport_surfaces.append(widget.viewport())
            if isinstance(widget, QtWidgets.QScrollArea) and widget.widget() is not None:
                viewport_surfaces.extend((widget.widget(), widget.viewport()))

        self._auto_fill = {widget: widget.autoFillBackground() for widget in (*surfaces, *viewport_surfaces)}
        for surface in surfaces:
            surface.setProperty(_BACKGROUND_PROPERTY, True)
            repolish(surface)
        for widget in self._auto_fill:
            widget.setAutoFillBackground(False)

    def _restore_surfaces(self) -> None:
        for widget, auto_fill in self._auto_fill.items():
            if not isValid(widget):
                continue
            if widget.property(_BACKGROUND_PROPERTY):
                widget.setProperty(_BACKGROUND_PROPERTY, None)
                repolish(widget)
            widget.setAutoFillBackground(auto_fill)
            widget.update()
        self._auto_fill.clear()
