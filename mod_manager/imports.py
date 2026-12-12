from __future__ import annotations

from .i18n import t

import shutil
import os
import stat
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable
from threading import Event

from .archive_backend import ARCHIVE_EXTENSIONS, ArchiveError, extract_archive, safe_relative_path
from .custom_mod_settings import custom_import_targets, register_custom_import
from .import_registry import register_directory_mod
from .mod_modes import RESERVED_MOD_DIRECTORIES, directory_mode
from .import_io import check_cancelled, copy_import_file
from .log import logger
from .progress import report
from .mods import IMAGE_EXTENSIONS, discover_mods, ensure_mod_records, import_mod_image, parse_extensions, parse_group_extensions


ConflictResolver = Callable[[str], str]


def ignored_extensions(cfg: dict) -> set[str]:
    return {"." + token.strip().lstrip(".").lower() for token in str(cfg.get("import_ignore_extensions") or "").split(",") if token.strip().lstrip(".")}


def ignored_file(path: Path, cfg: dict) -> bool:
    return path.suffix.lower() in ignored_extensions(cfg)


@dataclass(frozen=True)
class ImportUnit:
    name: str
    members: tuple[Path, ...]


@dataclass
class _ArchiveDraft:
    mode: str
    preserve_structure: bool
    selected: set[int]
    images: dict[int, Path] = field(default_factory=dict)
    root: Path = Path(".")


@dataclass
class PreparedArchive:
    name: str
    root: Path
    units: list[ImportUnit]
    owner: tempfile.TemporaryDirectory | None = None
    mode: str = "together"
    preserve_structure: bool = False
    selected: set[int] = field(default_factory=set)
    images: dict[int, Path] = field(default_factory=dict)
    source_name: str = ""
    directory_mode: bool = False
    artwork: tuple[Path, ...] = ()
    import_root: Path = Path(".")
    custom_units: list[ImportUnit] = field(default_factory=list)
    custom_mod_mode: str = "standard"
    custom: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self._regular_units = self.units
        self._regular_directory_mode = self.directory_mode
        self._regular_artwork = self.artwork
        self._drafts = {
            "regular": self._draft(),
            "standard": _ArchiveDraft("separate", False, set(range(len(self.custom_units)))),
            "directories": _ArchiveDraft(self.mode, self.preserve_structure, set(range(len(self.custom_units)))),
        }

    @property
    def regular_available(self) -> bool:
        return bool(self._regular_units)

    @property
    def custom_available(self) -> bool:
        return bool(self.custom_units)

    def _draft(self) -> _ArchiveDraft:
        return _ArchiveDraft(self.mode, self.preserve_structure, self.selected, self.images, self.import_root)

    def _draft_key(self) -> str:
        return self.custom_mod_mode if self.custom else "regular"

    def _restore_draft(self) -> None:
        draft = self._drafts[self._draft_key()]
        self.units = self.custom_units if self.custom else self._regular_units
        self.artwork = () if self.custom else self._regular_artwork
        self.directory_mode = self.custom_mod_mode == "directories" if self.custom else self._regular_directory_mode
        self.mode, self.preserve_structure = draft.mode, draft.preserve_structure
        self.selected, self.images, self.import_root = draft.selected, draft.images, draft.root

    def set_import_kind(self, custom: bool) -> None:
        available = self.custom_available if custom else self.regular_available
        if available and custom != self.custom:
            self._drafts[self._draft_key()] = self._draft()
            self.custom = custom
            self._restore_draft()

    def set_custom_mod_mode(self, mode: str) -> None:
        if self.custom and mode != self.custom_mod_mode and mode in ("standard", "directories"):
            self._drafts[self._draft_key()] = self._draft()
            self.custom_mod_mode = mode
            self._restore_draft()

    def close(self) -> None:
        if self.owner is not None:
            self.owner.cleanup()
            self.owner = None


@dataclass(frozen=True)
class PlannedMod:
    name: str
    files: tuple[tuple[Path, Path], ...]
    is_directory: bool
    image: Path | None = None
    replace_existing: bool = False
    directories: tuple[Path, ...] = ()
    custom_mod_mode: str = ""

    @property
    def targets(self) -> tuple[str, ...]:
        return (self.name,) if self.is_directory else tuple(relative.name for _source, relative in self.files)


