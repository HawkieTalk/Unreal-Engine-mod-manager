from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re

from .artwork import ARTWORK_SUFFIX, write_artwork
from .i18n import t


_LABEL_ICON_REFERENCE = re.compile(r"label-icons/[a-f0-9]{64}(?:[.]png|" + re.escape(ARTWORK_SUFFIX) + ")")


def validate_icon_reference(value: str) -> str:
    if not isinstance(value, str) or (value and not _LABEL_ICON_REFERENCE.fullmatch(value)):
        raise ValueError(t("label_icon_invalid"))
    return value


def icon_path(reference: str) -> Path | None:
    from . import storage

    validate_icon_reference(reference)
    if not reference:
        return None
    root = storage.PROFILE_DATA_DIR
    candidate = root / reference
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise ValueError(t("label_icon_invalid"))
    return candidate


def store_icon(data: bytes) -> str:
    reference = f"label-icons/{sha256(data).hexdigest()}{ARTWORK_SUFFIX}"
    write_artwork(icon_path(reference), data)
    return reference
