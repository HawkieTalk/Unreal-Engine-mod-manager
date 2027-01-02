from __future__ import annotations

import ctypes
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import RLock

from .custom_mod_settings import (
    CUSTOM_INSTALL_KEY, copy_receipts, custom_record, is_link_to, load_install_records, validate_custom_destination,
    validate_saved_mod_settings,
)
from .i18n import t
from .install_conflicts import InstallDecisions, InstallMember, ownership_index, plan_install_members
from .install_manifest import (
    DEPLOYMENT_KEY, active_receipt, deployment_root, directory_chain, directory_identity, legacy_snapshots, path_key,
    path_token, receipt_binding, receipt_entry, receipt_snapshots, tree_token, uses_deployment_tree,
)
from .mod_file_selection import source_directories
from .links import (
    TARGET_EXISTS, UNSUPPORTED_LINK_MESSAGE, UNSUPPORTED_LINKS, copy_path, mklink, mklink_batch,
    supports_batch_link_path,
)
from .log import logger
from .models import ModFile, ModItem, OperationFailure, OperationItem, OperationResult
from .progress import report_preset_progress
from .platform_utils import is_windows
from .storage import load_mod_records, save_mod_records
from .storage_policy import profile_config, storage_policy

deployment_lock = RLock()


class InstallError(OSError):
    def __init__(self, member: ModFile, message: str, code: str = "") -> None:
        super().__init__(message)
        self.member = member
        self.code = code


def _move_no_replace(source: Path, destination: Path) -> None:
    if os.name == "nt":
        source.rename(destination)
        return
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = library.renamex_np(os.fsencode(source), os.fsencode(destination), 4)
    elif hasattr(library, "renameat2"):
        result = library.renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    else:
        raise OSError(f"Exclusive rename unavailable for {destination}")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


def _record_key(mod: ModItem) -> str:
    cfg = mod.deployment_config or {}
    if mod.custom_install_key:
        return mod.custom_install_key
    if cfg.get("mods_source_dir"):
        return mod.src.absolute().relative_to(Path(cfg["mods_source_dir"]).expanduser().absolute()).as_posix()
    return mod.name


def _refresh(mod: ModItem) -> ModItem:
    cfg = profile_config() or mod.deployment_config or {}
    records = load_install_records(cfg)
    validate_saved_mod_settings(cfg, records, mod)
    validate_custom_destination(mod)
    stored = custom_record(records, mod.name, _record_key(mod))
    return replace(mod, deployment_config=cfg, deployment_receipt=stored.get(DEPLOYMENT_KEY),
                   custom_copies=copy_receipts(stored))


def _save_receipt(mod: ModItem, receipt: dict | None) -> None:
    records = load_mod_records()
    validate_saved_mod_settings(mod.deployment_config, records, mod)
    key = _record_key(mod)
    current = custom_record(records, mod.name, key)
    if current.get(DEPLOYMENT_KEY) != mod.deployment_receipt:
        raise ValueError(t("custom_mod_settings_changed"))
    if receipt is None and not current:
        return
    entries = records.setdefault(mod.name, {}).setdefault(CUSTOM_INSTALL_KEY, {})
    if not isinstance(entries, dict):
        raise ValueError(t("custom_mod_invalid_settings"))
    stored = entries.setdefault(key, {})
    if not isinstance(stored, dict):
        raise ValueError(t("custom_mod_invalid_settings"))
    if receipt is None:
        stored.pop(DEPLOYMENT_KEY, None)
    else:
        stored[DEPLOYMENT_KEY] = receipt
    stored.pop("copies", None)
    save_mod_records(records, sync_legacy=False)


def _changed(member: ModFile) -> InstallError:
    return InstallError(member, TARGET_EXISTS.format(member.dest))


def _same_moved_path(before: tuple, after: tuple | None) -> bool:
    return after is not None and before[:5] == after[:5]


