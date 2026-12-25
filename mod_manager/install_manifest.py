from __future__ import annotations

import os
import stat
from pathlib import Path

from .archive_backend import safe_relative_path
from .custom_mod_settings import is_link_to, validate_custom_destination
from .mod_file_selection import validate_selected_files
from .models import ModFile, ModItem

DEPLOYMENT_KEY = "deployment"
RECEIPT_VERSION = 1
PathToken = tuple[int, int, str, int, int, int]


def path_token(path: Path) -> PathToken | None:
    try:
        status = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
        kind = "link"
    elif stat.S_ISDIR(status.st_mode):
        kind = "dir"
    elif stat.S_ISREG(status.st_mode):
        kind = "file"
    else:
        kind = "other"
    return (status.st_dev, status.st_ino, kind, status.st_size, status.st_mtime_ns,
            getattr(status, "st_birthtime_ns", 0))


def directory_identity(token: PathToken | None) -> tuple | None:
    return (*token[:3], token[5]) if token is not None and token[2] == "dir" else None


def tree_token(path: Path) -> tuple[tuple[str, PathToken], ...]:
    def walk(directory: Path):
        for child in sorted(directory.iterdir()):
            token = path_token(child)
            if token is None:
                raise FileNotFoundError(child)
            yield child.relative_to(path).as_posix(), token
            if token[2] == "dir":
                yield from walk(child)

    return tuple(walk(path))


def uses_contents(mod: ModItem) -> bool:
    return mod.custom_settings.mode == "custom" and mod.custom_settings.layout == "contents"


def uses_deployment_tree(mod: ModItem) -> bool:
    return mod.custom_settings.selected_files is not None or uses_contents(mod)


def deployment_root(mod: ModItem) -> Path:
    return mod.dest.parent.absolute()


def deployment_files(mod: ModItem) -> tuple[ModFile, ...]:
    selected = mod.custom_settings.selected_files
    if selected is not None:
        validate_selected_files(mod.src, selected)
        root = deployment_root(mod) if uses_contents(mod) else mod.dest
        files = tuple(ModFile(mod.src / relative, root / relative, False) for relative in map(Path, selected))
        directories = {parent for file in files for parent in file.src.parents
                       if parent.is_relative_to(mod.src) and (parent != mod.src or not uses_contents(mod))}
        ordered = sorted(directories, key=lambda path: (len(path.parts), path))
        return (*(ModFile(path, root / path.relative_to(mod.src), True) for path in ordered), *files)
    if not uses_contents(mod):
        return mod.install_files
    root = deployment_root(mod)
    result = []
    for member in mod.install_files:
        if not member.is_dir:
            result.append(ModFile(member.src, root / member.src.name, False))
            continue
        if directory_identity(path_token(member.src)) is None:
            raise ValueError(str(member.src))
        for relative, token in tree_token(member.src):
            if token[2] not in ("dir", "file"):
                raise ValueError(str(member.src / relative))
            result.append(ModFile(member.src / relative, root / relative, token[2] == "dir"))
    return tuple(result)


def path_key(path: Path) -> str:
    path = path.absolute()
    return os.path.normcase(str(path.parent.resolve() / path.name))


def receipt_binding(mod: ModItem) -> dict:
    return {
        "version": RECEIPT_VERSION,
        "profile": (mod.deployment_config or {}).get("active_game_profile_id") or "",
        "root": path_key(deployment_root(mod)),
        "source": path_key(mod.src),
    }


def active_receipt(mod: ModItem) -> dict:
    receipt = mod.deployment_receipt
    if isinstance(receipt, dict) and all(receipt.get(key) == value for key, value in receipt_binding(mod).items()):
        return receipt
    return {}


def receipt_claims(mod: ModItem) -> tuple[tuple[Path, bool], ...]:
    return recorded_claims(active_receipt(mod), deployment_root(mod))


def recorded_claims(receipt: dict, root: Path) -> tuple[tuple[Path, bool], ...]:
    files = receipt.get("files", {})
    if not isinstance(files, dict):
        return ()
    claims = []
    for relative, entry in files.items():
        try:
            destination = root / safe_relative_path(relative)
            if not isinstance(entry, dict) or destination == root:
                continue
            directory_chain(root, destination.parent)
            token = path_token(destination)
            if token is not None:
                recorded = entry.get("token")
                if isinstance(recorded, list) and len(recorded) == len(token):
                    claims.append((destination, token[2] == "dir" or recorded[2] == "dir"))
        except (OSError, TypeError, RuntimeError, ValueError):
            continue
    return tuple(claims)


