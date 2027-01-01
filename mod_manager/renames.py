from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import os
from pathlib import Path
from uuid import uuid4

from . import storage
from .archive_backend import safe_relative_path
from .custom_mod_settings import (
    CUSTOM_INSTALL_KEY, custom_record, imported_mod_key, is_link_to, load_install_records, mod_settings_identity,
    owned_install_files, remap_custom_import, validate_custom_destination,
)
from .i18n import t
from .import_registry import _registry_path, _source_key
from .install_manifest import DEPLOYMENT_KEY, active_receipt, path_key, path_token, receipt_binding, receipt_files, uses_contents
from .links import mklink, unlink_path
from .mod_artwork import GALLERY_DIRECTORY, IMAGES_DIRECTORY, MOD_PREVIEW_EXTENSIONS, gallery_directory
from .models import ModItem
from .mod_modes import RESERVED_MOD_DIRECTORIES
from .mods import _build_mod, _mod_file, discover_mods, is_copy_install
from .platform_utils import is_junction
from .storage_policy import storage_policy


@dataclass(frozen=True)
class RenameResult:
    old_name: str
    new_name: str
    profiles: tuple[str, ...]
    renamed: tuple[tuple[str, str, str], ...] = ()

    def summary(self) -> str:
        return t("rename_complete", old=self.old_name, new=self.new_name)


def validate_name(mod: ModItem, name: str) -> str:
    name = name.strip()
    devices = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    forbidden = {chr(value) for value in range(32)} | set('<>:"/|?*') | {chr(92)}
    if (not name or name in (".", "..") or name[-1] in ". " or any(char in forbidden for char in name)
            or name.split(".")[0].upper() in devices or name.casefold() in RESERVED_MOD_DIRECTORIES
            or name.startswith(".mod-import-") or name.startswith(".mod-rename-")
            or not mod.is_dir and Path(name).suffix != mod.src.suffix):
        raise ValueError(t("rename_invalid"))
    return name


def _key(path: Path) -> str:
    return os.path.normcase(str(path.absolute()))


def _exists(path: Path) -> bool:
    return os.path.lexists(path) or is_junction(path)


def _identity(path: Path):
    stat = path.lstat()
    return [stat.st_dev, stat.st_ino]


def _owned(path: Path, identity) -> bool:
    return _exists(path) and _identity(path) == identity


def _profiles(cfg: dict, root: Path):
    profiles = cfg.get("game_profiles", [])
    if not profiles:
        yield deepcopy(cfg)
    for profile in profiles:
        if profile.get("mods_source_dir") and Path(profile["mods_source_dir"]).expanduser().resolve() == root:
            pinned = deepcopy(cfg)
            storage.set_active_game_profile(pinned, profile["id"])
            yield pinned


def _renamed_source(path: Path, moves):
    resolved = path.parent.resolve() / path.name
    for old, new in moves:
        previous = old.parent.resolve() / old.name
        if resolved == previous:
            return new
        if old.is_dir() and resolved.is_relative_to(previous):
            return new / resolved.relative_to(previous)
    return path


def _rename_deployment(old: ModItem, new: ModItem, receipt: dict) -> dict:
    sources = [(member.src.absolute(), updated.src.absolute())
               for member, updated in zip(old.install_files, new.install_files)]
    destinations = {member.dest.name: updated.dest.name
                    for member, updated in zip(old.install_files, new.install_files)} if not uses_contents(old) else {}
    for kind in ("files", "dirs"):
        updated = {}
        entries = receipt.get(kind, {})
        if isinstance(entries, dict):
            for relative, entry in entries.items():
                if not isinstance(entry, dict) or not isinstance(entry.get("source"), str):
                    continue
                try:
                    original = old.src.parent.absolute() / safe_relative_path(entry["source"])
                    key = safe_relative_path(relative).as_posix()
                    source = _renamed_source(original, sources).relative_to(new.src.parent.absolute())
                except (TypeError, ValueError):
                    continue
                updated[destinations.get(key, key)] = {**entry, "source": source.as_posix()}
        receipt[kind] = updated
    return {**receipt, **receipt_binding(new)}


def _selected_wrapper(mod: ModItem) -> bool:
    return mod.custom_settings.selected_files is not None and not uses_contents(mod)


