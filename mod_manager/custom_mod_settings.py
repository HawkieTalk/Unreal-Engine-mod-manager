from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from .archive_backend import safe_relative_path
from .i18n import t
from .mod_file_selection import validate_selected_files
from .mod_modes import MOD_MODES, RESERVED_MOD_DIRECTORIES
from .platform_utils import is_junction
from .storage_policy import current_policy, storage_policy

if TYPE_CHECKING:
    from .models import ModFile, ModItem


CUSTOM_INSTALL_KEY = "custom_install"
CUSTOM_IMPORT_KEY = "archive_import"


@dataclass(frozen=True)
class ModInstallSettings:
    mode: str = "automatic"
    folder: str = ""
    install_mode: str = ""
    display_name: str = ""
    layout: str = "folder"
    selected_files: tuple[str, ...] | None = None

    @property
    def installation(self) -> tuple[str, str, str, str, tuple[str, ...] | None]:
        if self.mode == "automatic":
            return self.mode, "", "", "folder", self.selected_files
        return self.mode, self.folder, self.install_mode, self.layout, self.selected_files


@dataclass(frozen=True)
class CustomImport:
    mode: str
    source_root: str
    targets: tuple[str, ...]

    @property
    def is_directory(self) -> bool:
        return self.mode == "directories"

    @property
    def record_key(self) -> str:
        return (Path(self.source_root) / self.targets[0]).as_posix()


def _import_source(cfg: dict) -> str:
    return os.path.normcase(str(Path(cfg["mods_source_dir"]).expanduser().resolve()))


def imported_mod_key(cfg: dict, identity: str) -> str:
    return (Path(_import_source(cfg)) / identity).as_posix()


def _valid_targets(targets: tuple[str, ...]) -> bool:
    if not targets or any(not isinstance(target, str) for target in targets):
        return False
    try:
        if any(safe_relative_path(target).name != target for target in targets):
            return False
    except ValueError:
        return False
    folded = {target.casefold() for target in targets}
    return len(folded) == len(targets) and not folded.intersection(RESERVED_MOD_DIRECTORIES)


def custom_imports(cfg: dict, records: dict) -> tuple[CustomImport, ...]:
    if not cfg.get("mods_source_dir"):
        return ()
    root = _import_source(cfg)
    result = []
    for name in records:
        key = (Path(root) / name).as_posix()
        entry = custom_record(records, name, key)
        metadata = entry.get(CUSTOM_IMPORT_KEY)
        if not isinstance(metadata, dict) or metadata.get("source_root") != root:
            continue
        mode, targets = metadata.get("mode"), metadata.get("targets")
        if (mode not in MOD_MODES or not isinstance(targets, list) or not _valid_targets(tuple(targets))
                or targets[0] != name or (mode == "directories" and len(targets) != 1)):
            continue
        result.append(CustomImport(mode, root, tuple(targets)))
    return tuple(result)


def custom_import_targets(cfg: dict) -> tuple[tuple[str, ...], ...]:
    return tuple(item.targets for item in custom_imports(cfg, load_install_records(cfg)))


def register_custom_import(
    cfg: dict, name: str, targets: tuple[str, ...], mod_mode: str, *, replace_existing: bool = False,
) -> None:
    from .storage import load_mod_records, save_mod_records

    if mod_mode not in MOD_MODES or not _valid_targets(targets) or targets[0] != name:
        raise ValueError(t("custom_mod_invalid_settings"))
    root = Path(_import_source(cfg))
    folder = (root / name).is_dir()
    if (folder != (mod_mode == "directories") or (folder and len(targets) != 1)
            or (not folder and not all((root / target).is_file() for target in targets))):
        raise ValueError(t("custom_mod_invalid_settings"))

    with storage_policy(config=cfg):
        records = load_mod_records()
        imported = CustomImport(mod_mode, str(root), targets)
        folded = {target.casefold() for target in targets}
        for existing in custom_imports(cfg, records):
            if folded.intersection(target.casefold() for target in existing.targets) and existing != imported:
                raise ValueError(t("custom_import_group_conflict", name=name))

        record = records.setdefault(name, {})
        entries = record.get(CUSTOM_INSTALL_KEY)
        if not isinstance(entries, dict):
            entries = record[CUSTOM_INSTALL_KEY] = {}
        key = imported.record_key
        entry = entries.get(key)
        if not isinstance(entry, dict) and replace_existing:
            entry = entries.pop(name, None)
        if not isinstance(entry, dict):
            entry = {}
        entries[key] = entry
        if not replace_existing and "mode" not in entry:
            method = "copy" if str(cfg.get("install_mode") or "").strip().lower() == "copy" else "link"
            game_folder = cfg.get("game_mods_dir") or ""
            if game_folder:
                game_folder = str(Path(game_folder).expanduser().absolute())
            initial = validate_mod_settings(cfg, ModInstallSettings("custom", game_folder, method))
            entry.update({"mode": initial.mode, "folder": initial.folder, "install_mode": initial.install_mode})
        entry[CUSTOM_IMPORT_KEY] = {
            "mode": imported.mode, "targets": list(imported.targets), "source_root": imported.source_root,
        }
        save_mod_records(records, sync_legacy=False)


