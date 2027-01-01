from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from . import storage
from .archive_backend import safe_relative_path
from .i18n import t
from .install_manifest import path_key, path_token
from .install_transaction import deployment_lock
from .mod_modes import RESERVED_MOD_DIRECTORIES, VERSIONS_DIRECTORY
from .models import ModItem
from .storage_policy import storage_policy

DEFAULT_VERSION = "1.0.0"
LEGACY_VERSION_ID = "legacy"
VERSION_STATUSES = ("", "working", "issues", "crashes")
VERSION_PATTERN = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z")
_TRAILING_VERSION = re.compile(
    r"(?:(?P<open>\(|\[))?(?P<number>v?[0-9]+(?P<separator>[._-])[0-9]+(?P=separator)[0-9]+|v(?P<compact>[0-9]{3}))(?P<close>\)|\])?\Z",
    re.IGNORECASE,
)
_locked_roots = set()


@dataclass(frozen=True)
class ModVersion:
    id: str
    number: str
    status: str
    active: bool


def normalize_version(value: str) -> str:
    value = value.strip()
    if value[:1].casefold() == "v":
        value = value[1:]
    if len(value) > 64 or VERSION_PATTERN.fullmatch(value) is None:
        raise ValueError(t("version_invalid_number"))
    return ".".join(str(int(part)) for part in value.split("."))


def detect_version_from_name(name: str, *, is_file: bool = False) -> str | None:
    candidate = Path(name).name
    if is_file:
        stem, suffix = os.path.splitext(candidate)
        if re.fullmatch(r"\.[A-Za-z][A-Za-z0-9]*", suffix):
            candidate = stem
    match = _TRAILING_VERSION.search(candidate)
    if match is None:
        return None
    opening, closing = match.group("open"), match.group("close")
    if opening and closing and (opening, closing) not in (("(", ")"), ("[", "]")):
        return None
    if bool(opening) != bool(closing):
        return None
    prefix = candidate[:match.start()]
    compact = match.group("compact")
    value = match.group("number")
    if prefix:
        if opening is None and (
            prefix[-1] not in " -_" or not prefix[:-1].strip()
            or prefix[-1] in "-_" and prefix[-2:-1].isdigit()
        ):
            return None
    elif not value[:1].casefold() == "v":
        return None
    if re.fullmatch(r"[0-9]{4}[._-][0-9]{1,2}[._-][0-9]{1,2}", value):
        return None
    try:
        if compact:
            value = f"{compact[0]}.{compact[1]}.{compact[2]}"
        else:
            value = value.replace(match.group("separator"), ".")
        return normalize_version(value)
    except ValueError:
        return None


def _version_key(number: str) -> tuple[int, ...]:
    return tuple(map(int, number.split(".")))


def source_root(cfg: dict) -> Path:
    if not cfg.get("mods_source_dir"):
        raise ValueError(t("version_unsafe_storage"))
    return Path(cfg["mods_source_dir"]).expanduser().resolve()


def _safe_directory(path: Path, *, create: bool = False) -> Path:
    if create:
        path.mkdir(exist_ok=True)
    token = path_token(path)
    if token is not None and token[2] != "dir":
        raise ValueError(t("version_unsafe_storage"))
    return path


def version_directory(cfg: dict, *, create: bool = False) -> Path:
    return _safe_directory(source_root(cfg) / VERSIONS_DIRECTORY, create=create)


def catalog_path(cfg: dict) -> Path:
    return version_directory(cfg) / "catalog.json"