def _select_members(
    mod: ModItem, plan: tuple[InstallMember, ...], overwrite: bool, decisions: InstallDecisions | None,
) -> tuple[list[InstallMember], list[InstallMember], int]:
    files, directories = [], []
    skipped = 0
    sources = tuple(Path(path_key(member.src)) for member in mod.install_files)
    selected_decisions = [(choice, action) for choice, action in (decisions or {}).items()
                          if choice.mod == mod.name
                          and any(Path(path_key(choice.source)).is_relative_to(source) for source in sources)]
    approved = {(path_key(choice.source), path_key(choice.destination)): choice
                for choice, action in selected_decisions if action == "replace"}
    skipped_paths = [(Path(path_key(choice.source)), Path(path_key(choice.destination)))
                     for choice, action in selected_decisions if action == "skip"]
    for member in plan:
        conflict = member.conflict
        key = (path_key(member.file.src), path_key(member.file.dest))
        if any(Path(key[0]).is_relative_to(source) and Path(key[1]).is_relative_to(destination)
               for source, destination in skipped_paths):
            skipped += 1
            continue
        if key in approved and approved.pop(key) != conflict:
            raise _changed(member.file)
        if conflict is not None:
            action = (decisions or {}).get(conflict)
            if action == "skip":
                skipped += 1
                continue
            if not conflict.replaceable or (action != "replace" and not (decisions is None and overwrite)):
                raise _changed(member.file)
        if (member.owned and mod.copy_install and overwrite and decisions is None and member.destination_token
                and member.destination_token[2] in ("file", "dir")):
            member = replace(member, owned=False)
        (directories if member.merge_directory else files).append(member)
    if approved:
        raise _changed(ModFile(mod.src, mod.dest, mod.is_dir))
    return files, directories, skipped


class _Deployment:
    def __init__(self, root: Path, workspace: Path) -> None:
        self.root = root
        self.workspace = workspace
        self.root_identity = directory_identity(path_token(root))
        self.workspace_identity = directory_identity(path_token(workspace))
        self.published = []
        self.backups = []
        self.created = {}

    def move(self, source: Path, destination: Path) -> None:
        _move_no_replace(source, destination)

    def create_directory(self, directory: Path) -> None:
        directory.mkdir()

    def check_parents(self, item: InstallMember) -> None:
        self.check_workspace()
        for path, expected in item.parents:
            actual = directory_identity(path_token(path))
            if actual is None or actual != self.created.get(path, expected):
                raise _changed(item.file)

    def check_workspace(self) -> None:
        if (directory_identity(path_token(self.root)) != self.root_identity
                or directory_identity(path_token(self.workspace)) != self.workspace_identity):
            raise FileExistsError(TARGET_EXISTS.format(self.workspace))

    def discard_workspace(self) -> None:
        self.check_workspace()
        shutil.rmtree(self.workspace)

    def backup(self, destination: Path, token: tuple, tree: tuple) -> None:
        self.check_workspace()
        parents = directory_chain(self.root, destination.parent)
        if path_token(destination) != token or token[2] == "dir" and tree_token(destination) != tree:
            raise FileExistsError(TARGET_EXISTS.format(destination))
        backup = self.workspace / f"backup-{len(self.backups)}"
        self.move(destination, backup)
        self.backups.append((destination, backup, parents))
        if not _same_moved_path(token, path_token(backup)) or token[2] == "dir" and tree_token(backup) != tree:
            raise FileExistsError(TARGET_EXISTS.format(destination))

    def rollback(self) -> list[str]:
        errors = []
        for destination, staged, token, tree, parents in reversed(self.published):
            try:
                self.check_workspace()
                if directory_chain(self.root, destination.parent) != parents:
                    raise FileExistsError(TARGET_EXISTS.format(destination.parent))
                if path_token(destination) != token or token[2] == "dir" and tree_token(destination) != tree:
                    raise FileExistsError(TARGET_EXISTS.format(destination))
                _move_no_replace(destination, staged)
            except (OSError, ValueError) as error:
                errors.append(str(error))
        for destination, backup, parents in reversed(self.backups):
            try:
                self.check_workspace()
                if directory_chain(self.root, destination.parent) != parents:
                    raise FileExistsError(TARGET_EXISTS.format(destination.parent))
                _move_no_replace(backup, destination)
            except (OSError, ValueError) as error:
                errors.append(str(error))
        for directory, identity in reversed(self.created.items()):
            try:
                self.check_workspace()
                directory_chain(self.root, directory.parent)
                if directory_identity(path_token(directory)) == identity:
                    directory.rmdir()
            except (OSError, ValueError) as error:
                errors.append(str(error))
        return errors


def _check_stage_result(
    mod: ModItem, item: InstallMember, stage: Path, result: tuple[bool, str],
) -> None:
    ok, message = result
    if not ok:
        code = UNSUPPORTED_LINKS if message == UNSUPPORTED_LINK_MESSAGE else ""
        if mod.custom_settings.mode == "custom":
            if code:
                code = "custom_unsupported_links"
                message = t("custom_mod_links_unsupported")
            else:
                code = "custom_install_failed"
        raise InstallError(item.file, message, code)
    if path_token(stage) is None:
        raise InstallError(item.file, str(stage))


@dataclass
class _StagedInstall:
    transaction: _Deployment
    files: list[InstallMember]
    stages: list[Path]
    receipt: dict | None
    outcomes: list[tuple[bool, str]] = field(default_factory=list)