def remap_custom_import(entry: dict, names: dict[str, str]) -> None:
    metadata = entry.get(CUSTOM_IMPORT_KEY)
    if isinstance(metadata, dict) and isinstance(metadata.get("targets"), list):
        metadata["targets"] = [
            names.get(target, target) if isinstance(target, str) else target for target in metadata["targets"]
        ]


def mod_settings_identity(cfg: dict, source: Path) -> str:
    root = Path(cfg.get("mods_source_dir") or "").expanduser().absolute()
    return source.absolute().relative_to(root).as_posix()


def mod_record_key(cfg: dict, source: Path, records: dict) -> str:
    relative = mod_settings_identity(cfg, source)
    imported = imported_mod_key(cfg, relative) if cfg.get("mods_source_dir") else relative
    if custom_record(records, source.name, imported).get(CUSTOM_IMPORT_KEY):
        return imported
    return relative


def custom_record(records: dict, name: str, identity: str) -> dict:
    entries = records.get(name, {}).get(CUSTOM_INSTALL_KEY)
    entry = entries.get(identity) if isinstance(entries, dict) else None
    return entry if isinstance(entry, dict) else {}


def record_settings(entry: dict) -> ModInstallSettings:
    mode, folder, method = (entry.get(key) for key in ("mode", "folder", "install_mode"))
    display_name = entry.get("display_name")
    layout = entry.get("layout")
    selected = entry.get("selected_files")
    if "selected_files" in entry:
        selected = tuple(selected) if isinstance(selected, list) and all(
            isinstance(name, str) for name in selected
        ) else ()
    return ModInstallSettings(
        "custom" if mode == "custom" else "automatic",
        folder if isinstance(folder, str) else "",
        method if method in ("link", "copy") else "",
        display_name.strip() if isinstance(display_name, str) else "",
        layout if layout in ("folder", "contents") else "folder",
        selected,
    )


def copy_receipts(entry: dict) -> tuple[tuple[str, tuple[int, int]], ...]:
    copies = entry.get("copies")
    if not isinstance(copies, dict):
        return ()
    return tuple(sorted(
        (leaf, tuple(identity)) for leaf, identity in copies.items()
        if leaf not in ("", ".", "..") and Path(leaf).name == leaf
        and isinstance(identity, list) and len(identity) == 2 and all(type(part) is int for part in identity)
    ))


def load_install_records(cfg: dict) -> dict:
    from .storage import load_mod_records

    with storage_policy(config=cfg, strict=current_policy().strict):
        return load_mod_records()


