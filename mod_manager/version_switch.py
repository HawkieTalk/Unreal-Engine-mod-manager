from __future__ import annotations

import json
import shutil
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING
from uuid import uuid4

from . import storage
from .archive_backend import safe_relative_path
from .i18n import t
from .import_io import check_cancelled, copy_import_file
from .install_conflicts import ownership_index, plan_install_members
from .install_manifest import (
    DEPLOYMENT_KEY, active_receipt, deployment_root, directory_identity, legacy_snapshots, path_key, path_token,
    receipt_snapshots, tree_token,
)
from .install_transaction import _Deployment, _install, _move_no_replace, _record_key, _refresh, _select_members, _uninstall
from .models import ModItem
from .custom_mod_settings import CUSTOM_IMPORT_KEY, CUSTOM_INSTALL_KEY, custom_imports, custom_record, load_install_records, record_settings
from .mod_modes import RESERVED_MOD_DIRECTORIES
from .rename_journal import restore_metadata
from .renames import _profiles
from .storage_policy import storage_policy
from .versions import (
    _find_version, _identifier, active_record, catalog_path, checked_entry, ensure_unique_number, normalize_version,
    read_catalog, source_root, version_archive, version_directory, version_lock,
)

if TYPE_CHECKING:
    from .imports import PlannedMod


JOURNAL_NAME = "switch.json"


def _blocked() -> ValueError:
    return ValueError(t("version_switch_blocked"))


def _payload_error() -> ValueError:
    return ValueError(t("version_incompatible_payload"))


def _journal(cfg: dict) -> Path:
    return version_directory(cfg) / JOURNAL_NAME


def pending(cfg: dict) -> bool:
    return bool(cfg.get("mods_source_dir") and _journal(cfg).exists())


def _identity(path: Path) -> list | None:
    token = path_token(path)
    return list(token[:3]) if token is not None else None


def _safe_parent(path: Path, root: Path) -> None:
    relative = path.parent.relative_to(root)
    current = root
    for part in relative.parts:
        current /= part
        if directory_identity(path_token(current)) is None:
            raise _blocked()


def _validate_payload(path: Path, directory: bool) -> None:
    token = path_token(path)
    if token is None or token[2] != ("dir" if directory else "file"):
        raise _payload_error()
    if directory and any(child[2] not in ("dir", "file") for _, child in tree_token(path)):
        raise _payload_error()


def _active_paths(root: Path, record: dict) -> list[Path]:
    return [root / safe_relative_path(member["path"]) for member in record["members"]]


def _paths_overlap(first: Path, second: Path) -> bool:
    return first.is_relative_to(second) or second.is_relative_to(first)


def _restore_install_metadata(snapshot: dict) -> None:
    path = Path(snapshot["path"])
    original = snapshot["before"]
    before = json.loads(bytes.fromhex(original)) if original is not None else {}
    with storage_policy():
        current = storage.load_json(path, {})
    updated = deepcopy(current)
    defaults = {"label": "", "last_managed": None, "state": "undefined"}
    for name, identity, fields in snapshot["keys"]:
        previous = custom_record(before, name, identity)
        current_entry = custom_record(current, name, identity)
        if all(current_entry.get(field) == previous.get(field) for field in fields):
            continue
        record = updated.get(name, {})
        if not isinstance(record, dict):
            record = {"label": record}
        entries = record.setdefault(CUSTOM_INSTALL_KEY, {})
        if not isinstance(entries, dict):
            raise _blocked()
        entry = entries.setdefault(identity, {})
        if not isinstance(entry, dict):
            raise _blocked()
        for field in fields:
            if field in previous:
                entry[field] = previous[field]
            else:
                entry.pop(field, None)
        if not entry:
            entries.pop(identity)
        if not entries:
            record.pop(CUSTOM_INSTALL_KEY)
        previous_record = before.get(name)
        if previous_record is None and all(key in defaults and defaults[key] == value for key, value in record.items()):
            updated.pop(name, None)
        elif isinstance(previous_record, str) and record == {**defaults, "label": previous_record}:
            updated[name] = previous_record
        else:
            updated[name] = record
    if updated == current:
        return
    if updated == before:
        restore_metadata([snapshot])
    else:
        storage.save_json(path, updated)


