from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .custom_mod_settings import CUSTOM_INSTALL_KEY, load_install_records, validate_custom_destination
from .install_manifest import (
    DEPLOYMENT_KEY, RECEIPT_VERSION, PathToken, deployment_root, directory_chain, directory_identity,
    legacy_owned_files, legacy_snapshots, path_key, path_token, receipt_snapshots, recorded_claims, tree_token,
    uses_deployment_tree,
)
from .mod_file_selection import source_directories
from .models import ModFile, ModItem


@dataclass(frozen=True)
class InstallConflict:
    mod: str
    source: Path
    destination: Path
    replaceable: bool
    source_size: int | None
    destination_size: int | None
    source_mtime_ns: int | None
    destination_mtime_ns: int | None
    source_token: tuple
    destination_token: tuple
    ownership_token: tuple

    @property
    def source_kind(self) -> str | None:
        return self.source_token[0][2] if self.source_token and self.source_token[0] is not None else None

    @property
    def destination_kind(self) -> str | None:
        return self.destination_token[0][2] if self.destination_token and self.destination_token[0] is not None else None


InstallDecisions = Mapping[InstallConflict, str]


@dataclass(frozen=True)
class InstallMember:
    file: ModFile
    source_token: PathToken | None
    destination_token: PathToken | None
    destination_tree: tuple
    source_tree: tuple
    parents: tuple
    merge_directory: bool
    owned: bool
    conflict: InstallConflict | None = None
    source_parents: tuple[tuple[int, int, int], ...] = ()


def _owner(mod: ModItem) -> tuple[str, str]:
    return (mod.deployment_config or {}).get("active_game_profile_id") or "", path_key(mod.src)


def _recorded_ownership(cfg: dict):
    source_root = Path(cfg["mods_source_dir"]).expanduser().resolve()
    profile_id = cfg.get("active_game_profile_id") or ""
    for name, record in load_install_records(cfg).items():
        entries = record.get(CUSTOM_INSTALL_KEY)
        if not isinstance(entries, dict):
            continue
        for identity, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            receipt = entry.get(DEPLOYMENT_KEY)
            if (not isinstance(receipt, dict) or receipt.get("version") != RECEIPT_VERSION
                    or receipt.get("profile") != profile_id):
                continue
            source_name, root_name = receipt.get("source"), receipt.get("root")
            if not isinstance(source_name, str) or not isinstance(root_name, str):
                continue
            source, root = Path(source_name), Path(root_name)
            if not source.is_absolute() or not root.is_absolute() or source.name.casefold() != name.casefold():
                continue
            try:
                relative = Path(path_key(source)).relative_to(source_root)
                if not relative.parts or path_key(root) != root_name or path_key(source_root / identity) != source_name:
                    continue
                for destination, directory in recorded_claims(receipt, root):
                    yield (profile_id, source_name), Path(path_key(destination)), directory
            except (OSError, RuntimeError, ValueError):
                continue


def ownership_index(mods: Sequence[ModItem]) -> tuple[tuple[tuple[str, str], Path, bool], ...]:
    from .mods import discover_mods
    from .storage import set_active_game_profile

    catalogs = {}
    for mod in mods:
        cfg = mod.deployment_config
        if not cfg or not cfg.get("mods_source_dir"):
            continue
        profiles = [cfg]
        for profile in cfg.get("game_profiles", ()):
            if profile.get("id") == cfg.get("active_game_profile_id"):
                continue
            other = dict(cfg)
            if set_active_game_profile(other, profile.get("id")) and other.get("mods_source_dir"):
                profiles.append(other)
        for selected in profiles:
            key = (selected.get("active_game_profile_id"), selected.get("mods_source_dir"), selected.get("game_mods_dir"))
            if key not in catalogs:
                catalogs[key] = selected
    owners = {(owner, path): is_dir for cfg in catalogs.values() for owner, path, is_dir in _recorded_ownership(cfg)}
    candidates = [*mods, *(mod for cfg in catalogs.values() for mod in discover_mods(cfg))]
    for mod in candidates:
        source_key = _owner(mod)
        try:
            for member in legacy_owned_files(mod):
                owners[(source_key, Path(path_key(member.dest)))] = member.is_dir
            if (mod.legacy_install_marked and mod.copy_install and mod.custom_settings.mode == "automatic"
                    and mod.custom_settings.selected_files is None):
                for member in mod.install_files:
                    if path_token(member.dest) is not None:
                        owners[(source_key, Path(path_key(member.dest)))] = member.is_dir
        except (OSError, RuntimeError, ValueError):
            continue
    return tuple((owner, path, is_dir) for (owner, path), is_dir in owners.items())