def _resolve_folder(folder: str, source_root: Path) -> Path:
    path = Path(folder.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError(t("custom_mod_invalid_folder"))
    try:
        path = path.resolve()
        source_root = source_root.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError(t("custom_mod_invalid_folder")) from error
    if not path.is_dir() or path.is_relative_to(source_root) or source_root.is_relative_to(path):
        raise ValueError(t("custom_mod_invalid_folder"))
    return path


def validate_mod_settings(cfg: dict, settings: ModInstallSettings) -> ModInstallSettings:
    if (settings.mode not in ("automatic", "custom") or not isinstance(settings.folder, str)
            or not isinstance(settings.display_name, str) or len(settings.display_name.splitlines()) > 1
            or settings.layout not in ("folder", "contents")):
        raise ValueError(t("custom_mod_invalid_settings"))
    if settings.mode == "automatic":
        if settings.install_mode not in ("", "link", "copy"):
            raise ValueError(t("custom_mod_invalid_settings"))
        return settings
    if settings.install_mode not in ("link", "copy"):
        raise ValueError(t("custom_mod_invalid_settings"))
    root = Path(cfg.get("mods_source_dir") or "").expanduser()
    return replace(settings, folder=str(_resolve_folder(settings.folder, root)),
                   display_name=settings.display_name.strip())


def validate_custom_destination(mod: ModItem) -> None:
    if mod.custom_settings.mode != "custom":
        return
    folder = Path(mod.custom_settings.folder)
    if (mod.custom_source_root is None or mod.custom_settings.install_mode not in ("link", "copy")
            or mod.copy_install != (mod.custom_settings.install_mode == "copy")):
        raise ValueError(t("custom_mod_invalid_settings"))
    if _resolve_folder(mod.custom_settings.folder, mod.custom_source_root) != folder:
        raise ValueError(t("custom_mod_folder_changed"))
    for member in mod.install_files:
        source = member.src.resolve()
        if (member.dest.parent != folder or source.is_relative_to(folder)
                or member.is_dir and folder.is_relative_to(source)):
            raise ValueError(t("custom_mod_folder_changed"))


def validate_saved_mod_settings(cfg: dict | None, records: dict, mod: ModItem) -> None:
    if cfg is None or (not cfg.get("active_game_profile_id") and not mod.custom_mod_mode):
        return
    try:
        identity = mod_record_key(cfg, mod.src, records)
    except ValueError as error:
        raise ValueError(t("custom_mod_settings_changed")) from error
    settings = record_settings(custom_record(records, mod.name, identity))
    if settings.installation != mod.custom_settings.installation:
        raise ValueError(t("custom_mod_settings_changed"))


def _resolved_link_identity(path: Path) -> str:
    resolved = str(path.resolve())
    if os.name == "nt":
        if resolved.startswith("\\\\?\\UNC\\"):
            resolved = "\\\\" + resolved[8:]
        else:
            resolved = resolved.removeprefix("\\\\?\\")
    return os.path.normcase(resolved)


def is_link_to(destination: Path, source: Path) -> bool:
    if not (destination.is_symlink() or is_junction(destination)):
        return False
    try:
        target = destination.parent / os.readlink(destination)
        return _resolved_link_identity(target) == _resolved_link_identity(source)
    except (OSError, RuntimeError, ValueError):
        return False


def path_identity(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return None
    return stat.st_dev, stat.st_ino


def _matches_copy_identity(path: Path, identity: tuple[int, int]) -> bool:
    return not path.is_symlink() and not is_junction(path) and path_identity(path) == identity


def owned_install_files(mod: ModItem) -> tuple[ModFile, ...]:
    from .install_manifest import legacy_owned_files, verified_deployment_files

    try:
        return tuple(dict.fromkeys((*verified_deployment_files(mod), *legacy_owned_files(mod))))
    except (OSError, RuntimeError, ValueError):
        return ()


def save_mod_settings(cfg: dict, mod: ModItem, settings: ModInstallSettings) -> None:
    from .install_transaction import deployment_lock
    from .mods import discover_mods
    from .storage import load_mod_records, save_mod_records

    if not cfg.get("active_game_profile_id") and not mod.custom_mod_mode:
        raise ValueError(t("custom_mod_settings_changed"))
    settings = validate_mod_settings(cfg, settings)
    if (settings.layout == "contents" or settings.selected_files is not None) and not mod.is_dir:
        raise ValueError(t("custom_mod_invalid_settings"))
    with deployment_lock, storage_policy(config=cfg):
        current = next((item for item in discover_mods(cfg) if item.src == mod.src), None)
        if current is None or current.custom_settings != mod.custom_settings:
            raise ValueError(t("custom_mod_settings_changed"))
        previous = current.custom_settings
        if settings.mode == "automatic":
            settings = replace(settings, folder=settings.folder or previous.folder,
                               install_mode=settings.install_mode or previous.install_mode,
                               display_name=previous.display_name)
        if settings == previous:
            return
        installation_changed = settings.installation != previous.installation
        if installation_changed:
            if current.has_installation or owned_install_files(current) or _has_recorded_copies(current):
                raise ValueError(t("custom_mod_uninstall_first"))
        if settings.selected_files != previous.selected_files or not current.has_installation:
            validate_selected_files(current.src, settings.selected_files)
        records = load_mod_records()
        record = records.setdefault(current.name, {})
        entries = record.get(CUSTOM_INSTALL_KEY)
        if not isinstance(entries, dict):
            entries = record[CUSTOM_INSTALL_KEY] = {}
        identity = mod_record_key(cfg, current.src, records)
        entry = entries.setdefault(identity, {})
        if not isinstance(entry, dict):
            entry = entries[identity] = {}
        if installation_changed:
            entry.pop("copies", None)
            entry.pop("deployment", None)
        entry.update({
            "mode": settings.mode, "folder": settings.folder, "install_mode": settings.install_mode,
            "layout": settings.layout,
        })
        if settings.selected_files is None:
            entry.pop("selected_files", None)
        else:
            entry["selected_files"] = list(settings.selected_files)
        if settings.display_name:
            entry["display_name"] = settings.display_name
        else:
            entry.pop("display_name", None)
        save_mod_records(records, sync_legacy=False)


def _has_recorded_copies(mod: ModItem) -> bool:
    if not mod.custom_copies:
        return False
    validate_custom_destination(mod)
    folder = Path(mod.custom_settings.folder)
    return any(_matches_copy_identity(folder / leaf, identity) for leaf, identity in mod.custom_copies)


def update_copy_receipts(mod: ModItem, updates: dict[str, tuple[int, int] | None]) -> None:
    from .storage import load_mod_records, save_mod_records

    if not updates:
        return
    records = load_mod_records()
    entry = custom_record(records, mod.name, mod.custom_install_key)
    if record_settings(entry).installation != mod.custom_settings.installation:
        raise ValueError(t("custom_mod_settings_changed"))
    copies = dict(copy_receipts(entry))
    for name, identity in updates.items():
        if identity is None:
            copies.pop(name, None)
        else:
            copies[name] = identity
    if copies:
        entry["copies"] = {name: list(identity) for name, identity in copies.items()}
    else:
        entry.pop("copies", None)
    save_mod_records(records, sync_legacy=False)