class _SwitchJournal:
    def __init__(self, cfg: dict, path: Path, data: dict) -> None:
        self.cfg = cfg
        self.path = path
        self.data = data

    def save(self) -> None:
        storage.save_json(self.path, self.data)

    def move(self, source: Path, destination: Path) -> None:
        source = source.parent.resolve() / source.name
        destination = destination.parent.resolve() / destination.name
        identity = _identity(source)
        if identity is None or path_token(destination) is not None:
            raise FileExistsError(str(destination))
        self.data["moves"].append({"from": str(source), "to": str(destination), "identity": identity})
        self.save()
        if _identity(source) != identity:
            raise FileExistsError(str(source))
        _move_no_replace(source, destination)
        if _identity(destination) != identity:
            raise FileExistsError(str(destination))

    def workspace(self, path: Path) -> None:
        path.mkdir()
        self.data["workspaces"].append({"path": str(path), "identity": _identity(path)})
        self.save()

    def _validate(self) -> None:
        identifier = _identifier(self.data["id"])
        mod_id = _identifier(self.data["mod"])
        _identifier(self.data["target"])
        if self.data["outgoing"] is not None:
            _identifier(self.data["outgoing"]["id"])
        if self.path.is_symlink() or self.data["state"] not in ("preparing", "rolled_back", "committed"):
            raise _blocked()
        root = source_root(self.cfg)
        all_profiles = list(_profiles(self.cfg, root))
        games = {Path(profile["game_mods_dir"]).expanduser().resolve() for profile in all_profiles
                 if profile.get("game_mods_dir")}
        for profile in all_profiles:
            for record in load_install_records(profile).values():
                entries = record.get(CUSTOM_INSTALL_KEY)
                if not isinstance(entries, dict):
                    continue
                for entry in entries.values():
                    if isinstance(entry, dict):
                        settings = record_settings(entry)
                        folder = Path(settings.folder)
                        if settings.mode == "custom" and folder.is_absolute() and folder.resolve() == folder:
                            games.add(folder)
        games = {game for game in games if not _paths_overlap(game, root)}
        workspace_roots = {version_directory(self.cfg), *games}
        workspaces = set()
        for record in self.data["workspaces"]:
            path = Path(record["path"])
            parts = path.name.removeprefix(f".switch-{identifier}").split("-")
            valid_name = path.name == f".switch-{identifier}" or (
                path.name.startswith(f".switch-{identifier}-") and len(parts) == 2 and parts[1].isdigit()
            )
            if valid_name and path.parent in workspace_roots:
                workspaces.add(path)
            else:
                raise _blocked()
        archive_parent = version_directory(self.cfg) / mod_id
        for value in self.data["moves"]:
            paths = tuple(Path(value[key]) for key in ("from", "to"))
            if any(not path.is_absolute() or path.parent.resolve() != path.parent for path in paths):
                raise _blocked()
            if not any(path.parent in workspaces or path.parent.parent == archive_parent for path in paths):
                raise _blocked()
            if any(not any(path.is_relative_to(base) and path != base for base in {root, *games}) for path in paths):
                raise _blocked()
        allowed = {storage.LABELS_PATH.absolute()}
        for profile in all_profiles:
            with storage_policy(config=profile):
                allowed.add(storage._active_profile_context(storage.LABELS_PATH)[0].absolute())
        if any(Path(record["path"]) not in allowed for record in self.data["metadata"]):
            raise _blocked()

    def _undo(self) -> None:
        moves = self.data["moves"]
        while moves:
            value = moves[-1]
            source, destination = (Path(value[key]) for key in ("from", "to"))
            identity = value["identity"]
            if _identity(source) != identity:
                if _identity(destination) != identity:
                    raise FileExistsError(str(destination))
                _move_no_replace(destination, source)
            moves.pop()
            self.save()
        for snapshot in self.data["metadata"]:
            _restore_install_metadata(snapshot)
        self.data["state"] = "rolled_back"
        self.save()

    def finish(self) -> None:
        self._validate()
        state = self.data["state"]
        entry = read_catalog(self.cfg).get(self.data["mod"])
        if state == "preparing":
            if entry is not None and entry["active"] == self.data["target"]:
                state = self.data["state"] = "committed"
                self.save()
            else:
                self._undo()
                state = "rolled_back"
        if state == "committed" and self.data["outgoing"] is not None:
            from .trash import trash_replaced_version

            outgoing = self.data["outgoing"]
            trash_replaced_version(
                self.cfg, self.data["mod"], outgoing,
                version_archive(self.cfg, self.data["mod"], outgoing["id"]),
                self.data["name"], identifier=self.data["id"],
            )
        for record in self.data["workspaces"]:
            workspace = Path(record["path"])
            identity = _identity(workspace)
            if identity is None:
                continue
            if identity != record["identity"] or identity[2] != "dir":
                raise FileExistsError(str(workspace))
            shutil.rmtree(workspace)
        destinations = self.data["archives"]
        for value in destinations:
            archive = version_archive(self.cfg, self.data["mod"], value)
            if archive.is_dir() and not any(archive.iterdir()):
                archive.rmdir()
        self.path.unlink()


