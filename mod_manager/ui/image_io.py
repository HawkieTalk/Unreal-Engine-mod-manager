from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PySide6 import QtCore, QtGui

from ..artwork import read_artwork


@contextmanager
def image_reader(path: Path | str) -> Iterator[QtGui.QImageReader]:
    buffer = None
    try:
        data = read_artwork(Path(path))
    except (OSError, ValueError):
        reader = QtGui.QImageReader()
    else:
        if data is None:
            reader = QtGui.QImageReader(str(path))
        else:
            buffer = QtCore.QBuffer()
            buffer.setData(data)
            buffer.open(QtCore.QIODevice.ReadOnly)
            reader = QtGui.QImageReader(buffer)
    reader.setAutoTransform(True)
    try:
        yield reader
    finally:
        if buffer is not None:
            reader.setDevice(None)
            buffer.close()


def read_preview_image(path: Path | str) -> QtGui.QImage:
    with image_reader(path) as reader:
        return reader.read()


def encode_png(image: QtGui.QImage, error: str) -> bytes:
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise OSError(error)
    return bytes(buffer.data())