def _scan_archive(
    root: Path, cfg: dict, cancelled: Event | None,
) -> tuple[list[ImportUnit], list[ImportUnit], tuple[Path, ...]]:
    show_all, extensions, _include_folders = parse_extensions(cfg)
    custom_all, custom_extensions, _custom_folders = parse_extensions({"mod_extensions": cfg.get("custom_mod_extensions")})
    custom_enabled = bool(cfg.get("custom_archive_import"))
    directories = directory_mode(cfg)
    grouped = parse_group_extensions(cfg)
    excluded = ignored_extensions(cfg)
    members, custom_members, artwork = [], [], []
    for source in sorted(root.rglob("*"), key=lambda path: path.as_posix().casefold()):
        check_cancelled(cancelled)
        if source.is_symlink() or (hasattr(source, "is_junction") and source.is_junction()):
            raise ArchiveError(t('linked_import_paths_are_unsupported_value0', value0=f'{source.name}'))
        suffix = source.suffix.lower()
        if not source.is_file() or suffix in excluded:
            continue
        relative = source.relative_to(root)
        safe_relative_path(relative.as_posix())
        if custom_enabled and (custom_all or suffix in custom_extensions):
            custom_members.append(relative)
        if suffix in IMAGE_EXTENSIONS:
            if directories:
                artwork.append(relative)
        elif suffix not in ARCHIVE_EXTENSIONS and (directories or show_all or not extensions or suffix in extensions):
            members.append(relative)
    return group_members(members, grouped), group_members(custom_members, grouped), tuple(artwork)


def group_members(members: list[Path], grouped: list[str], directories: set[Path] | None = None) -> list[ImportUnit]:
    groups = {}
    for member in dict.fromkeys(members):
        key = (member.parent, member.stem.casefold()) if member.suffix.lower() in grouped and member not in (directories or set()) else member
        groups.setdefault(key, []).append(member)
    units = []
    for members in groups.values():
        if len(members) > 1:
            members.sort(key=lambda path: grouped.index(path.suffix.lower()))
        units.append(ImportUnit(members[0].name, tuple(members)))
    return units


def prepare_archive(source: Path, cfg: dict, cancelled: Event | None = None) -> PreparedArchive:
    report("progress_preparing_archive", source.name)
    owner = tempfile.TemporaryDirectory(prefix="mods-archive-")
    root = Path(owner.name) / "content"
    root.mkdir()
    try:
        check_cancelled(cancelled)
        if source.is_dir():
            for path in source.rglob("*"):
                if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                    raise ArchiveError(t('linked_import_paths_are_unsupported_value0', value0=f'{path.name}'))
            shutil.copytree(source, root, dirs_exist_ok=True, copy_function=lambda source, target: copy_import_file(Path(source), Path(target), cancelled))
        else:
            snapshot = Path(owner.name) / f"source{source.suffix.lower()}"
            copy_import_file(source, snapshot, cancelled)
            extract_archive(snapshot, root, cancelled)
        check_cancelled(cancelled)
        units, custom_units, artwork = _scan_archive(root, cfg, cancelled)
        if not units and not custom_units:
            raise ArchiveError(t('no_supported_mod_files_in_value0', value0=f'{source.name}'))
        prepared = PreparedArchive(
            source.name if source.is_dir() else source.stem, root, units, owner,
            str(cfg.get("archive_import_mode") or "together"),
            bool(cfg.get("archive_preserve_structure", False)), set(range(len(units))),
            source_name=source.name, directory_mode=directory_mode(cfg), artwork=artwork,
            custom_units=custom_units, custom_mod_mode="directories" if directory_mode(cfg) else "standard",
        )
        if not units:
            prepared.set_import_kind(True)
        return prepared
    except Exception:
        owner.cleanup()
        raise


def _rename_files(files: tuple[tuple[Path, Path], ...], number: int) -> tuple[tuple[Path, Path], ...]:
    return tuple((source, relative.with_name(f"{relative.stem} ({number}){relative.suffix}")) for source, relative in files)


def _container_files(
    archive: PreparedArchive, choose: ConflictResolver, units: list[ImportUnit] | None = None,
) -> tuple[tuple[Path, Path], ...]:
    groups = []
    for unit in (archive.units if units is None else units):
        base = archive.import_root if archive.mode == "together" and archive.preserve_structure else Path(".")
        files = tuple((archive.root / member, member.relative_to(base) if archive.preserve_structure else Path(member.name)) for member in unit.members)
        names = {relative.as_posix().casefold() for _source, relative in files}
        collisions = [group for group in groups if names & {relative.as_posix().casefold() for _source, relative in group}]
        if collisions:
            decision = choose(f"{archive.name}: {unit.members[0].as_posix()}")
            if decision == "skip":
                continue
            if decision == "replace":
                groups = [group for group in groups if group not in collisions]
            else:
                taken = {relative.as_posix().casefold() for group in groups for _source, relative in group}
                number = 1
                while any(relative.as_posix().casefold() in taken for _source, relative in _rename_files(files, number)):
                    number += 1
                files = _rename_files(files, number)
        groups.append(files)
    return tuple(member for group in groups for member in group)


def _artwork_units(archive: PreparedArchive, parent: Path | None = None) -> list[ImportUnit]:
    return [ImportUnit(path.name, (path,)) for path in archive.artwork
            if parent is None or path.is_relative_to(parent)]