def _new_deployment(root: Path) -> _Deployment:
    directory_chain(root, root)
    workspace = Path(tempfile.mkdtemp(prefix=".mod-deploy-", dir=root))
    return _Deployment(root, workspace)


def _validate_source(item: InstallMember, mod: ModItem) -> None:
    source = item.file.src
    if item.source_parents and source_directories(
        mod.src, source if item.file.is_dir else source.parent,
    ) != item.source_parents:
        raise _changed(item.file)
    if path_token(source) != item.source_token or (
        mod.copy_install and item.file.is_dir and not item.merge_directory and tree_token(source) != item.source_tree
    ):
        raise _changed(item.file)


def _receipt_dict(mod: ModItem) -> dict:
    previous = active_receipt(mod)
    previous_entries = {key: previous.get(key) for key in ("files", "dirs", "existing_dirs")}
    return {**receipt_binding(mod), **{key: dict(entries) if isinstance(entries, dict) else {}
                                      for key, entries in previous_entries.items()}}


def _install(
    mod: ModItem, transaction: _Deployment, files: list[InstallMember], directories: list[InstallMember], skipped: int,
    prepared: _StagedInstall | None = None,
) -> str:
    root, workspace = transaction.root, transaction.workspace
    if prepared is None:
        staged_files = [(item, workspace / f"new-{index}") for index, item in enumerate(files) if not item.owned]
        stage_file = copy_path if mod.copy_install else mklink
        for item, staged in staged_files:
            transaction.check_workspace()
            if item.source_parents:
                _validate_source(item, mod)
            _check_stage_result(mod, item, staged, stage_file(item.file.src, staged))
    else:
        staged_files = list(zip(files, prepared.stages, strict=True))
        transaction.check_workspace()
        for (item, staged), outcome in zip(staged_files, prepared.outcomes, strict=True):
            _check_stage_result(mod, item, staged, outcome)
    for item in (*files, *directories):
        _validate_source(item, mod)

    receipt = _receipt_dict(mod)
    source_dirs_with_children = {item.dest.absolute().parent for item in mod.deployment_files}
    necessary_dirs = {parent for item in files for parent in item.file.dest.absolute().parents}
    for item in directories:
        destination = item.file.dest.absolute()
        if destination not in source_dirs_with_children:
            necessary_dirs.update((destination, *destination.parents))
    necessary_dirs.intersection_update(item.file.dest.absolute() for item in directories)
    for item in directories:
        destination = item.file.dest.absolute()
        if destination not in necessary_dirs:
            continue
        transaction.check_parents(item)
        relative = destination.relative_to(root).as_posix()
        current = path_token(destination)
        if directory_identity(current) != directory_identity(item.destination_token) or (
            current is not None and directory_identity(current) is None
        ):
            raise _changed(item.file)
        if current is None:
            transaction.create_directory(destination)
            identity = directory_identity(path_token(destination))
            if identity is None:
                raise _changed(item.file)
            transaction.created[destination] = identity
            receipt["dirs"][relative] = {
                "source": item.file.src.absolute().relative_to(mod.src.parent.absolute()).as_posix(),
                "token": list(identity),
            }
        elif destination not in source_dirs_with_children and relative not in receipt["dirs"]:
            receipt["existing_dirs"][relative] = list(directory_identity(current))

    for item, staged in staged_files:
        destination = item.file.dest.absolute()
        transaction.check_parents(item)
        _validate_source(item, mod)
        if item.destination_token is not None:
            transaction.backup(destination, item.destination_token, item.destination_tree)
        token = path_token(staged)
        if token is None or prepared is not None and (token[2] != "link" or not is_link_to(staged, item.file.src)):
            raise _changed(item.file)
        tree = tree_token(staged) if token[2] == "dir" else ()
        parents = directory_chain(root, destination.parent)
        transaction.move(staged, destination)
        transaction.published.append((destination, staged, token, tree, parents))
        final_token = path_token(destination)
        if not _same_moved_path(token, final_token):
            raise _changed(item.file)
        transaction.published[-1] = (destination, staged, final_token, tree, parents)

    published = {destination: (token, tree) for destination, _, token, tree, _ in transaction.published}
    for item in files:
        destination = item.file.dest.absolute()
        transaction.check_parents(item)
        token = path_token(destination)
        expected, tree = published.get(destination, (item.destination_token, item.destination_tree))
        if token is None or token != expected or token[2] == "dir" and tree_token(destination) != tree:
            raise _changed(item.file)
        receipt["files"][destination.relative_to(root).as_posix()] = receipt_entry(mod, item.file, token)
    if not files and not necessary_dirs:
        return "skipped"
    _save_receipt(mod, receipt)
    return "partial" if skipped else "installed"