class _VersionDeployment(_Deployment):
    def __init__(self, root: Path, workspace: Path, journal: _SwitchJournal) -> None:
        super().__init__(root, workspace)
        self.journal = journal

    def move(self, source: Path, destination: Path) -> None:
        self.journal.move(source, destination)

    def create_directory(self, directory: Path) -> None:
        stage = self.workspace / f"directory-{len(self.created)}"
        stage.mkdir()
        self.move(stage, directory)


@dataclass(frozen=True)
class _Installed:
    cfg: dict
    mod: ModItem
    owned: tuple
    partial_files: frozenset[str]


@dataclass(frozen=True)
class _ImportUpdate:
    cfg: dict
    name: str
    key: str
    previous: tuple[str, ...]
    targets: tuple[str, ...]

    def apply(self) -> None:
        with storage_policy(config=self.cfg):
            records = storage.load_mod_records()
            metadata = custom_record(records, self.name, self.key).get(CUSTOM_IMPORT_KEY)
            if not isinstance(metadata, dict) or tuple(metadata.get("targets", ())) != self.previous:
                raise _blocked()
            metadata["targets"] = list(self.targets)
            storage.save_mod_records(records, sync_legacy=False)


def _custom_import_updates(cfg: dict, old: list[Path], new: list[Path]) -> list[_ImportUpdate]:
    if old == new:
        return []
    root = source_root(cfg)
    old_keys = {path_key(path) for path in old}
    relevant = old_keys | {path_key(path) for path in new}
    targets = tuple(path.name for path in new)
    updates = []
    for profile in _profiles(cfg, root):
        with storage_policy(config=profile):
            records = load_install_records(profile)
        for imported in custom_imports(profile, records):
            keys = {path_key(root / name) for name in imported.targets}
            if not relevant.intersection(keys):
                continue
            if (imported.is_directory or path_key(root / imported.targets[0]) != path_key(old[0])
                    or not keys.issubset(old_keys) or any(path.parent != root for path in new)
                    or old[0] != new[0]):
                raise _blocked()
            if imported.targets != targets:
                updates.append(_ImportUpdate(profile, imported.targets[0], imported.record_key, imported.targets, targets))
    return updates


def _relevant_mods(cfg: dict, paths: list[Path]) -> list[ModItem]:
    from .mods import _build_mod, _mod_file, discover_mods, is_copy_install, parse_group_extensions

    root = source_root(cfg)
    paths = [path.parent.resolve() / path.name for path in paths]
    keys = {path_key(path) for path in paths}
    candidates = [mod for mod in discover_mods(cfg)
                  if keys.intersection(path_key(member.src) for member in mod.install_files)]
    covered = {path_key(member.src) for candidate in candidates for member in candidate.install_files}
    hidden = [path for path in paths if path_key(path) not in covered and path.exists()]
    if not hidden:
        return candidates
    records = load_install_records(cfg)
    destination = Path(cfg.get("game_mods_dir") or "").expanduser()
    prefix = (cfg.get("link_prefix") or "").strip()
    group_extensions = parse_group_extensions(cfg)
    source_alias = Path(cfg["mods_source_dir"]).expanduser().absolute()
    copy = is_copy_install(cfg)
    for imported in custom_imports(cfg, records):
        imported_paths = [root / name for name in imported.targets]
        if not {path_key(path) for path in hidden}.intersection(path_key(path) for path in imported_paths):
            continue
        members = [_mod_file(source_alias / path.relative_to(root), imported.is_directory, destination, prefix)
                   for path in imported_paths]
        candidates.append(_build_mod(members, group_extensions, copy, cfg, records, imported))
        imported_keys = {path_key(path) for path in imported_paths}
        hidden = [path for path in hidden if path_key(path) not in imported_keys]
    groups = {}
    for path in hidden:
        directory = path.is_dir()
        key = (path.parent, path.stem.casefold()) if not directory and path.suffix.casefold() in group_extensions else path
        member = _mod_file(source_alias / path.relative_to(root), directory, destination, prefix)
        groups.setdefault(key, []).append(member)
    candidates.extend(_build_mod(members, group_extensions, copy, cfg, records) for members in groups.values())
    return candidates