def _rename_candidates(cfg: dict, root: Path, moves: list[tuple[Path, Path]]):
    mods = discover_mods(cfg)
    yield from mods
    discovered = {_key(mod.src) for mod in mods}
    source_root = Path(cfg["mods_source_dir"]).expanduser().absolute()
    hidden_folders = [source_root / old.resolve().relative_to(root) for old, _ in moves if old.is_dir()]
    hidden_folders = [folder for folder in hidden_folders if _key(folder) not in discovered]
    if not hidden_folders:
        return
    records = load_install_records(cfg)
    destination = Path(cfg.get("game_mods_dir") or "").expanduser()
    for folder in hidden_folders:
        key = mod_settings_identity(cfg, folder)
        if "selected_files" in custom_record(records, folder.name, key):
            member = _mod_file(folder, True, destination, "")
            yield _build_mod([member], [], is_copy_install(cfg), cfg, records)


def _rename_records(data: dict, cfg: dict, pairs):
    result = deepcopy(data)
    for old, new in pairs:
        if old.name not in result:
            continue
        if old.name != new.name:
            if new.name in result:
                raise FileExistsError(t("rename_conflict", path=new.name))
            result[new.name] = result.pop(old.name)
        record = result[new.name]
        entries = record.get(CUSTOM_INSTALL_KEY) if isinstance(record, dict) else None
        if not isinstance(entries, dict):
            continue
        identity = old.custom_install_key or mod_settings_identity(cfg, old.src)
        entry = entries.pop(identity, None)
        if old.name != new.name and entries:
            result[old.name] = {CUSTOM_INSTALL_KEY: entries}
            entries = record[CUSTOM_INSTALL_KEY] = {}
        if isinstance(entry, dict):
            remap_custom_import(entry, {source.src.name: target.src.name
                                       for source, target in zip(old.install_files, new.install_files)})
            copies = entry.pop("copies", {})
            if isinstance(copies, dict) and copies:
                owned = set(owned_install_files(old))
                moved = {target.dest.name: copies[source.dest.name]
                         for source, target in zip(old.install_files, new.install_files)
                         if source in owned and source.dest.name in copies}
                if moved:
                    entry["copies"] = moved
            receipt = entry.pop(DEPLOYMENT_KEY, None)
            if not _selected_wrapper(old) and isinstance(receipt, dict) and active_receipt(old) == receipt:
                entry[DEPLOYMENT_KEY] = _rename_deployment(old, new, receipt)
            identity = mod_settings_identity(cfg, new.src)
            if old.custom_mod_mode:
                identity = imported_mod_key(cfg, identity)
            entries[identity] = entry
        if not entries:
            record.pop(CUSTOM_INSTALL_KEY)
    return result


def _rename_presets(data: dict, names: dict[str, str]):
    result = deepcopy(data)
    for value in result.values():
        members = value.get("mods", []) if isinstance(value, dict) else value
        renamed = list(dict.fromkeys(names.get(name, name) for name in members))
        if isinstance(value, dict):
            value["mods"] = renamed
        else:
            members[:] = renamed
    return result


def _metadata_changes(affected):
    changes = {}
    favorites = storage.load_json(storage.LABELS_PATH, {})
    for cfg, pairs in affected:
        names = {old.name: new.name for old, new in pairs if old.name != new.name}
        with storage_policy(config=cfg):
            transforms = (
                (storage.LABELS_PATH, lambda data: _rename_records(data, cfg, pairs)),
                (storage.PRESETS_PATH, lambda data: _rename_presets(data, names)),
            )
            for base, transform in transforms:
                path, profile, _raw = storage._active_profile_context(base)
                data = changes.get(path, storage._load_profile_json(base, {}))
                changes[path] = transform(data)
                if storage._is_first_profile(profile, cfg) and base.exists():
                    legacy = changes.get(base, storage.load_json(base, {}))
                    changes[base] = transform(legacy)
            scope = storage._favorite_scope(cfg)
            favorite_map = favorites.get(storage.FAVORITES_KEY, {})
            if scope in favorite_map:
                favorite_map[scope] = list(dict.fromkeys(names.get(name, name) for name in favorite_map[scope]))
            registry = _registry_path(cfg)
            if registry.exists():
                data = changes.get(registry, storage.load_json(registry, {}))
                source = data.get("sources", {}).get(_source_key(cfg), [])
                folded = {old.casefold(): new for old, new in names.items()}
                data.get("sources", {})[_source_key(cfg)] = [folded.get(name.casefold(), name) for name in source]
                changes[registry] = data
    if storage.FAVORITES_KEY in favorites:
        data = changes.get(storage.LABELS_PATH, favorites)
        data[storage.FAVORITES_KEY] = favorites[storage.FAVORITES_KEY]
        changes[storage.LABELS_PATH] = data
    return changes