def _uninstall(mod: ModItem, transaction: _Deployment, owned: tuple) -> str:
    for member, created, token, tree in sorted(owned, key=lambda item: len(item[0].dest.parts), reverse=True):
        destination = member.dest.absolute()
        directory_chain(transaction.root, destination.parent)
        current = path_token(destination)
        if created:
            if directory_identity(current) != directory_identity(token) or any(destination.iterdir()):
                continue
            token = current
        transaction.backup(destination, token, tree)
    _save_receipt(mod, None)
    return "uninstalled"


def _run(
    mod: ModItem, installing: bool, overwrite: bool = False, decisions: InstallDecisions | None = None,
    prepared: _StagedInstall | None = None,
) -> OperationItem:
    failure_action = "installed" if installing else "uninstalled"
    configured = profile_config()
    cfg = configured if configured is not None else mod.deployment_config or {}
    from .versions import version_lock

    with version_lock(cfg), storage_policy(config=cfg):
        transaction = prepared.transaction if prepared is not None else None
        retain_workspace = False
        try:
            mod = _refresh(mod)
            root = deployment_root(mod)
            if prepared is not None:
                if mod.deployment_receipt != prepared.receipt:
                    raise ValueError(t("custom_mod_settings_changed"))
                files, directories, skipped = prepared.files, [], 0
            elif installing:
                plan = plan_install_members(mod, ownership_index([mod]))
                files, directories, skipped = _select_members(mod, plan, overwrite, decisions)
                if not files and not directories:
                    return OperationItem(mod.name, "skipped", True, "OK")
            else:
                owned = (*receipt_snapshots(mod), *legacy_snapshots(mod))
                if not owned and not active_receipt(mod).get("existing_dirs"):
                    return OperationItem(mod.name, "uninstalled", False, t("already_removed"))
            if transaction is None:
                transaction = _new_deployment(root)
            action = (_install(mod, transaction, files, directories, skipped, prepared) if installing
                      else _uninstall(mod, transaction, owned))
            result = OperationItem(mod.name, action, True, "OK")
        except (OSError, RuntimeError, ValueError) as error:
            rollback = transaction.rollback() if transaction is not None else []
            retain_workspace = bool(rollback)
            message = str(error)
            if rollback:
                message = "\n".join((message, str(transaction.workspace), *rollback))
            member = error.member if isinstance(error, InstallError) else ModFile(mod.src, mod.dest, mod.is_dir)
            code = error.code if isinstance(error, InstallError) else ""
            result = OperationItem(mod.name, failure_action, False, message,
                                   (OperationFailure(member.src, member.dest, message, code),), mod if installing else None)
        if transaction is not None and not retain_workspace:
            try:
                transaction.discard_workspace()
            except OSError as error:
                message = f"{transaction.workspace}\n{error}"
                cleanup_failure = OperationFailure(mod.src, transaction.workspace, message, "deployment_cleanup")
                result = replace(result, message=message if result.success else f"{result.message}\n{message}",
                                 failures=(*result.failures, cleanup_failure))
        return result


def install_mod(mod: ModItem, overwrite: bool, decisions: InstallDecisions | None) -> OperationItem:
    return _run(mod, True, overwrite, decisions)


def _other_path_owners(paths: list[tuple[Path, ...]], compared: list[tuple[Path, ...]]) -> set[int]:
    exact_owners = defaultdict(set)
    descendant_owners = defaultdict(set)
    for index, members in enumerate(compared):
        for path in members:
            exact_owners[path].add(index)
            for parent in path.parents:
                descendant_owners[parent].add(index)
    return {
        index for index, members in enumerate(paths)
        if any(descendant_owners.get(path, set()) - {index}
               or any(exact_owners.get(parent, set()) - {index} for parent in (path, *path.parents))
               for path in members)
    }