def _identifier(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError(t("version_unsafe_storage"))
    return value


def version_storage_path(cfg: dict, mod_id: str) -> Path:
    return _safe_directory(version_directory(cfg) / _identifier(mod_id))


def version_archive(cfg: dict, mod_id: str, version_id: str) -> Path:
    return _safe_directory(version_storage_path(cfg, mod_id) / _identifier(version_id))


def _lock_file(handle) -> None:
    if os.name == "nt":
        import msvcrt

        deadline = time.monotonic() + 10
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


@contextmanager
def version_lock(cfg: dict, *, recover_pending: bool = True):
    with deployment_lock:
        if not cfg.get("mods_source_dir") or not source_root(cfg).is_dir():
            yield
            return
        key = sha256(os.fsencode(os.path.normcase(source_root(cfg)))).hexdigest()
        directory = storage.PROFILE_DATA_DIR / "version-locks"
        directory.mkdir(parents=True, exist_ok=True)
        path = _safe_directory(directory) / f"{key}.lock"
        if path in _locked_roots:
            yield
            return
        token = path_token(path)
        if token is not None and token[2] != "file":
            raise ValueError(t("version_unsafe_storage"))
        with path.open("a+b") as handle:
            handle.seek(0)
            _lock_file(handle)
            _locked_roots.add(path)
            try:
                from .version_switch import _recover_locked, pending

                if recover_pending and pending(cfg):
                    _recover_locked(cfg)
                yield
            finally:
                _locked_roots.remove(path)


def _member_relative(relative: str) -> Path:
    path = safe_relative_path(relative)
    if any(part.casefold() in RESERVED_MOD_DIRECTORIES for part in path.parts):
        raise ValueError(t("version_unsafe_storage"))
    return path


def active_record(entry: dict) -> dict:
    return next(version for version in entry["versions"] if version["id"] == entry["active"])


def _validate_version(version: dict) -> None:
    _identifier(version["id"])
    if normalize_version(version["number"]) != version["number"] or not version["members"]:
        raise ValueError(t("version_unsafe_storage"))
    paths, storage_paths = set(), set()
    for member in version["members"]:
        path = _member_relative(member["path"]).as_posix().casefold()
        stored = safe_relative_path(member["storage"])
        if path in paths or stored.name.casefold() in storage_paths or len(stored.parts) != 1:
            raise ValueError(t("version_unsafe_storage"))
        if type(member["directory"]) is not bool:
            raise ValueError(t("version_unsafe_storage"))
        paths.add(path)
        storage_paths.add(stored.name.casefold())
    if not isinstance(version["status"], dict) or any(value not in VERSION_STATUSES for value in version["status"].values()):
        raise ValueError(t("version_unsafe_storage"))


def _validate_entry(entry: dict) -> None:
    _identifier(entry["id"])
    seen_ids, seen_numbers = set(), set()
    for version in entry["versions"]:
        _validate_version(version)
        if version["id"] in seen_ids or version["number"] in seen_numbers:
            raise ValueError(t("version_unsafe_storage"))
        seen_ids.add(version["id"])
        seen_numbers.add(version["number"])
    if entry["active"] not in seen_ids:
        raise ValueError(t("version_unsafe_storage"))


def read_catalog(cfg: dict) -> dict:
    path = catalog_path(cfg)
    token = path_token(path)
    if token is not None and token[2] != "file":
        raise ValueError(t("version_unsafe_storage"))
    with storage_policy():
        catalog = storage.load_json(path, {})
    try:
        for identifier, entry in catalog.items():
            _validate_entry(entry)
            if identifier != entry["id"]:
                raise ValueError(t("version_unsafe_storage"))
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError(t("version_unsafe_storage")) from error
    return catalog


def _entry_for_mod(cfg: dict, mod: ModItem, catalog: dict) -> dict | None:
    source = path_key(mod.src)
    root = source_root(cfg)
    primary = next((entry for entry in catalog.values()
                    if path_key(root / active_record(entry)["members"][0]["path"]) == source), None)
    if primary is not None:
        return primary
    matches = [entry for entry in catalog.values()
               if any(path_key(root / member["path"]) == source for member in active_record(entry)["members"])]
    return matches[0] if len(matches) == 1 else None


def version_snapshot(cfg: dict, mod: ModItem) -> dict | None:
    return _entry_for_mod(cfg, mod, read_catalog(cfg))


def version_catalog_entry(cfg: dict, mod_id: str) -> dict | None:
    return read_catalog(cfg).get(mod_id)


def profile_id(cfg: dict) -> str:
    return str(cfg.get("active_game_profile_id") or "")


def list_versions(cfg: dict, mod: ModItem) -> tuple[ModVersion, ...]:
    if not cfg.get("mods_source_dir"):
        return (ModVersion(LEGACY_VERSION_ID, DEFAULT_VERSION, "", True),)
    snapshot = version_snapshot(cfg, mod)
    if snapshot is None:
        return (ModVersion(LEGACY_VERSION_ID, inferred_version(mod), "", True),)
    key = profile_id(cfg)
    return tuple(ModVersion(record["id"], record["number"], record["status"].get(key, ""), record["id"] == snapshot["active"])
                 for record in sorted(snapshot["versions"], key=lambda record: _version_key(record["number"]), reverse=True))


def next_version(cfg: dict, mod: ModItem) -> str:
    newest = max(_version_key(version.number) for version in list_versions(cfg, mod))
    return ".".join(map(str, (*newest[:-1], newest[-1] + 1)))


def inferred_version(mod: ModItem) -> str:
    return detect_version_from_name(mod.src.name, is_file=not mod.is_dir) or DEFAULT_VERSION


def source_record(cfg: dict, mod: ModItem, number: str) -> dict:
    root = source_root(cfg)
    members = []
    for index, member in enumerate(mod.install_files):
        relative = (member.src.parent.resolve() / member.src.name).relative_to(root)
        path = _member_relative(relative.as_posix()).as_posix()
        members.append({"path": path, "storage": str(index), "directory": member.is_dir})
    return {"id": str(uuid4()), "number": normalize_version(number), "status": {}, "members": members}


def new_entry(version: dict) -> dict:
    return {"id": str(uuid4()), "active": version["id"], "versions": [version]}


def register_new_version(cfg: dict, mod: ModItem, number: str) -> None:
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        if _entry_for_mod(cfg, mod, catalog) is not None:
            raise ValueError(t("version_catalog_conflict"))
        entry = new_entry(source_record(cfg, mod, number))
        catalog[entry["id"]] = entry
        storage.save_json(catalog_path(cfg), catalog)


def checked_entry(cfg: dict, mod: ModItem, catalog: dict) -> dict:
    return _entry_for_mod(cfg, mod, catalog) or new_entry(source_record(cfg, mod, inferred_version(mod)))


def _find_version(entry: dict, version_id: str, *, implicit: bool = False) -> dict:
    if version_id == LEGACY_VERSION_ID:
        if implicit and len(entry["versions"]) == 1 and entry["versions"][0]["id"] == entry["active"]:
            return entry["versions"][0]
    else:
        for version in entry["versions"]:
            if version["id"] == version_id:
                return version
    raise ValueError(t("version_not_found"))


def ensure_unique_number(entry: dict, number: str, ignore: str = "") -> None:
    if any(version["number"] == number and version["id"] != ignore for version in entry["versions"]):
        raise ValueError(t("version_duplicate_number"))


def set_mod_version(cfg: dict, mod: ModItem, version_id: str, number: str) -> None:
    number = normalize_version(number)
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        entry = checked_entry(cfg, mod, catalog)
        record = _find_version(entry, version_id, implicit=entry["id"] not in catalog)
        if record["number"] == number:
            return
        ensure_unique_number(entry, number, record["id"])
        record["number"] = number
        catalog[entry["id"]] = entry
        storage.save_json(catalog_path(cfg), catalog)


def set_version_status(cfg: dict, mod: ModItem, version_id: str, status: str) -> None:
    if status not in VERSION_STATUSES:
        raise ValueError(t("version_invalid_status"))
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        entry = checked_entry(cfg, mod, catalog)
        record = _find_version(entry, version_id, implicit=entry["id"] not in catalog)
        key = profile_id(cfg)
        if record["status"].get(key, "") == status:
            return
        if status:
            record["status"][key] = status
        else:
            record["status"].pop(key, None)
        catalog[entry["id"]] = entry
        storage.save_json(catalog_path(cfg), catalog)


def detach_version_catalog(cfg: dict, mod_id: str) -> None:
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        if catalog.pop(mod_id, None) is not None:
            storage.save_json(catalog_path(cfg), catalog)


def _remap_members(cfg: dict, entry: dict, moves: list[tuple[Path, Path]]) -> None:
    root = source_root(cfg)
    exact = {path_key(old): new.parent.resolve() / new.name for old, new in moves}
    stems = {path_key(old.with_suffix("")): new for old, new in moves if old.suffix and not old.is_dir()}
    folders = [(old.parent.resolve() / old.name, new.parent.resolve() / new.name) for old, new in moves if old.is_dir()]
    for version in entry["versions"]:
        for member in version["members"]:
            path = root / _member_relative(member["path"])
            target = exact.get(path_key(path))
            if target is None:
                for old, new in folders:
                    if path.is_relative_to(old):
                        target = new / path.relative_to(old)
                        break
            if target is None and not member["directory"]:
                renamed = stems.get(path_key(path.with_suffix("")))
                if renamed is not None:
                    target = renamed.parent.resolve() / (renamed.stem + path.suffix)
            if target is not None:
                member["path"] = target.relative_to(root).as_posix()


def renamed_catalog(cfg: dict, moves: list[tuple[Path, Path]]) -> dict | None:
    catalog = read_catalog(cfg)
    if not catalog:
        return None
    changed = False
    root = source_root(cfg)
    affected = {Path(path_key(old)): old.is_dir() for old, _ in moves}
    for entry in catalog.values():
        current = [Path(path_key(root / member["path"])) for member in active_record(entry)["members"]]
        if not any(path == old or directory and path.is_relative_to(old)
                   for old, directory in affected.items() for path in current):
            continue
        previous = [member["path"] for version in entry["versions"] for member in version["members"]]
        _remap_members(cfg, entry, moves)
        _validate_entry(entry)
        changed |= previous != [member["path"] for version in entry["versions"] for member in version["members"]]
    return catalog if changed else None


def restore_version_catalog(cfg: dict, snapshot: dict, moves: list[tuple[Path, Path]]) -> None:
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        entry = deepcopy(snapshot)
        _remap_members(cfg, entry, moves)
        _validate_entry(entry)
        existing = catalog.get(entry["id"])
        if existing is not None and existing != entry:
            raise ValueError(t("version_catalog_conflict"))
        root = source_root(cfg)
        active_paths = {path_key(root / member["path"]) for member in active_record(entry)["members"]}
        if any(active_paths.intersection(path_key(root / member["path"]) for member in active_record(other)["members"])
               for identifier, other in catalog.items() if identifier != entry["id"]):
            raise ValueError(t("version_catalog_conflict"))
        catalog[entry["id"]] = entry
        storage.save_json(catalog_path(cfg), catalog)


def remove_inactive_version(cfg: dict, mod_id: str, version_id: str) -> None:
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        entry = catalog.get(mod_id)
        if entry is None:
            raise ValueError(t("version_not_found"))
        if entry["active"] == version_id:
            raise ValueError(t("version_catalog_conflict"))
        versions = [version for version in entry["versions"] if version["id"] != version_id]
        if versions != entry["versions"]:
            entry["versions"] = versions
            storage.save_json(catalog_path(cfg), catalog)


def restore_inactive_version(cfg: dict, mod_id: str, version: dict) -> None:
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        entry = catalog.get(mod_id)
        if entry is None:
            raise ValueError(t("version_not_found"))
        _validate_version(version)
        version = deepcopy(version)
        root = source_root(cfg)
        archived_paths = [root / safe_relative_path(member["path"]) for member in version["members"]]
        active_paths = [root / safe_relative_path(member["path"]) for member in active_record(entry)["members"]]
        current_by_suffix = {path.suffix.casefold(): path for path in active_paths[1:]}
        moves = [(archived_paths[0], active_paths[0])]
        moves.extend((path, current_by_suffix[path.suffix.casefold()]) for path in archived_paths[1:]
                     if path.suffix.casefold() in current_by_suffix)
        _remap_members(cfg, {"versions": [version]}, moves)
        _validate_version(version)
        current = next((record for record in entry["versions"] if record["id"] == version["id"]), None)
        if current == version and entry["active"] != version["id"]:
            return
        if current is not None:
            raise ValueError(t("version_catalog_conflict"))
        ensure_unique_number(entry, version["number"])
        entry["versions"].append(version)
        storage.save_json(catalog_path(cfg), catalog)


def activate_version(cfg: dict, mod: ModItem, version_id: str) -> None:
    from .version_switch import activate

    activate(cfg, mod, version_id)


def update_mod_version(cfg: dict, mod: ModItem, plan, number: str, mode: str, *, cancelled=None) -> tuple[bool, str]:
    from .version_switch import update

    update(cfg, mod, plan, number, mode, cancelled=cancelled)
    return True, mod.name