def _installed(cfg: dict, paths: list[Path]) -> list[_Installed]:
    installed = []
    root = source_root(cfg)
    visited = set()
    for selected in _profiles(cfg, root):
        if not selected.get("game_mods_dir"):
            continue
        with storage_policy(config=selected):
            for mod in _relevant_mods(selected, paths):
                mod = _refresh(mod)
                if not mod.has_installation and not mod.deployment_receipt and not mod.legacy_install_marked and not mod.custom_copies:
                    continue
                verified = receipt_snapshots(mod)
                receipt = active_receipt(mod)
                if mod.deployment_receipt and not receipt:
                    raise _blocked()
                if sum(len(receipt.get(kind, {})) for kind in ("files", "dirs")) != len(verified):
                    raise _blocked()
                owned = (*verified, *legacy_snapshots(mod))
                if not mod.has_installation and not owned and not receipt.get("existing_dirs"):
                    if mod.copy_install and mod.legacy_install_marked and any(path_token(member.dest) for member in mod.install_files):
                        raise _blocked()
                    continue
                plan = plan_install_members(mod, ownership_index([mod]))
                if any(item.conflict is not None for item in plan):
                    raise _blocked()
                game = deployment_root(mod).resolve()
                if _paths_overlap(game, root):
                    raise _blocked()
                for member, _, _, _ in owned:
                    key = path_key(member.dest)
                    if key in visited:
                        raise _blocked()
                    visited.add(key)
                subset = frozenset(path_key(member.dest) for member, created, _, _ in owned if not created)
                if not mod.installed and not subset:
                    raise _blocked()
                installed.append(_Installed(selected, mod, owned, subset if not mod.installed else frozenset()))
    return installed


def _reinstall(installed: list[_Installed], paths: list[Path], transactions: dict) -> None:
    for value in installed:
        old = value.mod
        with storage_policy(config=value.cfg):
            candidates = _relevant_mods(value.cfg, paths)
            mod = next((mod for mod in candidates if path_key(mod.src) == path_key(old.src)), None)
            if mod is None:
                raise _blocked()
            mod = _refresh(mod)
            plan = plan_install_members(mod, ownership_index([mod]))
            if value.partial_files:
                files = [item for item in plan if not item.merge_directory and path_key(item.file.dest) in value.partial_files]
                if len(files) != len(value.partial_files):
                    raise _blocked()
                parents = {path_key(parent) for item in files for parent in item.file.dest.parents}
                plan = tuple(item for item in plan if item in files or item.merge_directory and path_key(item.file.dest) in parents)
            files, directories, skipped = _select_members(mod, plan, False, None)
            if not files and not directories:
                raise _blocked()
            transaction = transactions[deployment_root(old)]
            _install(mod, transaction, files, directories, skipped)
            if not value.partial_files and not _refresh_installation(mod):
                raise _blocked()


def _refresh_installation(mod: ModItem) -> bool:
    from .install_manifest import installation_state

    return installation_state(_refresh(mod))[0]


def _prepare_journal(cfg: dict, entry: dict, target: dict, outgoing: dict | None,
                     installed: list[_Installed], imports: list[_ImportUpdate], name: str) -> _SwitchJournal:
    metadata = {}
    keys = [(value.cfg, value.mod.name, _record_key(value.mod), [DEPLOYMENT_KEY, "copies"]) for value in installed]
    keys.extend((value.cfg, value.name, value.key, [CUSTOM_IMPORT_KEY]) for value in imports)
    for profile, member_name, key, fields in keys:
        with storage_policy(config=profile):
            path = storage._active_profile_context(storage.LABELS_PATH)[0].absolute()
            if path not in metadata:
                metadata[path] = {"path": str(path), "before": path.read_bytes().hex() if path.exists() else None, "keys": []}
            metadata[path]["keys"].append([member_name, key, fields])
    state = {
        "id": str(uuid4()), "mod": entry["id"], "name": name, "target": target["id"], "state": "preparing",
        "outgoing": outgoing, "moves": [], "workspaces": [], "archives": [],
        "metadata": list(metadata.values()),
    }
    return _SwitchJournal(cfg, _journal(cfg), state)