def create_plans(archives: list[PreparedArchive], choose: ConflictResolver) -> list[PlannedMod]:
    plans = []
    for archive in archives:
        custom_mod_mode = archive.custom_mod_mode if archive.custom else ""
        if archive.mode == "together":
            base = archive.import_root if archive.preserve_structure else Path(".")
            if archive.preserve_structure:
                set_archive_root(archive, base)
            units = [unit for unit in [*archive.units, *_artwork_units(archive)]
                     if all(member.is_relative_to(base) for member in unit.members)]
            files = _container_files(archive, choose, units)
            if files:
                plans.append(PlannedMod(archive.name, files, True, custom_mod_mode=custom_mod_mode))
        else:
            for index, unit in enumerate(archive.units):
                if index not in archive.selected:
                    continue
                preserve = archive.preserve_structure
                name = Path(unit.name).stem if preserve or archive.directory_mode else unit.name
                units = [unit, *_artwork_units(archive, unit.members[0].parent)]
                files = _container_files(archive, choose, units)
                plans.append(PlannedMod(
                    name, files, preserve or archive.directory_mode, archive.images.get(index),
                    custom_mod_mode=custom_mod_mode,
                ))
    return plans


def set_archive_root(archive: PreparedArchive, relative: Path) -> None:
    relative = Path(relative)
    if relative != Path("."):
        safe_relative_path(relative.as_posix())
    target = archive.root / relative
    if not target.resolve().is_relative_to(archive.root.resolve()) or not target.is_dir():
        raise ValueError(t("archive_root_invalid"))
    archive.import_root = relative


def resolve_plans(cfg: dict, plans: list[PlannedMod], choose: ConflictResolver, existing_names: set[str] | None = None) -> list[PlannedMod]:
    root = Path(cfg["mods_source_dir"]).expanduser()
    existing = {path.name.casefold() for path in root.iterdir()} if root.exists() else set()
    existing.update(name.casefold() for name in (existing_names or set()))
    accepted = []
    for index, plan in enumerate(plans):
        report("progress_importing_archives", plan.name, index, len(plans))
        safe_relative_path(plan.name)
        taken = existing | {name.casefold() for accepted_plan in accepted for name in accepted_plan.targets} | RESERVED_MOD_DIRECTORIES
        names = {name.casefold() for name in plan.targets}
        collision = bool(names & taken)
        decision = choose(plan.name) if collision and not names.intersection(RESERVED_MOD_DIRECTORIES) else "keep_both"
        if collision:
            if decision == "skip":
                continue
            if decision == "replace":
                accepted = [other for other in accepted if not names & {name.casefold() for name in other.targets}]
                plan = replace(plan, replace_existing=True)
            else:
                number = 1
                original = plan
                while names & taken:
                    if original.is_directory:
                        plan = replace(original, name=f"{original.name} ({number})")
                    else:
                        files = _rename_files(original.files, number)
                        plan = replace(original, name=files[0][1].name, files=files)
                    names = {name.casefold() for name in plan.targets}
                    number += 1
        accepted.append(plan)
    return accepted


def regular_import_tasks(cfg: dict, paths: list[Path], existing: set[str], choose: ConflictResolver) -> list[tuple]:
    if directory_mode(cfg) and any(not path.is_dir() for path in paths):
        raise ValueError(t("directory_mode_import_folders"))
    units = group_members(paths, parse_group_extensions(cfg), {path for path in paths if path.is_dir()})
    plans = [PlannedMod(unit.name, tuple((path, Path(path.name)) for path in unit.members), unit.members[0].is_dir()) for unit in units]
    plans = resolve_plans(cfg, plans, choose, existing)
    tasks = []
    for plan in plans:
        if len(plan.files) > 1:
            tasks.append(("group", plan, "", plan.replace_existing))
        else:
            source = plan.files[0][0]
            tasks.append(("mod", source, plan.name if plan.name != source.name else "", plan.replace_existing))
    return tasks


def _retry_remove(function, name, error) -> None:
    if not isinstance(error[1], PermissionError) or function not in (os.unlink, os.rmdir):
        raise error[1]
    Path(name).chmod(stat.S_IREAD | stat.S_IWRITE)
    function(name)


def _remove_import_path(path: Path) -> None:
    if hasattr(path, "is_junction") and path.is_junction():
        path.rmdir()
    elif path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, onerror=_retry_remove)
    else:
        if path.exists() and not path.is_symlink():
            path.chmod(path.stat().st_mode | stat.S_IWRITE)
        path.unlink(missing_ok=True)