def _journal_directory():
    return storage.PROFILE_DATA_DIR / "renames"


def pending_renames(cfg: dict | None = None) -> bool:
    directory = _journal_directory()
    if directory.exists() and any(directory.glob("*.json")):
        return True
    if cfg is not None:
        from .version_switch import pending

        return any(pending(profile) for profile in _version_profiles(cfg))
    return False


def _version_profiles(cfg: dict):
    profiles = [cfg, *cfg.get("game_profiles", [])]
    roots = {Path(profile["mods_source_dir"]).expanduser().resolve() for profile in profiles
             if profile.get("mods_source_dir")}
    for root in roots:
        yield next(_profiles(cfg, root), cfg)


def _write_journal(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    storage.save_json(path, data)


def _prepare(cfg, mod, name, identifier):
    root = Path(cfg["mods_source_dir"]).expanduser().resolve()
    moves = []
    for member in mod.install_files:
        old = member.src.absolute()
        if not old.resolve().is_relative_to(root) or old.is_symlink() or is_junction(old):
            raise ValueError(t("rename_invalid"))
        new = old.with_name(name if len(mod.install_files) == 1 else Path(name).stem + old.suffix)
        if _exists(new) and _key(old) != _key(new):
            raise FileExistsError(t("rename_conflict", path=str(new)))
        moves.append((old, new))
    affected = []
    destinations = {}
    for pinned in _profiles(cfg, root):
        with storage_policy(config=pinned):
            pairs = []
            for old_mod in _rename_candidates(pinned, root, moves):
                sources = [_renamed_source(member.src.absolute(), moves) for member in old_mod.install_files]
                if all(str(old.src.absolute()) == str(new) for old, new in zip(old_mod.install_files, sources)):
                    continue
                if _selected_wrapper(old_mod) and (old_mod.has_installation or owned_install_files(old_mod)):
                    raise ValueError(t("rename_selected_mod_uninstall_first"))
                custom = old_mod.custom_settings.mode == "custom"
                if custom:
                    validate_custom_destination(old_mod)
                directory = old_mod.dest.parent
                members = [_mod_file(source, member.is_dir, directory, pinned.get("link_prefix") or "")
                           for source, member in zip(sources, old_mod.install_files)]
                new_mod = replace(old_mod, name=members[0].src.name, src=members[0].src, dest=members[0].dest,
                                  files=tuple(members) if old_mod.files else ())
                pairs.append((old_mod, new_mod))
                verified = {member.dest.absolute() for member, created in receipt_files(old_mod) if not created}
                owned = {member.dest.absolute() for member in owned_install_files(old_mod)} if custom else verified
                if uses_contents(old_mod):
                    updates = (
                        (member, replace(member, src=_renamed_source(member.src.absolute(), moves)))
                        for member, created in receipt_files(old_mod) if not created
                    )
                else:
                    updates = zip(old_mod.install_files, members)
                for old, new in updates:
                    if custom:
                        if old.dest.absolute() not in owned:
                            continue
                    elif not pinned.get("game_mods_dir") or not _exists(old.dest):
                        continue
                    game = directory.resolve()
                    if game.is_relative_to(root) or root.is_relative_to(game):
                        raise ValueError(t("rename_invalid"))
                    actual = path_token(old.dest)
                    if actual is None or old.dest.absolute() not in owned and not is_link_to(old.dest, old.src):
                        raise FileExistsError(t("rename_conflict", path=str(old.dest)))
                    copy = actual[2] != "link"
                    if uses_contents(old_mod) and copy:
                        continue
                    if _exists(new.dest) and _key(old.dest) != _key(new.dest):
                        raise FileExistsError(t("rename_conflict", path=str(new.dest)))
                    key = _key(old.dest)
                    value = {"old": str(old.dest.absolute()), "new": str(new.dest.absolute()), "source": str(new.src),
                             "copy": copy, "identity": _identity(old.dest)}
                    if key in destinations and destinations[key] != value:
                        raise FileExistsError(t("rename_conflict", path=str(old.dest)))
                    destinations[key] = value
            affected.append((pinned, pairs))
    targets = [_key(Path(value["new"])) for value in destinations.values()]
    if len(targets) != len(set(targets)):
        raise ValueError(t("rename_invalid"))
    changes = _metadata_changes(affected)
    from .versions import catalog_path, renamed_catalog

    updated_catalog = renamed_catalog(cfg, moves)
    if updated_catalog is not None:
        changes[catalog_path(cfg)] = updated_catalog
    artwork = {}
    for _pinned, pairs in affected:
        for old_mod, new_mod in pairs:
            if old_mod.name == new_mod.name:
                continue
            candidates = [
                (root / IMAGES_DIRECTORY / (old_mod.name + extension), new_mod.name + extension)
                for extension in MOD_PREVIEW_EXTENSIONS
            ]
            gallery = root / GALLERY_DIRECTORY / old_mod.name
            if _exists(gallery):
                candidates.append((gallery_directory(root, old_mod.name), new_mod.name))
            for old, artwork_name in candidates:
                if not _exists(old):
                    continue
                new = old.with_name(artwork_name)
                if old.is_symlink() or not old.resolve().is_relative_to(root):
                    raise ValueError(t("rename_invalid"))
                if _exists(new) and _key(old) != _key(new):
                    raise FileExistsError(t("rename_conflict", path=str(new)))
                if _key(old) in artwork and artwork[_key(old)][1] != new:
                    raise ValueError(t("rename_invalid"))
                artwork[_key(old)] = (old, new)
    moves.extend(artwork.values())
    sources = [{"old": str(old), "new": str(new), "stage": str(old.with_name(f".mod-rename-{identifier}-{index}")),
                "identity": _identity(old)} for index, (old, new) in enumerate(moves)]
    for index, destination in enumerate(destinations.values()):
        destination["backup"] = str(Path(destination["old"]).with_name(f".mod-rename-{identifier}-backup-{index}"))
    data = {"version": 1, "state": "preparing", "root": str(root), "sources": sources,
            "destinations": list(destinations.values()),
            "metadata": [{"path": str(path.absolute()), "before": path.read_bytes().hex() if path.exists() else None,
                          "after": value} for path, value in changes.items()]}
    renamed = tuple((str(pinned.get("active_game_profile_id") or ""), old.name, new.name)
                    for pinned, pairs in affected for old, new in pairs)
    return data, renamed


def _restore_metadata(data):
    from .rename_journal import restore_metadata
    restore_metadata(data["metadata"])


def _refresh_renamed_receipts(data: dict) -> None:
    moved = {(path_key(Path(value["source"])), path_key(Path(value["new"]))): value
             for value in data["destinations"]}
    if not moved:
        return
    for snapshot in data["metadata"]:
        if not isinstance(snapshot["after"], dict):
            continue
        for record in snapshot["after"].values():
            entries = record.get(CUSTOM_INSTALL_KEY) if isinstance(record, dict) else None
            if not isinstance(entries, dict):
                continue
            for entry in entries.values():
                receipt = entry.get(DEPLOYMENT_KEY) if isinstance(entry, dict) else None
                if not isinstance(receipt, dict) or not isinstance(receipt.get("files"), dict):
                    continue
                root = receipt.get("root")
                source = receipt.get("source")
                if not isinstance(root, str) or not isinstance(source, str):
                    continue
                for relative, member in receipt["files"].items():
                    if not isinstance(member, dict) or not isinstance(member.get("source"), str):
                        continue
                    origin = Path(source).parent / member["source"]
                    destination = Path(root) / relative
                    move = moved.get((path_key(origin), path_key(destination)))
                    if move is None:
                        continue
                    token = path_token(Path(move["new"]))
                    previous = member.get("token")
                    if token is not None and (
                        (move["copy"] and isinstance(previous, list) and token[:5] == tuple(previous[:5]))
                        or (not move["copy"] and is_link_to(Path(move["new"]), origin))
                    ):
                        member["token"] = list(token)


def _cleanup(data):
    for value in data["destinations"]:
        backup = Path(value["backup"])
        if _exists(backup):
            if value["copy"] or not _owned(backup, value["identity"]):
                raise FileExistsError(str(backup))
            ok, message = unlink_path(backup)
            if not ok:
                raise OSError(message)


def _rollback(data):
    for value in reversed(data["destinations"]):
        old, new, backup = (Path(value[key]) for key in ("old", "new", "backup"))
        if value["copy"]:
            owner = next((path for path in (backup, new, old) if _owned(path, value["identity"])), None)
            if owner is None:
                raise FileNotFoundError(str(backup))
            if str(owner) != str(old):
                if _exists(old) and _key(owner) != _key(old):
                    raise FileExistsError(str(old))
                if _key(owner) == _key(old):
                    owner.rename(backup)
                    owner = backup
                owner.rename(old)
        elif _exists(backup):
            if not _owned(backup, value["identity"]):
                raise FileExistsError(str(backup))
            if _exists(new):
                if not (new.is_symlink() or is_junction(new)) or os.path.normcase(os.path.realpath(new)) != _key(Path(value["source"]).resolve()):
                    raise FileExistsError(str(new))
                ok, message = unlink_path(new)
                if not ok:
                    raise OSError(message)
            if _exists(old):
                raise FileExistsError(str(old))
            backup.rename(old)
    for value in reversed(data["sources"]):
        old, new, stage = (Path(value[key]) for key in ("old", "new", "stage"))
        owner = next((path for path in (stage, new, old) if _owned(path, value["identity"])), None)
        if owner is None:
            raise FileNotFoundError(str(old))
        if str(owner) != str(old):
            if _exists(old) and _key(owner) != _key(old):
                raise FileExistsError(str(old))
            if _key(owner) == _key(old):
                owner.rename(stage)
                owner = stage
            owner.rename(old)
    _restore_metadata(data)


def rename_mod(cfg: dict, mod: ModItem, new_name: str) -> RenameResult:
    from .versions import version_lock

    name = validate_name(mod, new_name)
    recover_renames(cfg)
    if name == mod.name:
        return RenameResult(mod.name, name, ())
    identifier = str(uuid4())
    with version_lock(cfg), storage_policy(config=cfg):
        data, renamed = _prepare(cfg, mod, name, identifier)
        journal = _journal_directory() / f"{identifier}.json"
        _write_journal(journal, data)
        try:
            for value in data["destinations"]:
                Path(value["old"]).rename(value["backup"])
            for value in data["sources"]:
                Path(value["old"]).rename(value["stage"])
            for value in data["sources"]:
                Path(value["stage"]).rename(value["new"])
            for value in data["destinations"]:
                new = Path(value["new"])
                if _exists(new):
                    raise FileExistsError(t("rename_conflict", path=str(new)))
                if value["copy"]:
                    Path(value["backup"]).rename(new)
                else:
                    ok, message = mklink(Path(value["source"]), new)
                    if not ok:
                        raise OSError(message)
            _refresh_renamed_receipts(data)
            for value in data["metadata"]:
                path = Path(value["path"])
                path.parent.mkdir(parents=True, exist_ok=True)
                storage.save_json(path, value["after"])
            data["state"] = "committed"
            _write_journal(journal, data)
        except Exception as error:
            try:
                _rollback(data)
                journal.unlink()
            except (OSError, ValueError) as recovery:
                raise OSError(t("rename_recovery", path=str(journal), error=str(recovery))) from error
            raise
        _cleanup(data)
        journal.unlink()
    return RenameResult(mod.name, name, tuple(dict.fromkeys(profile for profile, _old, _new in renamed)), renamed)


def recover_renames(cfg: dict) -> None:
    from .rename_journal import validate_journal
    from .version_switch import recover

    for profile in _version_profiles(cfg):
        recover(profile)
    directory = _journal_directory()
    if not directory.exists():
        return
    for journal in sorted(directory.glob("*.json")):
        with storage_policy(config=cfg):
            data = storage.load_json(journal, {})
            validate_journal(cfg, journal, data)
            try:
                if data["state"] == "committed":
                    _cleanup(data)
                else:
                    _rollback(data)
                journal.unlink()
            except (OSError, ValueError) as error:
                raise OSError(t("rename_recovery", path=str(journal), error=str(error))) from error