def _switch(cfg: dict, catalog: dict, entry: dict, target: dict, mod: ModItem, *, plan: PlannedMod | None = None,
            replace_old: bool = False, cancelled: Event | None = None) -> None:
    root = source_root(cfg)
    previous = active_record(entry)
    old_paths = _active_paths(root, previous)
    new_paths = _active_paths(root, target)
    old_keys = {path_key(path) for path in old_paths}
    for path in [*old_paths, *new_paths]:
        _safe_parent(path, root)
        if path in new_paths and path_key(path) not in old_keys and path_token(path) is not None:
            raise FileExistsError(str(path))
    for path, member in zip(old_paths, previous["members"], strict=True):
        _validate_payload(path, member["directory"])
    installed = _installed(cfg, old_paths)
    imports = _custom_import_updates(cfg, old_paths, new_paths)
    journal = _prepare_journal(cfg, entry, target, previous if replace_old else None, installed, imports, mod.name)
    journal.save()
    source_stage = version_directory(cfg) / f".switch-{journal.data['id']}"
    previous_archive = version_archive(cfg, entry["id"], previous["id"])
    target_archive = version_archive(cfg, entry["id"], target["id"])
    try:
        if plan is not None:
            journal.workspace(source_stage)
            _stage_payload(plan, target, source_stage, cancelled)
            incoming = source_stage
        else:
            incoming = target_archive
            journal.data["archives"].append(target["id"])
        journal.data["archives"].append(previous["id"])
        journal.save()
        for member in target["members"]:
            _validate_payload(incoming / safe_relative_path(member["storage"]), member["directory"])
        previous_archive.parent.mkdir(exist_ok=True)
        previous_archive.mkdir()
        transactions = {}
        game_roots = dict.fromkeys(deployment_root(value.mod) for value in installed)
        for index, game in enumerate(game_roots):
            workspace = game.resolve() / f".switch-{journal.data['id']}-{index}"
            journal.workspace(workspace)
            transactions[game] = _VersionDeployment(game, workspace, journal)
        check_cancelled(cancelled)
        for value in installed:
            with storage_policy(config=value.cfg):
                _uninstall(value.mod, transactions[deployment_root(value.mod)], value.owned)
        for path, member in zip(old_paths, previous["members"], strict=True):
            journal.move(path, previous_archive / member["storage"])
        for path, member in zip(new_paths, target["members"], strict=True):
            journal.move(incoming / member["storage"], path)
        for import_update in imports:
            import_update.apply()
        _reinstall(installed, new_paths, transactions)
        if plan is not None:
            entry["versions"].append(target)
        if replace_old:
            entry["versions"].remove(previous)
        entry["active"] = target["id"]
        catalog[entry["id"]] = entry
        storage.save_json(catalog_path(cfg), catalog)
    except Exception:
        journal.finish()
        raise
    journal.finish()


def _incoming_record(cfg: dict, plan: PlannedMod, previous: dict, number: str, custom: bool) -> dict:
    members = previous["members"]
    if plan.is_directory != members[0]["directory"]:
        raise _payload_error()
    result = deepcopy(members)
    if not plan.is_directory:
        paths = _match_file_members(cfg, [Path(member["path"]) for member in members],
                                    [relative for _, relative in plan.files], custom)
        result = [{"path": path.as_posix(), "storage": str(index), "directory": False}
                  for index, path in enumerate(paths)]
        result.sort(key=lambda item: item["path"] != members[0]["path"])
    return {"id": str(uuid4()), "number": number, "members": result, "status": {}}


