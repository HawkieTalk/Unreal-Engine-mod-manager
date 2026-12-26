from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from PySide6 import QtCore, QtGui

from ..artwork import read_artwork


@contextmanager
def image_reader(path: Path | str) -> Iterator[QtGui.QImageReader]:
    device = None
    try:
        data = read_artwork(Path(path))
    except (OSError, ValueError):
        reader = QtGui.QImageReader()
    else:
        if data is None:
            device = QtCore.QFile(str(path))
            device.open(QtCore.QIODevice.ReadOnly)
        else:
            device = QtCore.QBuffer()
            device.setData(data)
            device.open(QtCore.QIODevice.ReadOnly)
        reader = QtGui.QImageReader(device) if device is not None else QtGui.QImageReader()
    reader.setAutoTransform(True)
    try:
        yield reader
    finally:
        if device is not None:
            reader.setDevice(None)
            device.close()


def read_preview_image(path: Path | str) -> QtGui.QImage:
    with image_reader(path) as reader:
        return reader.read()


def gif_payload(reader: QtGui.QImageReader) -> bytes | None:
    if reader.format() != b"gif":
        return None
    device = reader.device()
    if device is None or not device.isOpen() or device.isSequential():
        return None
    position = device.pos()
    if not device.seek(0):
        return None
    try:
        payload = bytes(device.readAll())
    finally:
        device.seek(position)
    return payload or None


def animated_format(reader: QtGui.QImageReader) -> str | None:
    image_format = bytes(reader.format()).decode("ascii", "replace").upper()
    if image_format and reader.supportsAnimation() and reader.imageCount() > 1:
        return image_format
    return None


def read_image_payload(reader: QtGui.QImageReader, error: str) -> tuple[QtGui.QImage, bytes]:
    payload = gif_payload(reader)
    image = reader.read()
    if image.isNull():
        return image, b""
    return image, payload if payload is not None else encode_png(image, error)


def encode_png(image: QtGui.QImage, error: str) -> bytes:
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise OSError(error)
    return bytes(buffer.data())
