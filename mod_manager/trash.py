from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from math import ceil

from . import storage
from .archive_backend import safe_relative_path
from .custom_mod_settings import (
    CUSTOM_INSTALL_KEY, mod_settings_identity, owned_install_files, remap_custom_import, validate_custom_destination,
)
from .i18n import t
from .install_manifest import DEPLOYMENT_KEY
from .import_registry import directory_mods, register_directory_mod, unregister_directory_mod
from .imports import _remove_import_path
from .labels import LabelDefinition
from .mod_artwork import GALLERY_DIRECTORY, IMAGES_DIRECTORY, MOD_PREVIEW_EXTENSIONS, gallery_directory, gallery_images
from .models import ModItem, OperationItem, OperationResult
from .mod_modes import TRASH_DIRECTORY, VERSIONS_DIRECTORY, internal_mod_icon
from .mods import deactivate_mod_result
from .progress import mod_activity
from .platform_utils import hide_directory
from .storage_policy import storage_policy
from .versions import (
    detach_version_catalog, remove_inactive_version, restore_inactive_version, restore_version_catalog,
    version_catalog_entry, version_lock, version_snapshot, version_storage_path,
)

RETENTION_DAYS = 14


def remaining_days(entry: TrashEntry, now: datetime | None = None) -> int:
    seconds = (datetime.fromisoformat(entry.data["expires_at"]) - (now or utc_now())).total_seconds()
    return max(0, ceil(seconds / timedelta(days=1).total_seconds()))


def preview_path(entry: TrashEntry, cfg: dict | None = None) -> Path | None:
    for member in entry.data["files"]:
        parent = Path(member["original"]).parent
        if parent == IMAGES_DIRECTORY:
            path = _stored(entry.path, member["stored"])
            if path.is_file():
                return path
        elif parent == GALLERY_DIRECTORY:
            images = gallery_images(_stored(entry.path, member["stored"]))
            if images:
                return images[0]
    if not entry.data["files"]:
        return None
    rule = entry.data.get("mod_icon_path")
    if rule is None and cfg is not None:
        try:
            rule = _profile_config(cfg, entry).get("mod_icon_path", "")
        except ValueError:
            rule = ""
    for member in entry.data["files"]:
        if Path(member["original"]).parent in (IMAGES_DIRECTORY, GALLERY_DIRECTORY):
            continue
        path = internal_mod_icon({"mod_icon_path": rule or ""}, _stored(entry.path, member["stored"]))
        if path is not None:
            return path
    return None


@dataclass(frozen=True)
class TrashEntry:
    root: Path
    identifier: str
    data: dict
    missing: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def is_mod_version(self) -> bool:
        return self.data.get("kind") == "mod-version"

    @property
    def display_name(self) -> str:
        if self.is_mod_version:
            return t("trash_version_name", name=self.name, number=self.data["mod_version"]["number"])
        return self.name

    @property
    def path(self) -> Path:
        return self.root / TRASH_DIRECTORY / self.identifier


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink() or path.is_junction()


def _registry() -> Path:
    return storage.PROFILE_DATA_DIR / "trash-roots.json"


def trash_roots(cfg: dict) -> list[Path]:
    saved = storage.load_json(_registry(), {"roots": []})
    roots = saved.get("roots", []) if isinstance(saved, dict) else []
    roots = [value for value in roots if isinstance(value, str) and Path(value).is_absolute()]
    for profile in [cfg, *cfg.get("game_profiles", [])]:
        value = profile.get("mods_source_dir")
        if value and Path(value).expanduser().is_absolute():
            roots.append(str(Path(value).expanduser().absolute()))
    return list(dict.fromkeys(Path(value) for value in roots))


def _register_root(root: Path, cfg: dict) -> None:
    roots = trash_roots(cfg)
    if root not in roots:
        roots.append(root)
    _registry().parent.mkdir(parents=True, exist_ok=True)
    storage.save_json(_registry(), {"version": 1, "roots": [str(path) for path in roots]})


