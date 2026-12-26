from __future__ import annotations

import os
import stat
from pathlib import Path

from .artwork import ARTWORK_SUFFIX, read_artwork, write_artwork, write_temporary_artwork
from .i18n import t
from .mod_modes import internal_mod_icon
from .platform_utils import is_junction


IMAGE_EXTENSIONS = (".png", ".gif", ".jpg", ".jpeg", ".bmp", ".webp", ".ppm", ".pgm")
MOD_PREVIEW_EXTENSIONS = (ARTWORK_SUFFIX, *IMAGE_EXTENSIONS)
IMAGES_DIRECTORY = Path("images")
GALLERY_DIRECTORY = IMAGES_DIRECTORY / ".gallery"


def _source_root(cfg: dict) -> Path:
    source = cfg.get("mods_source_dir")
    if not source or not str(source).strip():
        raise ValueError(t("mod_artwork_path_invalid"))
    return Path(source).expanduser()


def _validate_mod_name(name: str) -> None:
    if not name or name in (".", "..") or any(character in name for character in "/\\:\0"):
        raise ValueError(t("mod_artwork_path_invalid"))


def _require_directory(path: Path) -> None:
    if path.is_symlink() or is_junction(path) or (path.exists() and not path.is_dir()):
        raise ValueError(t("mod_artwork_path_invalid"))


def gallery_directory(root: Path, name: str) -> Path:
    _validate_mod_name(name)
    directory = root / GALLERY_DIRECTORY / name
    for candidate in (root / IMAGES_DIRECTORY, directory.parent, directory):
        _require_directory(candidate)
    return directory


def gallery_images(directory: Path) -> tuple[Path, ...]:
    entries = []
    try:
        _require_directory(directory)
        for path in directory.iterdir():
            if (path.suffix == ARTWORK_SUFFIX and path.stem.isascii() and path.stem.isdecimal()
                    and not path.is_symlink() and path.is_file()):
                entries.append(path)
    except (OSError, ValueError):
        return ()
    return tuple(sorted(entries, key=lambda path: (int(path.stem), path.name)))


def _external_cover(root: Path, name: str) -> Path | None:
    for extension in MOD_PREVIEW_EXTENSIONS:
        candidate = root / IMAGES_DIRECTORY / f"{name}{extension}"
        if candidate.is_file():
            return candidate
    return None


def mod_image_paths(cfg: dict, mod_name: str) -> tuple[Path, ...]:
    try:
        root = _source_root(cfg)
        _validate_mod_name(mod_name)
        cover = _external_cover(root, mod_name)
    except (OSError, ValueError):
        return ()
    slides = ()
    try:
        if (root / GALLERY_DIRECTORY / mod_name).is_dir():
            slides = gallery_images(gallery_directory(root, mod_name))
    except (OSError, ValueError):
        pass
    if cover is not None:
        return (cover, *slides)
    if slides:
        return slides
    icon = internal_mod_icon(cfg, root / mod_name)
    return (icon,) if icon is not None else ()


def mod_image_path(cfg: dict, mod_name: str) -> Path | None:
    return next(iter(mod_image_paths(cfg, mod_name)), None)


def mod_image_identity(cfg: dict, mod_name: str, path: Path) -> tuple[int, int, int, int] | None:
    target = Path(path)
    if not _is_external_mod_image(cfg, mod_name, target):
        return None
    try:
        metadata = target.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(metadata.st_mode):
        return None
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns


def _is_external_mod_image(cfg: dict, mod_name: str, path: Path) -> bool:
    try:
        root = _source_root(cfg)
        _validate_mod_name(mod_name)
        _require_directory(root / IMAGES_DIRECTORY)
        cover = _external_cover(root, mod_name)
        if cover == path:
            return True
        return path in gallery_images(gallery_directory(root, mod_name))
    except (OSError, ValueError):
        return False


def is_external_mod_image(cfg: dict, mod_name: str, path: Path | None) -> bool:
    return path is not None and mod_image_identity(cfg, mod_name, path) is not None


def remove_mod_image(
    cfg: dict, mod_name: str, path: Path, identity: tuple[int, int, int, int] | None,
) -> tuple[bool, str]:
    target = Path(path)
    current = mod_image_identity(cfg, mod_name, target)
    if identity is None or current is None or current != identity:
        return False, t("mod_image_remove_stale")
    try:
        target.unlink()
    except OSError as exc:
        return False, str(exc)
    return True, target.name


def _source_bytes(src: Path | bytes) -> bytes:
    return (read_artwork(src) or src.read_bytes()) if isinstance(src, Path) else src


def _cover_path(root: Path, mod_name: str) -> Path:
    _validate_mod_name(mod_name)
    _require_directory(root / IMAGES_DIRECTORY)
    return root / IMAGES_DIRECTORY / f"{mod_name}{ARTWORK_SUFFIX}"


def import_mod_image(cfg: dict, mod_name: str, src: Path | bytes) -> tuple[bool, str]:
    try:
        destination = _cover_path(_source_root(cfg), mod_name)
        write_artwork(destination, _source_bytes(src))
    except (OSError, ValueError) as exc:
        return False, str(exc)
    return True, destination.name


def append_mod_image(cfg: dict, mod_name: str, src: Path | bytes) -> tuple[bool, str]:
    try:
        directory = gallery_directory(_source_root(cfg), mod_name)
        data = _source_bytes(src)
        directory.mkdir(parents=True, exist_ok=True)
        existing = gallery_images(directory)
        index = int(existing[-1].stem) + 1 if existing else 1
        temporary = write_temporary_artwork(data, prefix=".mod-artwork-", directory=directory)
        try:
            while True:
                destination = directory / f"{index}{ARTWORK_SUFFIX}"
                try:
                    if os.name == "nt":
                        temporary.rename(destination)
                    else:
                        os.link(temporary, destination)
                    break
                except FileExistsError:
                    index += 1
        finally:
            temporary.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        return False, str(exc)
    return True, destination.name


def replace_mod_cover(cfg: dict, mod_name: str, src: Path | bytes) -> tuple[bool, str]:
    try:
        root = _source_root(cfg)
        destination = _cover_path(root, mod_name)
        if _external_cover(root, mod_name) is None:
            gallery = gallery_images(gallery_directory(root, mod_name))
            if gallery:
                destination = gallery[0]
        write_artwork(destination, _source_bytes(src))
    except (OSError, ValueError) as exc:
        return False, str(exc)
    return True, destination.name