def _match_file_members(cfg: dict, previous: list[Path], incoming: list[Path], custom: bool) -> list[Path]:
    from .mods import parse_group_extensions

    names = [path.name.casefold() for path in incoming]
    if len(names) != len(set(names)):
        raise _payload_error()
    remaining = {path.name.casefold(): path for path in previous}
    by_index = {index: remaining.pop(name) for index, name in enumerate(names) if name in remaining}
    unmatched = {}
    for index, path in enumerate(incoming):
        if index not in by_index:
            unmatched.setdefault(path.suffix.casefold(), []).append(index)
    for suffix, indices in unmatched.items():
        candidates = [path for path in remaining.values() if path.suffix.casefold() == suffix]
        if (candidates and len(indices) != 1) or len(candidates) > 1:
            raise _payload_error()
        if candidates:
            candidate = candidates[0]
            by_index[indices[0]] = remaining.pop(candidate.name.casefold())
    primary = previous[0]
    if primary not in by_index.values():
        raise _payload_error()
    if custom:
        paths = [by_index[index] if index in by_index else primary.with_name(safe_relative_path(path.name).name)
                 for index, path in enumerate(incoming)]
        folded = {path.name.casefold() for path in paths}
        if len(folded) != len(paths) or folded.intersection(RESERVED_MOD_DIRECTORIES):
            raise _payload_error()
        return paths
    if remaining or len(by_index) != len(incoming):
        suffixes = [path.suffix.casefold() for path in incoming]
        groups = parse_group_extensions(cfg)
        if (len(suffixes) != len(set(suffixes)) or any(suffix not in groups for suffix in suffixes)
                or primary.suffix.casefold() != min(suffixes, key=groups.index)):
            raise _payload_error()
    return [by_index.get(index, primary.with_suffix(path.suffix)) for index, path in enumerate(incoming)]


def _stage_payload(plan: PlannedMod, record: dict, stage: Path, cancelled: Event | None) -> None:
    if plan.is_directory:
        folder = stage / record["members"][0]["storage"]
        folder.mkdir()
        for directory in plan.directories:
            (folder / safe_relative_path(directory.as_posix())).mkdir(parents=True, exist_ok=True)
        for source, relative in plan.files:
            target = folder / safe_relative_path(relative.as_posix())
            target.parent.mkdir(parents=True, exist_ok=True)
            _validate_payload(source, False)
            if path_token(target) is not None:
                raise _payload_error()
            copy_import_file(source, target, cancelled)
    else:
        for index, (source, _) in enumerate(plan.files):
            _validate_payload(source, False)
            copy_import_file(source, stage / str(index), cancelled)


def _recover_locked(cfg: dict) -> None:
    with storage_policy():
        data = storage.load_json(_journal(cfg), {})
    _SwitchJournal(cfg, _journal(cfg), data).finish()


def recover(cfg: dict) -> None:
    if pending(cfg):
        with version_lock(cfg):
            pass


def activate(cfg: dict, mod: ModItem, version_id: str) -> None:
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        entry = checked_entry(cfg, mod, catalog)
        target = _find_version(entry, version_id, implicit=entry["id"] not in catalog)
        if entry["active"] != target["id"]:
            _switch(cfg, catalog, entry, target, mod)


def preview_version_update(cfg: dict, mod: ModItem, plan: PlannedMod, number: str) -> tuple[Path, ...]:
    number = normalize_version(number)
    entry = checked_entry(cfg, mod, read_catalog(cfg))
    ensure_unique_number(entry, number)
    target = _incoming_record(cfg, plan, active_record(entry), number, bool(mod.custom_mod_mode))
    return tuple(_active_paths(source_root(cfg), target))


def update(cfg: dict, mod: ModItem, plan: PlannedMod, number: str, mode: str, *, cancelled: Event | None) -> None:
    if mode not in ("keep", "replace"):
        raise _payload_error()
    number = normalize_version(number)
    with version_lock(cfg):
        catalog = read_catalog(cfg)
        current = next((candidate for candidate in _relevant_mods(cfg, [mod.src])
                        if path_key(candidate.src) == path_key(mod.src)), None)
        if current is None or {path_key(item.src) for item in current.install_files} != {
            path_key(item.src) for item in mod.install_files
        }:
            raise ValueError(t("version_catalog_conflict"))
        entry = checked_entry(cfg, mod, catalog)
        ensure_unique_number(entry, number)
        target = _incoming_record(cfg, plan, active_record(entry), number, bool(mod.custom_mod_mode))
        _switch(cfg, catalog, entry, target, mod, plan=plan, replace_old=mode == "replace", cancelled=cancelled)
