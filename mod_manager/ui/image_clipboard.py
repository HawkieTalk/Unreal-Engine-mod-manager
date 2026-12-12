from __future__ import annotations

from pathlib import Path

from PySide6 import QtWidgets

from ..dragdrop import read_clipboard_image as read_native_clipboard_image
from ..dragdrop import stage_clipboard_image
from ..i18n import t
from .image_io import encode_png


def clipboard_has_image() -> bool:
    mime = QtWidgets.QApplication.clipboard().mimeData()
    return mime is not None and mime.hasImage()


def read_clipboard_image() -> Path | None:
    image = QtWidgets.QApplication.clipboard().image().copy()
    if image.isNull():
        return read_native_clipboard_image()
    return stage_clipboard_image(encode_png(image, t('cannot_prepare_the_preview_image')))