def _owners_at(
    mod: ModItem, destination: Path, directory: bool, claims: tuple[tuple[tuple[str, str], Path, bool], ...],
) -> tuple:
    source = _owner(mod)
    destination = Path(path_key(destination))
    return tuple(sorted(
        (owner, path_key(path)) for owner, path, subtree in claims
        if owner != source and (path == destination or subtree and destination.is_relative_to(path)
                                or directory and path.is_relative_to(destination))
    ))


def _snapshot(path: Path, token: PathToken | None, deep: bool) -> tuple:
    return tree_token(path) if deep and token is not None and token[2] == "dir" else ()


def plan_install_members(mod: ModItem, claims: tuple) -> tuple[InstallMember, ...]:
    validate_custom_destination(mod)
    root = deployment_root(mod)
    own = {
        (path_key(member.src), path_key(member.dest)): (created, token, tree)
        for member, created, token, tree in (*receipt_snapshots(mod), *legacy_snapshots(mod))
    }
    uses_tree = uses_deployment_tree(mod)
    result = []
    blocked = []
    mapped_paths = set()
    for file in mod.deployment_files:
        destination = file.dest.absolute()
        if any(destination.is_relative_to(path) for path in blocked):
            continue
        if path_key(destination) in mapped_paths:
            raise ValueError(str(destination))
        mapped_paths.add(path_key(destination))
        merge = uses_tree and file.is_dir
        parents = directory_chain(root, destination.parent, missing=True)
        source_parents = ()
        if mod.custom_settings.selected_files is not None:
            source_parents = source_directories(mod.src, file.src if file.is_dir else file.src.parent)
        source = path_token(file.src)
        current = path_token(destination)
        source_path = file.src.resolve()
        target_path = destination.parent.resolve() / destination.name
        if target_path.is_relative_to(source_path) or source_path.is_relative_to(target_path):
            raise ValueError(str(destination))
        if source is None or source[2] not in ("file", "dir"):
            raise OSError(str(file.src))
        source_tree = _snapshot(file.src, source, mod.copy_install and not merge)
        destination_tree = _snapshot(destination, current, not merge)
        if mod.copy_install and any(token[2] not in ("file", "dir") for _, token in source_tree):
            raise ValueError(str(file.src))
        owned_snapshot = own.get((path_key(file.src), path_key(file.dest)))
        owned = False
        if owned_snapshot is not None:
            created, owned_token, owned_tree = owned_snapshot
            owned = (directory_identity(current) == directory_identity(owned_token) if created
                     else current == owned_token and destination_tree == owned_tree)
        compatible = current is not None and current[2] == ("dir" if file.is_dir else "file")
        conflict = None
        other = _owners_at(mod, destination, file.is_dir and not merge, claims)
        if (current is not None or other) and (other or not owned and not (merge and compatible)):
            conflict = InstallConflict(
                mod.name, file.src, file.dest,
                compatible and not merge and not other,
                source[3] if source[2] == "file" else None,
                current[3] if current is not None and current[2] == "file" else None,
                source[4], current[4] if current is not None else None,
                (source, source_tree), (current, destination_tree, parents), (_owner(mod), other),
            )
            if merge:
                blocked.append(destination)
        result.append(InstallMember(
            file, source, current, destination_tree, source_tree, parents, merge, owned, conflict, source_parents,
        ))
    return tuple(result)


def plan_install_conflicts(mods: Sequence[ModItem]) -> tuple[InstallConflict, ...]:
    claims = ownership_index(mods)
    conflicts = []
    selected_paths = []
    for mod in mods:
        try:
            members = plan_install_members(mod, claims)
        except (OSError, RuntimeError, ValueError):
            continue
        conflicts.extend(member.conflict for member in members if member.conflict is not None)
        selected_paths.extend((_owner(mod), Path(path_key(item.file.dest)), item.file.is_dir)
                              for item in members if not item.merge_directory and item.conflict is None)
        claims = (*claims, *selected_paths)
        selected_paths.clear()
    return tuple(conflicts)
