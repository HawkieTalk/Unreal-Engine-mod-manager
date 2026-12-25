from __future__ import annotations

import os
import stat
from pathlib import Path

from .archive_backend import safe_relative_path
from .i18n import t


def _selected_path(relative: str) -> Path:
    try:
        path = safe_relative_path(relative)
        if path.as_posix() == relative:
            return path
    except ValueError:
        pass
    raise ValueError(t("mod_file_selection_unavailable", path=relative))


def _entry_status(path: Path) -> os.stat_result | None:
    status = path.lstat()
    if getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    return status


def _directory_identity(path: Path) -> tuple[int, int, int]:
    status = _entry_status(path)
    if status is None or not stat.S_ISDIR(status.st_mode):
        raise ValueError(str(path))
    return status.st_dev, status.st_ino, getattr(status, "st_birthtime_ns", 0)


def source_directories(root: Path, parent: Path) -> tuple[tuple[int, int, int], ...]:
    relative = parent.relative_to(root)
    return (_directory_identity(root), *(
        _directory_identity(root.joinpath(*relative.parts[:index]))
        for index in range(1, len(relative.parts) + 1)
    ))


def selectable_mod_files(source: Path) -> tuple[str, ...]:
    def walk(directory: Path):
        for child in sorted(directory.iterdir(), key=lambda path: (path.name.casefold(), path.name)):
            try:
                relative = child.relative_to(source).as_posix()
                _selected_path(relative)
            except ValueError:
                continue
            status = _entry_status(child)
            if status is None:
                continue
            if stat.S_ISDIR(status.st_mode):
                yield from walk(child)
            elif stat.S_ISREG(status.st_mode):
                yield relative

    try:
        _directory_identity(source)
        return tuple(walk(source))
    except (OSError, ValueError) as error:
        raise ValueError(t("mod_file_selection_scan_failed", path=source)) from error


def validate_selected_files(source: Path, selected_files: tuple[str, ...] | None) -> None:
    if selected_files is None:
        return
    if not isinstance(selected_files, tuple) or any(not isinstance(name, str) for name in selected_files):
        raise ValueError(t("mod_file_selection_invalid"))
    if not selected_files:
        raise ValueError(t("mod_file_selection_empty"))
    if len({os.path.normcase(name) for name in selected_files}) != len(selected_files):
        raise ValueError(t("mod_file_selection_invalid"))
    for relative in selected_files:
        path = source / _selected_path(relative)
        try:
            source_directories(source, path.parent)
            status = _entry_status(path)
            if status is None or not stat.S_ISREG(status.st_mode):
                raise ValueError(str(path))
        except (OSError, ValueError) as error:
            raise ValueError(t("mod_file_selection_unavailable", path=relative)) from error