def _entry_path(root: Path, identifier: str) -> Path:
    if str(UUID(identifier)) != identifier:
        raise ValueError(t("trash_invalid_entry"))
    directory = root / TRASH_DIRECTORY
    if directory.is_symlink() or directory.is_junction():
        raise ValueError(t("trash_invalid_entry"))
    entry = directory / identifier
    if entry.is_symlink() or entry.is_junction():
        raise ValueError(t("trash_invalid_entry"))
    return entry


def _original(root: Path, relative: str) -> Path:
    relative = safe_relative_path(relative)
    if relative.parent == GALLERY_DIRECTORY:
        return gallery_directory(root, relative.name)
    path = root / relative
    if relative.parts[0].casefold() == VERSIONS_DIRECTORY:
        if len(relative.parts) not in (2, 3) or any(not _is_identifier(part) for part in relative.parts[1:]):
            raise ValueError(t("trash_invalid_entry"))
        for size in range(1, len(relative.parts) + 1):
            parent = root.joinpath(*relative.parts[:size])
            if parent.is_symlink() or parent.is_junction():
                raise ValueError(t("trash_invalid_entry"))
    if (relative.parts[0].casefold() == TRASH_DIRECTORY
            or not path.parent.resolve().is_relative_to(root.resolve())):
        raise ValueError(t("trash_invalid_entry"))
    return path


def _stored(entry: Path, relative: str) -> Path:
    relative = safe_relative_path(relative)
    if relative.parts[0] != "payload":
        raise ValueError(t("trash_invalid_entry"))
    path = entry / relative
    if not path.parent.resolve().is_relative_to(entry.resolve()):
        raise ValueError(t("trash_invalid_entry"))
    return path


def _manifest(entry: Path, data: dict) -> None:
    storage.save_json(entry / "entry.json", data)