def _validate_replacement(cfg: dict, plan: PlannedMod, root: Path) -> None:
    targets = tuple(target.casefold() for target in plan.targets)
    target_set = set(targets)
    for registered in custom_import_targets(cfg):
        existing = tuple(target.casefold() for target in registered)
        if target_set.intersection(existing) and (not plan.custom_mod_mode or targets != existing):
            raise ValueError(t("custom_import_group_conflict", name=plan.name))
    if plan.custom_mod_mode:
        for mod in discover_mods(cfg):
            members = mod.install_files
            if len(members) > 1 and all(member.src.parent == root for member in members):
                existing_files = {member.src.name.casefold() for member in members}
                if target_set.intersection(existing_files) and target_set != existing_files:
                    raise ValueError(t("custom_import_group_conflict", name=plan.name))


def _publish_files(cfg: dict, plan: PlannedMod, cancelled: Event | None) -> tuple[bool, str]:
    root = Path(cfg["mods_source_dir"]).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix=".mod-import-", dir=root))
    published, backups = [], []
    retain_backups = False
    try:
        payload = workspace / "payload"
        payload.mkdir()
        check_cancelled(cancelled)
        if safe_relative_path(plan.name).name != plan.name or plan.name.casefold() in RESERVED_MOD_DIRECTORIES:
            raise ValueError(t('invalid_mod_name_value0', value0=f'{plan.name}'))
        if plan.replace_existing:
            _validate_replacement(cfg, plan, root)
        for relative in plan.directories:
            (payload / safe_relative_path(relative.as_posix())).mkdir(parents=True, exist_ok=True)
        for source, relative in plan.files:
            relative = safe_relative_path(relative.as_posix())
            target = payload / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_import_file(source, target, cancelled)
        writes = [(payload, root / plan.name)] if plan.is_directory else [(payload / relative, root / relative.name) for _source, relative in plan.files]
        for index, (source, target) in enumerate(writes):
            check_cancelled(cancelled)
            if target.exists() or target.is_symlink():
                if not plan.replace_existing:
                    raise FileExistsError(t('already_exists_value0', value0=f'{target.name}'))
                backup = workspace / f"backup-{index}"
                original = next((path for path in root.iterdir() if path.name.casefold() == target.name.casefold()), target)
                original.rename(backup)
                backups.append((backup, original))
            source.rename(target)
            published.append(target)
        if plan.custom_mod_mode:
            register_custom_import(
                cfg, plan.name, plan.targets, plan.custom_mod_mode, replace_existing=bool(backups),
            )
        else:
            ensure_mod_records([plan.name])
            if plan.is_directory:
                register_directory_mod(cfg, plan.name)
    except Exception as exc:
        recovery_errors = []
        for path in reversed(published):
            try:
                _remove_import_path(path)
            except OSError as recovery_error:
                recovery_errors.append(str(recovery_error))
        for backup, target in reversed(backups):
            try:
                if target.exists() or target.is_symlink():
                    raise FileExistsError(str(target))
                backup.rename(target)
            except OSError as recovery_error:
                recovery_errors.append(str(recovery_error))
        if recovery_errors:
            retain_backups = True
            return False, t('value0_value1_recovery_incomplete_original_data_retained_at_value2_value', value0=f'{plan.name}', value1=f'{exc}', value2=f'{workspace}', value3=f"{'; '.join(recovery_errors)}")
        return False, f"{plan.name}: {exc}"
    finally:
        if not retain_backups:
            try:
                _remove_import_path(workspace)
            except OSError as exc:
                logger.warning(t('cannot_remove_import_staging_directory_s_s'), workspace, exc)
    return True, plan.name


def publish_plan(cfg: dict, plan: PlannedMod, cancelled: Event | None = None) -> tuple[bool, str]:
    if directory_mode(cfg) and not plan.is_directory and not plan.custom_mod_mode:
        return False, t("directory_mode_import_folders")
    ok, message = _publish_files(cfg, plan, cancelled)
    if not ok:
        return ok, message
    if plan.image:
        try:
            ok, message = import_mod_image(cfg, plan.name, plan.image)
            if not ok:
                return True, t('value0_preview_failed_value1', value0=f'{plan.name}', value1=f'{message}')
        except Exception as exc:
            return True, t('value0_preview_failed_value1', value0=f'{plan.name}', value1=f'{exc}')
    return True, plan.name


def execute_plans(cfg: dict, plans: list[PlannedMod], cancelled: Event | None = None) -> tuple[list[str], list[str]]:
    imported, failed = [], []
    for index, plan in enumerate(plans):
        report("progress_importing_archives", plan.name, index, len(plans))
        if cancelled is not None and cancelled.is_set():
            failed.append(t('import_cancelled'))
            break
        try:
            ok, message = publish_plan(cfg, plan, cancelled)
        except (OSError, ValueError) as exc:
            ok, message = False, f"{plan.name}: {exc}"
        (imported if ok else failed).append(message)
        report("progress_importing_archives", plan.name, index + 1, len(plans))
    return imported, failed
