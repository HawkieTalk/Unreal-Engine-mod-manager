from __future__ import annotations

import os
from pathlib import Path
import struct
import tempfile
import zlib


ARTWORK_SUFFIX = ".mmimg"
_SIGNATURE = b"Mod Manager artwork\0"
_VERSION = b"\1"
_SIZE = struct.Struct("<Q")
_MAX_PAYLOAD_BYTES = 512 * 1024 * 1024
_INVALID_ARTWORK = "Invalid Mod Manager artwork"


def read_artwork(path: Path) -> bytes | None:
    with path.open("rb") as stream:
        if stream.read(len(_SIGNATURE)) != _SIGNATURE:
            if path.suffix.lower() == ARTWORK_SUFFIX:
                raise ValueError(_INVALID_ARTWORK)
            return None
        version = stream.read(len(_VERSION))
        size_data = stream.read(_SIZE.size)
        if version != _VERSION or len(size_data) != _SIZE.size:
            raise ValueError(_INVALID_ARTWORK)
        (size,) = _SIZE.unpack(size_data)
        if not 0 < size <= _MAX_PAYLOAD_BYTES:
            raise ValueError(_INVALID_ARTWORK)
        encoded_size = os.fstat(stream.fileno()).st_size - stream.tell()
        if not 0 < encoded_size <= size + size // 100 + 64:
            raise ValueError(_INVALID_ARTWORK)
        encoded = stream.read(encoded_size)
        if len(encoded) != encoded_size or stream.read(1):
            raise ValueError(_INVALID_ARTWORK)

    reader = zlib.decompressobj()
    try:
        data = reader.decompress(encoded, size + 1)
    except zlib.error as error:
        raise ValueError(_INVALID_ARTWORK) from error
    if len(data) != size or not reader.eof or reader.unused_data:
        raise ValueError(_INVALID_ARTWORK)
    return data


def write_temporary_artwork(data: bytes, *, prefix: str, directory: Path | None = None) -> Path:
    if not 0 < len(data) <= _MAX_PAYLOAD_BYTES:
        raise OSError(_INVALID_ARTWORK)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=prefix, suffix=ARTWORK_SUFFIX, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(_SIGNATURE + _VERSION + _SIZE.pack(len(data)))
            stream.write(zlib.compress(data))
            stream.flush()
            os.fsync(stream.fileno())
        return temporary
    except (OSError, zlib.error):
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def write_artwork(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = write_temporary_artwork(data, prefix=".mod-artwork-", directory=path.parent)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