def _batch_candidates(
    mods: Sequence[ModItem], overwrite: bool, decisions: InstallDecisions | None,
) -> dict[int, tuple[ModItem, list[InstallMember]]]:
    eligible = [index for index, mod in enumerate(mods) if not mod.copy_install and not uses_deployment_tree(mod)]
    if len(eligible) < 2:
        return {}
    configured = profile_config()
    refreshed = {}
    destinations, sources = [], []
    for mod in mods:
        try:
            destinations.append(tuple(Path(path_key(member.dest)) for member in mod.deployment_files))
        except (OSError, RuntimeError, ValueError):
            destinations.append((Path(path_key(deployment_root(mod))),))
        sources.append(tuple(Path(path_key(member.src)) for member in mod.install_files))
    dependent = (_other_path_owners(destinations, destinations) | _other_path_owners(sources, sources)
                 | _other_path_owners(destinations, sources) | _other_path_owners(sources, destinations))
    for index in eligible:
        if index in dependent:
            continue
        mod = mods[index]
        cfg = configured if configured is not None else mod.deployment_config or {}
        try:
            with storage_policy(config=cfg):
                refreshed[index] = _refresh(mod)
        except (OSError, RuntimeError, ValueError):
            continue
    if len(refreshed) < 2:
        return {}
    with storage_policy():
        claims = ownership_index(tuple(refreshed.values()))
    candidates = {}
    for index, mod in refreshed.items():
        try:
            members = plan_install_members(mod, claims)
            if not members or any(
                item.conflict is not None or item.destination_token is not None or item.merge_directory
                or any(identity is None for _, identity in item.parents)
                or not supports_batch_link_path(item.file.src.absolute())
                or not supports_batch_link_path(item.file.dest.absolute())
                for item in members
            ):
                continue
            files, directories, skipped = _select_members(mod, members, overwrite, decisions)
            if files and not directories and not skipped:
                candidates[index] = (mod, files)
        except (OSError, RuntimeError, ValueError):
            continue
    return candidates


def _stage_batch(
    mods: Sequence[ModItem], overwrite: bool, decisions: InstallDecisions | None, prepared: dict[int, _StagedInstall],
) -> None:
    try:
        candidates = _batch_candidates(mods, overwrite, decisions)
    except (OSError, RuntimeError, ValueError):
        return
    if len(candidates) < 2:
        return
    for index, (mod, files) in candidates.items():
        try:
            transaction = _new_deployment(deployment_root(mod))
        except (OSError, RuntimeError, ValueError):
            continue
        stages = [transaction.workspace / f"new-{position}" for position, _ in enumerate(files)]
        prepared[index] = _StagedInstall(transaction, files, stages, mod.deployment_receipt)
    requests, batch = [], []
    for index, install in tuple(prepared.items()):
        try:
            if not all(supports_batch_link_path(stage) for stage in install.stages):
                install.transaction.discard_workspace()
                del prepared[index]
                continue
            for item in install.files:
                install.transaction.check_parents(item)
        except OSError as error:
            install.outcomes = [(False, str(error))] * len(install.files)
            continue
        batch.append(install)
        requests.extend((item.file.src.absolute(), stage, item.file.is_dir)
                        for item, stage in zip(install.files, install.stages, strict=True))
    if requests:
        report_preset_progress("preset_install_batch", total=len(batch))
        try:
            outcomes = mklink_batch(requests)
            if len(outcomes) != len(requests):
                raise RuntimeError("Incomplete link staging results")
        except Exception as error:
            outcomes = [(False, str(error))] * len(requests)
        offset = 0
        for install in batch:
            end = offset + len(install.files)
            install.outcomes = outcomes[offset:end]
            offset = end


def install_mods(
    mods: Sequence[ModItem], overwrite: bool, decisions: InstallDecisions | None,
    *, should_cancel: Callable[[], bool] | None = None,
) -> OperationResult:
    results = []
    cancelled = False

    def process(mod: ModItem, prepared_install: _StagedInstall | None = None) -> None:
        report_preset_progress("progress_installing", mod.name, item_action="install", item_state="started")
        result = (install_mod(mod, overwrite, decisions) if prepared_install is None
                  else _run(mod, True, overwrite, decisions, prepared_install))
        results.append(result)
        report_preset_progress("progress_installing", mod.name, item_action="install", item_state="finished",
                               item_result=result)

    if len(mods) < 2 or not is_windows():
        for mod in mods:
            if should_cancel is not None and should_cancel():
                cancelled = True
                break
            process(mod)
        return OperationResult(tuple(results), cancelled)
    with deployment_lock:
        prepared: dict[int, _StagedInstall] = {}
        try:
            _stage_batch(mods, overwrite, decisions, prepared)
            for index, mod in enumerate(mods):
                if should_cancel is not None and should_cancel():
                    cancelled = True
                    break
                process(mod, prepared.get(index))
                prepared.pop(index, None)
        finally:
            for install in prepared.values():
                transaction = install.transaction
                if transaction.published or transaction.backups or transaction.created:
                    continue
                try:
                    transaction.discard_workspace()
                except OSError as error:
                    logger.warning("Could not remove deployment workspace: %s", error)
    return OperationResult(tuple(results), cancelled)


def uninstall_mod(mod: ModItem) -> OperationItem:
    return _run(mod, False)