def _is_identifier(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _validate_version_data(data: dict) -> None:
    originals = [member["original"] for member in data["files"]]
    internal = [path for path in originals if Path(path).parts[0].casefold() == VERSIONS_DIRECTORY]
    if data.get("kind") == "mod-version":
        version = data.get("mod_version")
        mod_id = data.get("mod_id")
        if (not isinstance(version, dict) or not _is_identifier(mod_id)
                or not _is_identifier(version.get("id")) or not isinstance(version.get("number"), str)
                or originals != [(Path(VERSIONS_DIRECTORY) / mod_id / version["id"]).as_posix()]):
            raise ValueError(t("trash_invalid_entry"))
    elif internal:
        catalog = data.get("version_catalog")
        if (not isinstance(catalog, dict) or not _is_identifier(catalog.get("id"))
                or internal != [(Path(VERSIONS_DIRECTORY) / catalog["id"]).as_posix()]):
            raise ValueError(t("trash_invalid_entry"))


def _validate(data: dict) -> None:
    if (not isinstance(data, dict) or data.get("version") != 1
            or not isinstance(data.get("name"), str) or not data["name"]
            or not isinstance(data.get("files"), list) or not data["files"]):
        raise ValueError(t("trash_invalid_entry"))
    safe_relative_path(data["name"])
    for member in data["files"]:
        if not isinstance(member, dict) or not all(isinstance(member.get(key), str) for key in ("original", "stored")):
            raise ValueError(t("trash_invalid_entry"))
        safe_relative_path(member["original"])
    _validate_version_data(data)
    for key in ("deleted_at", "expires_at"):
        value = datetime.fromisoformat(data[key])
        if value.tzinfo is None:
            raise ValueError(t("trash_invalid_entry"))


def list_entries(cfg: dict) -> list[TrashEntry]:
    entries = []
    for root in trash_roots(cfg):
        if _exists(root / TRASH_DIRECTORY):
            with version_lock({**cfg, "mods_source_dir": str(root)}, recover_pending=False):
                entries.extend(_list_root(cfg, root))
    return sorted(entries, key=lambda entry: entry.data["deleted_at"], reverse=True)


def _list_root(cfg: dict, root: Path) -> list[TrashEntry]:
    directory = root / TRASH_DIRECTORY
    if directory.is_symlink() or directory.is_junction():
        raise ValueError(t("trash_invalid_entry"))
    entries = []
    for path in sorted(directory.iterdir()):
        if not path.is_dir():
            continue
        path = _entry_path(root, path.name)
        data = storage.load_json(path / "entry.json", {})
        _validate(data)
        for member in data["files"]:
            _original(root, member["original"])
            _stored(path, member["stored"])
        if data.get("state") == "preparing":
            if data.get("kind") == "mod-version":
                if not _recover_version_trash(root, path, data):
                    continue
            else:
                _recover_preparing(cfg, root, path, data)
                continue
        if data.get("state") == "restored":
            _remove_import_path(path)
            continue
        if data.get("state") == "restoring":
            if _catalog_restored(root, data):
                _remove_import_path(path)
                continue
            _rollback_restore(path, data)
        missing = tuple(member["original"] for member in data["files"]
                        if not _exists(_stored(path, member["stored"])))
        if len(missing) == len(data["files"]) and data.get("state") == "trashed":
            _remove_import_path(path)
            continue
        entries.append(TrashEntry(root, path.name, data, missing))
    return entries


def _catalog_restored(root: Path, data: dict) -> bool:
    if data.get("kind") == "mod-version":
        return _version_in_catalog(root, data)
    catalog = data.get("version_catalog")
    return bool(catalog and version_catalog_entry({"mods_source_dir": str(root)}, catalog["id"]))


def _capture(cfg: dict, mod: ModItem, now: datetime) -> dict:
    state = storage.load_label_state()
    records = storage.load_mod_records()
    assignments = state.assignments.get(mod.name, [])
    identity = mod.custom_install_key or mod_settings_identity(cfg, mod.src)
    record = deepcopy(records.get(mod.name))
    if record is not None:
        entries = record.pop(CUSTOM_INSTALL_KEY, None)
        if isinstance(entries, dict) and identity in entries:
            record[CUSTOM_INSTALL_KEY] = {identity: entries[identity]}
    return {
        "version": 1, "name": mod.name, "profile_id": str(cfg.get("active_game_profile_id") or ""),
        "profile_name": (storage.active_game_profile(cfg) or {}).get("name", t("default")),
        "deleted_at": now.isoformat(), "expires_at": (now + timedelta(days=RETENTION_DAYS)).isoformat(),
        "state": "preparing", "record": record, "custom_install_key": identity,
        "mod_icon_path": cfg.get("mod_icon_path", ""),
        "definitions": {name: definition.to_record()
                        for name, definition in state.definitions.items() if name in assignments},
        "favorite": mod.name in storage.load_favorites(cfg),
        "presets": [name for name, members in storage.load_presets().items() if mod.name in members],
        "registered": mod.name.casefold() in directory_mods(cfg),
        "files": [],
    }


def _remove_metadata(cfg: dict, data: dict) -> None:
    name = data["name"]
    records = storage.load_mod_records()
    record = records.pop(name, {})
    entries = record.get(CUSTOM_INSTALL_KEY)
    if isinstance(entries, dict) and "custom_install_key" in data:
        entries.pop(data["custom_install_key"], None)
        if entries:
            records[name] = {CUSTOM_INSTALL_KEY: entries}
    storage.save_mod_records(records)
    storage.update_favorites(cfg, [name], False)
    presets = storage.load_presets()
    for members in presets.values():
        members[:] = [member for member in members if member != name]
    storage.save_presets(presets)
    unregister_directory_mod(cfg, name)


def _return_payload(root: Path, entry: Path, data: dict) -> None:
    for member in reversed(data["files"]):
        original = _original(root, member["original"])
        stored = _stored(entry, member["stored"])
        if _exists(stored):
            if _exists(original):
                raise FileExistsError(t("trash_recovery_retained", path=str(entry)))
            original.parent.mkdir(parents=True, exist_ok=True)
            stored.rename(original)


def _recover_preparing(cfg: dict, root: Path, path: Path, data: dict) -> None:
    _return_payload(root, path, data)
    entry = TrashEntry(root, path.name, data)
    pinned = _profile_config(cfg, entry)
    with storage_policy(config=pinned):
        _restore_metadata(pinned, data, data["name"])
        if data.get("version_catalog"):
            restore_version_catalog(pinned, data["version_catalog"], [])
    _remove_import_path(path)


def _version_in_catalog(root: Path, data: dict) -> bool:
    catalog = version_catalog_entry({"mods_source_dir": str(root)}, data["mod_id"])
    return catalog is not None and any(
        version["id"] == data["mod_version"]["id"] for version in catalog["versions"]
    )


def _recover_version_trash(root: Path, entry: Path, data: dict) -> bool:
    if _version_in_catalog(root, data):
        _return_payload(root, entry, data)
        _remove_import_path(entry)
        return False
    member = data["files"][0]
    original = _original(root, member["original"])
    target = _stored(entry, member["stored"])
    if _exists(original):
        if _exists(target):
            raise FileExistsError(t("trash_recovery_retained", path=str(entry)))
        original.rename(target)
    if not _exists(target):
        raise FileNotFoundError(t("trash_incomplete"))
    data["state"] = "trashed"
    _manifest(entry, data)
    return True


def _prepare_version_entry(cfg: dict, root: Path, entry: Path, mod_id: str, version: dict,
                           archive: Path, name: str, now: datetime) -> dict:
    relative = archive.resolve().relative_to(root.resolve()).as_posix()
    data = {
        "version": 1, "kind": "mod-version", "name": name,
        "profile_id": str(cfg.get("active_game_profile_id") or ""),
        "profile_name": (storage.active_game_profile(cfg) or {}).get("name", t("default")),
        "deleted_at": now.isoformat(), "expires_at": (now + timedelta(days=RETENTION_DAYS)).isoformat(),
        "state": "preparing", "mod_id": mod_id, "mod_version": deepcopy(version),
        "mod_icon_path": cfg.get("mod_icon_path", ""),
        "files": [{"original": relative, "stored": "payload/version"}],
    }
    _validate(data)
    if not _original(root, relative).is_dir():
        raise FileNotFoundError(t("trash_incomplete"))
    _register_root(root, cfg)
    entry.parent.mkdir(exist_ok=True)
    hide_directory(entry.parent)
    with TemporaryDirectory(prefix="trash-entry-", dir=root / VERSIONS_DIRECTORY) as workspace:
        staged = Path(workspace) / "entry"
        (staged / "payload").mkdir(parents=True)
        _manifest(staged, data)
        staged.rename(entry)
    return data


def trash_version(cfg: dict, mod: ModItem, version_id: str, now: datetime | None = None) -> None:
    root = Path(cfg["mods_source_dir"]).expanduser().absolute()
    with version_lock(cfg):
        catalog = version_snapshot(cfg, mod)
        if catalog is None or catalog["active"] == version_id:
            raise ValueError(t("trash_only_inactive_version"))
        version = next((item for item in catalog["versions"] if item["id"] == version_id), None)
        if version is None:
            raise ValueError(t("version_not_found"))
        entry = _entry_path(root, str(uuid4()))
        archive = version_storage_path(cfg, catalog["id"]) / version_id
        data = _prepare_version_entry(cfg, root, entry, catalog["id"], version, archive, mod.name, now or utc_now())
        try:
            archive.rename(_stored(entry, data["files"][0]["stored"]))
            remove_inactive_version(cfg, catalog["id"], version_id)
        except Exception:
            _recover_version_trash(root, entry, data)
            raise
        data["state"] = "trashed"
        _manifest(entry, data)


def trash_replaced_version(cfg: dict, mod_id: str, version: dict, archive_path: Path, mod_name: str,
                           *, identifier: str) -> None:
    root = Path(cfg["mods_source_dir"]).expanduser().absolute()
    with version_lock(cfg):
        entry = _entry_path(root, identifier)
        if entry.exists():
            data = storage.load_json(entry / "entry.json", {})
            _validate(data)
            if data.get("mod_id") != mod_id or data.get("mod_version") != version:
                raise ValueError(t("trash_invalid_entry"))
            if data["state"] == "trashed":
                return
            if data["state"] != "preparing":
                raise ValueError(t("trash_invalid_entry"))
        else:
            data = _prepare_version_entry(cfg, root, entry, mod_id, version, archive_path, mod_name, utc_now())
        if not _recover_version_trash(root, entry, data):
            raise ValueError(t("version_catalog_conflict"))


def _restore_metadata(cfg: dict, data: dict, name: str) -> None:
    existing_definitions = storage.load_label_definitions()
    if data.get("record") is not None:
        records = storage.load_mod_records()
        record = {**data["record"], "state": "uninstalled"}
        entries = dict(records.get(name, {}).get(CUSTOM_INSTALL_KEY, {}))
        restored = {move["stored"]: Path(move["original"]).name for move in data.get("restore_moves", [])}
        names = {Path(member["original"]).name: restored[member["stored"]] for member in data["files"]
                 if member["stored"] in restored and Path(member["original"]).parent == Path(".")}
        for identity, settings in record.get(CUSTOM_INSTALL_KEY, {}).items():
            settings = deepcopy(settings)
            remap_custom_import(settings, names)
            if data["state"] == "restoring":
                settings.pop("copies", None)
                settings.pop(DEPLOYMENT_KEY, None)
            entries[Path(identity).with_name(name).as_posix()] = settings
        if entries:
            record[CUSTOM_INSTALL_KEY] = entries
        records[name] = record
        storage.save_mod_records(records)
    state = storage.load_label_state()
    for label, definition in data.get("definitions", {}).items():
        if state.canonical_name(label) not in existing_definitions:
            state.definitions[label] = LabelDefinition.from_record(definition)
    storage.save_label_state(state)
    if data.get("favorite"):
        storage.update_favorites(cfg, [name], True)
    presets = storage.load_presets()
    for preset in data.get("presets", []):
        if preset in presets and name not in presets[preset]:
            presets[preset].append(name)
    storage.save_presets(presets)
    if data.get("registered"):
        register_directory_mod(cfg, name)


def trash_mod(cfg: dict, mod: ModItem, now: datetime | None = None) -> None:
    with version_lock(cfg):
        _trash_mod(cfg, mod, now)


def _trash_mod(cfg: dict, mod: ModItem, now: datetime | None) -> None:
    root = Path(cfg["mods_source_dir"]).expanduser().absolute()
    now = now or utc_now()
    if mod.custom_settings.mode == "custom":
        validate_custom_destination(mod)
        destinations = owned_install_files(mod)
        game = mod.dest.parent.resolve()
    else:
        folder = str(cfg.get("game_mods_dir") or "").strip()
        game = Path(folder).expanduser().resolve()
        if folder and (game.is_relative_to(root.resolve()) or root.resolve().is_relative_to(game)):
            raise ValueError(t("trash_destination_invalid"))
        destinations = owned_install_files(mod) if folder else ()
    if destinations:
        for member in destinations:
            parent = member.dest.absolute().parent.resolve()
            if (not parent.is_relative_to(game) or parent.is_relative_to(root.resolve())
                    or parent / member.dest.name == root.resolve()):
                raise ValueError(t("trash_destination_invalid"))
    with storage_policy(config=cfg):
        data = _capture(cfg, mod, now)
        paths = list(dict.fromkeys(member.src.absolute() for member in mod.install_files))
        catalog = version_snapshot(cfg, mod)
        if catalog:
            data["version_catalog"] = catalog
            history = version_storage_path(cfg, catalog["id"])
            if _exists(history):
                paths.append(root / history.relative_to(root.resolve()))
        legacy = (root / IMAGES_DIRECTORY / (mod.name + extension) for extension in MOD_PREVIEW_EXTENSIONS)
        paths.extend(path for path in legacy if _exists(path))
        gallery = root / GALLERY_DIRECTORY / mod.name
        if _exists(gallery):
            paths.append(gallery_directory(root, mod.name))
        for index, path in enumerate(paths):
            relative = path.relative_to(root).as_posix()
            _original(root, relative)
            if not _exists(path):
                raise FileNotFoundError(str(path))
            data["files"].append({"original": relative, "stored": f"payload/{index}"})
        _register_root(root, cfg)
        entry = _entry_path(root, str(uuid4()))
        (entry / "payload").mkdir(parents=True)
        try:
            hide_directory(entry.parent)
            _manifest(entry, data)
        except Exception:
            _remove_import_path(entry)
            raise
        try:
            if any(_exists(member.dest) for member in destinations):
                result = deactivate_mod_result(mod)
                if not result.success:
                    raise OSError(result.message)
            for member in data["files"]:
                original = _original(root, member["original"])
                target = _stored(entry, member["stored"])
                original.rename(target)
            _remove_metadata(cfg, data)
            if catalog:
                detach_version_catalog(cfg, catalog["id"])
            data["state"] = "trashed"
            _manifest(entry, data)
        except Exception:
            _return_payload(root, entry, data)
            _restore_metadata(cfg, data, mod.name)
            if catalog:
                restore_version_catalog(cfg, catalog, [])
            _remove_import_path(entry)
            raise


def trash_mods(cfg: dict, mods: list[ModItem]) -> OperationResult:
    items = []
    for mod in mods:
        with mod_activity("progress_updating", (mod.name,)) as activity:
            try:
                trash_mod(cfg, mod)
                item = OperationItem(mod.name, "trashed", True, t("trash_moved"))
            except (OSError, ValueError) as error:
                item = OperationItem(mod.name, "trashed", False, str(error))
            items.append(item)
            activity.append(item)
    return OperationResult(tuple(items))


def _profile_config(cfg: dict, entry: TrashEntry) -> dict:
    pinned = deepcopy(cfg)
    identifier = entry.data["profile_id"]
    profile = next((value for value in cfg.get("game_profiles", []) if value.get("id") == identifier), None)
    if identifier:
        if profile is None or Path(profile.get("mods_source_dir") or "").expanduser().absolute() != entry.root:
            raise ValueError(t("trash_profile_unavailable"))
        pinned.update(profile)
        pinned["active_game_profile_id"] = identifier
    elif Path(cfg.get("mods_source_dir") or "").expanduser().absolute() != entry.root:
        raise ValueError(t("trash_profile_unavailable"))
    if not entry.root.is_dir():
        raise ValueError(t("trash_profile_unavailable"))
    return pinned


def _restore_targets(entry: TrashEntry, name: str) -> list[tuple[Path, Path]]:
    safe_relative_path(name)
    if Path(name).name != name or name.casefold() in ("images", TRASH_DIRECTORY, VERSIONS_DIRECTORY):
        raise ValueError(t("trash_invalid_entry"))
    targets = []
    for member in entry.data["files"]:
        original = Path(member["original"])
        if name != entry.name and original.parts[0] != VERSIONS_DIRECTORY:
            if original.parent == GALLERY_DIRECTORY:
                original = original.with_name(name)
            elif original.parent == IMAGES_DIRECTORY:
                original = original.with_name(name + original.name[len(entry.name):])
            elif len(entry.data["files"]) > 1 and original.name != entry.name:
                original = original.with_name(Path(name).stem + original.suffix)
            else:
                original = original.with_name(name)
        targets.append((_stored(entry.path, member["stored"]), _original(entry.root, original.as_posix())))
    if len({os.path.normcase(str(target)) for _source, target in targets}) != len(targets):
        raise ValueError(t("trash_invalid_entry"))
    return targets


def restore_conflicts(entry: TrashEntry, name: str | None = None) -> list[Path]:
    if entry.is_mod_version:
        return []
    return [target for _source, target in _restore_targets(entry, name or entry.name) if _exists(target)]


def _rollback_restore(path: Path, data: dict) -> None:
    for move in reversed(data.get("restore_moves", [])):
        original = _original(path.parent.parent, move["original"])
        stored = _stored(path, move["stored"])
        if not _exists(stored) and _exists(original):
            original.rename(stored)
    data["state"] = "trashed"
    data.pop("restore_moves", None)
    _manifest(path, data)


def restore_entry(cfg: dict, entry: TrashEntry, name: str | None = None) -> None:
    with version_lock({**cfg, "mods_source_dir": str(entry.root)}):
        path = _entry_path(entry.root, entry.identifier)
        data = storage.load_json(path / "entry.json", {})
        _validate(data)
        if data.get("state") != "trashed":
            raise ValueError(t("trash_invalid_entry"))
        _restore_entry(cfg, TrashEntry(entry.root, entry.identifier, data, entry.missing), name)


def _restore_entry(cfg: dict, entry: TrashEntry, name: str | None) -> None:
    _validate(entry.data)
    pinned = _profile_config(cfg, entry)
    if entry.is_mod_version:
        if name and name != entry.name:
            raise ValueError(t("trash_version_restore_name"))
        if version_catalog_entry(pinned, entry.data["mod_id"]) is None:
            raise ValueError(t("trash_version_parent_unavailable"))
    name = name or entry.name
    targets = _restore_targets(entry, name)
    if entry.missing or any(not _exists(source) for source, _target in targets):
        raise FileNotFoundError(t("trash_incomplete"))
    if any(_exists(target) for _source, target in targets):
        raise FileExistsError(t("trash_restore_conflict"))
    data = deepcopy(entry.data)
    data["state"] = "restoring"
    data["restore_moves"] = [{"stored": source.relative_to(entry.path).as_posix(),
                              "original": target.relative_to(entry.root).as_posix()} for source, target in targets]
    _manifest(entry.path, data)
    with storage_policy(config=pinned):
        try:
            for source, target in targets:
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
            if entry.is_mod_version:
                restore_inactive_version(pinned, data["mod_id"], data["mod_version"])
            else:
                _restore_metadata(pinned, data, name)
                if data.get("version_catalog"):
                    moves = [(entry.root / member["original"], target)
                             for member, (_source, target) in zip(data["files"], targets, strict=True)]
                    restore_version_catalog(pinned, data["version_catalog"], moves)
        except Exception:
            try:
                if not entry.is_mod_version:
                    key = data.get("custom_install_key")
                    if key:
                        key = Path(key).with_name(name).as_posix()
                    _remove_metadata(pinned, {**data, "name": name, "custom_install_key": key})
            finally:
                _rollback_restore(entry.path, data)
            raise
    data["state"] = "restored"
    _manifest(entry.path, data)
    _remove_import_path(entry.path)


def delete_entry(entry: TrashEntry) -> None:
    with version_lock({"mods_source_dir": str(entry.root)}, recover_pending=False):
        path = _entry_path(entry.root, entry.identifier)
        if path.exists():
            _remove_import_path(path)


def purge_entries(cfg: dict, identifiers: set[str] | None = None, *, expired_only=False,
                  now: datetime | None = None) -> OperationResult:
    now = now or utc_now()
    results = []
    for entry in list_entries(cfg):
        if identifiers is not None and entry.identifier not in identifiers:
            continue
        if expired_only and (entry.data.get("state") != "trashed"
                             or datetime.fromisoformat(entry.data["expires_at"]) > now):
            continue
        try:
            delete_entry(entry)
            results.append(OperationItem(entry.display_name, "deleted", True, t("trash_deleted")))
        except OSError as error:
            results.append(OperationItem(entry.display_name, "deleted", False, str(error)))
    return OperationResult(tuple(results))