def directory_chain(root: Path, parent: Path, *, missing: bool = False) -> tuple:
    chain = []
    for path in (root, *(root / part for part in reversed(parent.relative_to(root).parents) if part.parts), parent):
        if chain and chain[-1][0] == path:
            continue
        token = path_token(path)
        identity = directory_identity(token)
        if identity is None and (token is not None or not missing):
            raise ValueError(str(path))
        chain.append((path, identity))
    return tuple(chain)


def receipt_entry(mod: ModItem, member: ModFile, token: PathToken) -> dict:
    return {
        "source": member.src.absolute().relative_to(mod.src.parent.absolute()).as_posix(),
        "token": list(token),
        "tree": [[relative, list(child)] for relative, child in tree_token(member.dest)] if token[2] == "dir" else [],
    }


def receipt_snapshots(mod: ModItem) -> tuple[tuple[ModFile, bool, PathToken, tuple], ...]:
    root = deployment_root(mod)
    receipt = active_receipt(mod)
    result = []
    for kind in ("files", "dirs"):
        entries = receipt.get(kind)
        if not isinstance(entries, dict):
            continue
        for relative, entry in entries.items():
            if not isinstance(relative, str) or not isinstance(entry, dict) or not isinstance(entry.get("source"), str):
                continue
            try:
                destination = root / safe_relative_path(relative)
                source = mod.src.parent / safe_relative_path(entry["source"])
                if destination == root:
                    continue
                directory_chain(root, destination.parent)
                token = path_token(destination)
                if token is None:
                    continue
                tree = ()
                if kind == "dirs":
                    matches = list(directory_identity(token) or ()) == entry.get("token")
                elif token[2] == "dir":
                    tree = tree_token(destination)
                    matches = (list(token) == entry.get("token")
                               and [[relative, list(child)] for relative, child in tree] == entry.get("tree"))
                else:
                    matches = list(token) == entry.get("token")
                    if matches and token[2] == "link":
                        matches = is_link_to(destination, source)
                if matches:
                    result.append((ModFile(source, destination, token[2] == "dir"), kind == "dirs", token, tree))
            except (OSError, RuntimeError, ValueError):
                continue
    return tuple(result)


def receipt_files(mod: ModItem) -> tuple[tuple[ModFile, bool], ...]:
    return tuple((member, created) for member, created, _token, _tree in receipt_snapshots(mod))


def verified_deployment_files(mod: ModItem) -> tuple[ModFile, ...]:
    return tuple(member for member, _created in receipt_files(mod))


def legacy_snapshots(mod: ModItem) -> tuple[tuple[ModFile, bool, PathToken, tuple], ...]:
    validate_custom_destination(mod)
    root = deployment_root(mod)
    owned = []
    copies = dict(mod.custom_copies)
    recorded_paths = {path_key(path) for path, _directory in receipt_claims(mod)}
    for member in mod.install_files:
        if path_key(member.dest) in recorded_paths:
            continue
        directory_chain(root, member.dest.absolute().parent, missing=True)
        token = path_token(member.dest)
        if token is None:
            continue
        if token[2] == "link" and is_link_to(member.dest, member.src):
            owned.append((member, False, token, ()))
        elif (mod.custom_settings.mode == "custom" and mod.copy_install
              and token[2] == ("dir" if member.is_dir else "file")
              and token[:2] == copies.get(member.dest.name)):
            owned.append((member, False, token, tree_token(member.dest) if member.is_dir else ()))
    return tuple(owned)


def legacy_owned_files(mod: ModItem) -> tuple[ModFile, ...]:
    return tuple(member for member, _created, _token, _tree in legacy_snapshots(mod))


def installation_state(mod: ModItem) -> tuple[bool, bool]:
    try:
        expected = deployment_files(mod)
        owned = (*verified_deployment_files(mod), *legacy_owned_files(mod))
    except (OSError, RuntimeError, ValueError):
        return False, bool(verified_deployment_files(mod))
    keys = {(path_key(member.src), path_key(member.dest)) for member in owned if member.dest.exists()}
    use_tree = uses_deployment_tree(mod)
    required = [member for member in expected if not (use_tree and member.is_dir)]
    if use_tree:
        parent_keys = {path_key(member.dest.parent) for member in expected}
        required.extend(member for member in expected if member.is_dir and path_key(member.dest) not in parent_keys)

    existing_dirs = active_receipt(mod).get("existing_dirs")

    def satisfied(member: ModFile) -> bool:
        key = path_key(member.src), path_key(member.dest)
        if key in keys:
            return True
        if use_tree and member.is_dir and isinstance(existing_dirs, dict):
            relative = member.dest.absolute().relative_to(deployment_root(mod)).as_posix()
            identity = directory_identity(path_token(member.dest))
            return identity is not None and list(identity) == existing_dirs.get(relative)
        return False

    complete = bool(required) and all(satisfied(member) for member in required)
    return complete, bool(owned or any(satisfied(member) for member in required)) and not complete
