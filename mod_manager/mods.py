from __future__ import annotations

from typing import Sequence
from .library_filters import filter_values

from .i18n import t

import os
from dataclasses import replace
from pathlib import Path
from typing import Callable, Dict, List, Tuple

from .custom_mod_settings import (
    CUSTOM_INSTALL_KEY, CustomImport, copy_receipts, custom_imports, custom_record, is_link_to, load_install_records,
    mod_settings_identity, record_settings, validate_mod_settings,
)
from .install_conflicts import InstallDecisions, plan_install_conflicts
from .install_manifest import DEPLOYMENT_KEY, installation_state, receipt_snapshots
from .install_transaction import install_mods, uninstall_mod
from .models import ModFile, ModItem, OperationFailure, OperationItem, OperationResult
from .mod_artwork import (
    IMAGE_EXTENSIONS, MOD_PREVIEW_EXTENSIONS, append_mod_image, import_mod_image, mod_image_path, mod_image_paths,
    replace_mod_cover,
)
from .mod_modes import RESERVED_MOD_DIRECTORIES, directory_mode
from .labels import ResolvedLabels, label_names, state_from_records
from .links import unlink_broken_link
from .platform_utils import is_junction
from .storage import (
    ensure_mod_records,
    load_favorites,
    load_labels,
    load_label_definitions,
    load_label_state,
    load_mod_records,
    mark_mods_managed,
    save_label_state,
    update_favorites,
)
from .collection_utils import filter_items_by_query, page_slice, paginate, sort_items
from .progress import mod_activity, report, report_preset_progress
from .storage_policy import profile_config

def _name_without_prefix(name: str, link_prefix: str) -> str:
    if not link_prefix:
        return name.lower()
    path = Path(name)
    if path.stem.endswith(link_prefix):
        return (path.stem[: -len(link_prefix)] + path.suffix).lower()
    if name.startswith(link_prefix):
        return name[len(link_prefix):].lower()
    return name.lower()

FOLDER_TOKENS = {"folder", "folders"}

def _split_tokens(raw: str) -> List[str]:
    return [token.strip() for token in (raw or "").split(",") if token.strip()]

def _normalize_extensions(tokens: List[str]) -> List[str]:
    """Lowercase, dot-prefix and de-duplicate extension tokens, keeping their order."""
    exts: List[str] = []
    for token in tokens:
        if token.lower() in FOLDER_TOKENS:
            continue
        ext = token.lower() if token.startswith(".") else "." + token.lower()
        if ext not in exts:
            exts.append(ext)
    return exts

def parse_group_extensions(cfg: Dict) -> List[str]:
    """Extensions joined into one mod by shared file name, in the configured order."""
    return _normalize_extensions(_split_tokens(cfg.get("mod_group_extensions") or ""))

def parse_extensions(cfg: Dict) -> Tuple[bool, List[str], bool]:
    """Return (show_all, extensions, include_folders) parsed from mod_extensions.

    mod_extensions is a comma-separated list, e.g. ".pak,.utoc,folders".
    The "folder"/"folders" token (case-insensitive) controls whether
    directories under the source folder are treated as mod units. When
    mod_extensions is empty, every file/extension and folders are allowed
    (preserves the historical default behavior). Grouped extensions always
    count as mod files so a group never loses a member to the filter.
    """
    tokens = _split_tokens(cfg.get("mod_extensions") or "")
    if not tokens:
        return True, [], True
    include_folders = any(token.lower() in FOLDER_TOKENS for token in tokens)
    exts = _normalize_extensions(tokens)
    for ext in parse_group_extensions(cfg):
        if ext not in exts:
            exts.append(ext)
    return False, exts, include_folders

def is_mod_file(path: Path, cfg: Dict) -> bool:
    if path.name.startswith(".mod-rename-"):
        return False
    if path.name.casefold() in RESERVED_MOD_DIRECTORIES:
        return False
    if directory_mode(cfg):
        return path.is_dir() and path.name.casefold() != "images" and not path.name.startswith(".mod-import-")
    show_all, exts, include_folders = parse_extensions(cfg)
    if path.is_dir():
        return include_folders and path.name != "images"
    if not path.is_file() or is_image_file(path):
        return False
    return show_all or path.suffix.lower() in exts

def is_image_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS

def _link_dest_name(p: Path, link_prefix: str) -> str:
    if not link_prefix or p.is_dir():
        return p.name
    if p.stem.endswith(link_prefix):
        return p.name
    return p.stem + link_prefix + p.suffix

def _iter_mod_sources(src_dir: Path, recursive: bool, include_folders: bool, imported_folders: set[str] | None = None):
    """Yield (path, is_dir) candidates from src_dir, honoring folder/recursive options."""
    for p in sorted(src_dir.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        if p.name.startswith(".mod-rename-"):
            continue
        if p.name.casefold() in RESERVED_MOD_DIRECTORIES:
            continue
        if p.is_dir():
            if p.name.casefold() == "images" or (p.name.startswith(".mod-import-") and p.name.casefold() not in (imported_folders or set())):
                continue
            if include_folders or p.name.casefold() in (imported_folders or set()):
                yield p, True
            elif recursive:
                yield from _iter_mod_sources(p, recursive, include_folders)
        elif p.is_file():
            yield p, False

def _is_installed(dest: Path) -> bool:
    return dest.exists() or dest.is_symlink()

def _mod_file(p: Path, is_dir: bool, dst_dir: Path, link_prefix: str) -> ModFile:
    dest = dst_dir / (p.name if is_dir else _link_dest_name(p, link_prefix))
    return ModFile(src=p, dest=dest, is_dir=is_dir)

def _build_mod(members: List[ModFile], group_exts: List[str], copy_install: bool,
               cfg: dict, records: dict, imported: CustomImport | None = None) -> ModItem:
    if len(members) > 1 and imported is None:
        members = sorted(members, key=lambda f: (group_exts.index(f.src.suffix.lower()), f.src.name.lower()))
    identity = imported.record_key if imported else mod_settings_identity(cfg, members[0].src)
    settings_entry = custom_record(records, members[0].src.name, identity)
    settings = record_settings(settings_entry)
    custom = settings.mode == "custom"
    if custom:
        members = [replace(member, dest=Path(settings.folder) / member.dest.name) for member in members]
        copy_install = settings.install_mode == "copy"
    primary = members[0]
    mod = ModItem(
        name=primary.src.name, src=primary.src, dest=primary.dest, is_dir=primary.is_dir,
        installed=False,
        files=tuple(members) if len(members) > 1 else (), copy_install=copy_install,
        custom_settings=settings, custom_install_key=identity if custom or imported else "",
        custom_source_root=Path(cfg.get("mods_source_dir") or "").expanduser().absolute() if custom else None,
        custom_copies=copy_receipts(settings_entry) if custom else (),
        custom_mod_mode=imported.mode if imported else "",
        deployment_config=cfg,
        deployment_receipt=settings_entry.get(DEPLOYMENT_KEY),
        legacy_install_marked=records.get(primary.src.name, {}).get("state") == "installed",
    )
    mod.installed, mod.partially_installed = installation_state(mod)
    return mod

def discover_mods(cfg: Dict) -> List[ModItem]:
    src_dir = Path(cfg.get("mods_source_dir") or "").expanduser()
    dst_dir = Path(cfg.get("game_mods_dir") or "").expanduser()
    show_all, exts, include_folders = parse_extensions(cfg)
    group_exts = parse_group_extensions(cfg)
    recursive = bool(cfg.get("mod_recursive_scan"))
    if directory_mode(cfg):
        include_folders = True
        recursive = False
    link_prefix = (cfg.get("link_prefix") or "").strip()
    copy_install = is_copy_install(cfg)

    if not src_dir.exists():
        return []

    records = load_install_records(cfg)
    imported_mods = custom_imports(cfg, records)
    imported_names = {target.casefold() for imported in imported_mods for target in imported.targets}
    order: List = []
    groups: Dict = {}
    from .import_registry import directory_mods

    for p, is_dir in _iter_mod_sources(src_dir, recursive, include_folders, directory_mods(cfg)):
        if p.parent == src_dir and p.name.casefold() in imported_names:
            continue
        if directory_mode(cfg) and not is_dir:
            continue
        if not is_dir and not (show_all or p.suffix.lower() in exts):
            continue
        key = p
        if not is_dir and p.suffix.lower() in group_exts:
            key = (p.parent, p.stem.lower())
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(_mod_file(p, is_dir, dst_dir, link_prefix))
    items = [_build_mod(groups[key], group_exts, copy_install, cfg, records) for key in order]
    for imported in imported_mods:
        primary = src_dir / imported.targets[0]
        if not (primary.is_dir() if imported.is_directory else primary.is_file()):
            continue
        members = [_mod_file(src_dir / name, imported.is_directory, dst_dir, link_prefix)
                   for name in imported.targets]
        items.append(_build_mod(members, group_exts, copy_install, cfg, records, imported))
    return items

def list_installed_mods(cfg: Dict) -> List[ModItem]:
    items = discover_mods(cfg)
    return [m for m in items if m.installed]

def _managed_link_candidates(cfg: dict):
    root = Path(cfg.get("mods_source_dir") or "").expanduser().absolute()
    link_prefix = (cfg.get("link_prefix") or "").strip()
    group_extensions = parse_group_extensions(cfg)
    records = load_install_records(cfg)
    imported_groups = {item.record_key: item for item in custom_imports(cfg, records)}
    for name, record in records.items():
        entries = record.get(CUSTOM_INSTALL_KEY)
        if not isinstance(entries, dict):
            continue
        for identity in entries:
            imported = imported_groups.get(identity)
            relative = Path(imported.targets[0] if imported else identity)
            if relative.drive or relative.root or ".." in relative.parts or relative.name != name:
                continue
            entry = custom_record({name: record}, name, identity)
            settings = record_settings(entry)
            if settings.mode == "automatic":
                if settings.selected_files is None or not cfg.get("game_mods_dir"):
                    continue
                folder = Path(cfg["game_mods_dir"]).expanduser()
            else:
                try:
                    if validate_mod_settings(cfg, settings) != settings:
                        continue
                except (OSError, ValueError):
                    continue
                folder = Path(settings.folder)
            primary = root / relative
            if settings.selected_files is not None or settings.layout == "contents":
                recorded = ModItem(
                    name, primary, folder / primary.name, True, False, custom_settings=settings,
                    deployment_config=cfg, deployment_receipt=entry.get(DEPLOYMENT_KEY),
                )
                for member, _created, token, _tree in receipt_snapshots(recorded):
                    if token[2] == "link":
                        yield member.dest, member.src
                continue
            if settings.install_mode != "link":
                continue
            sources = [primary]
            if imported:
                sources = [root / leaf for leaf in imported.targets]
            elif primary.suffix.lower() in group_extensions:
                sources.extend(primary.parent / (primary.stem + extension) for extension in group_extensions)
            for source in dict.fromkeys(sources):
                destination = folder / (
                    source.name if imported and imported.is_directory else _link_dest_name(source, link_prefix)
                )
                yield destination, source
                junction = folder / source.name
                if junction != destination and (junction.is_symlink() or is_junction(junction)):
                    yield junction, source


def list_broken_links(cfg: Dict) -> List[ModItem]:
    directory = Path(cfg.get("game_mods_dir") or "").expanduser()
    candidates = {}
    if cfg.get("game_mods_dir") and directory.is_dir():
        candidates.update((path.absolute(), None) for path in directory.iterdir())
    for destination, target in _managed_link_candidates(cfg):
        candidates.setdefault(destination, target)
    broken = []
    for destination in sorted(candidates, key=lambda path: (str(path.parent).lower(), path.name.lower())):
        target = candidates[destination]
        junction = is_junction(destination)
        if not (destination.is_symlink() or junction) or destination.exists():
            continue
        if target is not None and not is_link_to(destination, target):
            continue
        if target is None:
            target = destination.parent / os.readlink(destination)
        broken.append(ModItem(destination.name, target, destination, junction, True, broken_link=True))
    return broken

def is_copy_install(cfg: Dict) -> bool:
    return str(cfg.get("install_mode") or "").strip().lower() == "copy"

def apply_mod(mod: ModItem, overwrite: bool = False) -> Tuple[bool, str]:
    return apply_mods_batch([mod], overwrite)[0]

def import_mod_file(cfg: Dict, src: Path, replace: bool = False, target_name: str = "") -> Tuple[bool, str]:
    from .imports import PlannedMod, ignored_file, publish_plan

    if directory_mode(cfg) and not src.is_dir():
        return False, t("directory_mode_import_folders")

    dst_dir = Path(cfg.get("mods_source_dir") or "").expanduser()
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / (target_name or src.name)
    if dst.exists() and not replace:
        return False, "exists"
    if src.resolve() == dst.resolve():
        ensure_mod_records([dst.name])
        return True, dst.name
    if src.is_symlink() or (hasattr(src, "is_junction") and src.is_junction()):
        return False, t('linked_import_paths_are_unsupported')
    directories = []
    if src.is_dir():
        members = []
        for path in src.rglob("*"):
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                return False, t('linked_import_paths_are_unsupported_value0', value0=f'{path.name}')
            if path.is_file() and not ignored_file(path, cfg):
                members.append((path, path.relative_to(src)))
            elif path.is_dir():
                directories.append(path.relative_to(src))
        files = tuple(members)
    elif ignored_file(src, cfg):
        return False, t('ignored_extension_value0', value0=f'{src.name}')
    else:
        files = ((src, Path(dst.name)),)
    return publish_plan(cfg, PlannedMod(dst.name, files, src.is_dir(), replace_existing=replace, directories=tuple(directories)))

def import_mod_images(cfg: Dict, names: list[str], src: Path | bytes) -> tuple[list[str], list[str]]:
    applied, errors = [], []
    for name in names:
        ok, message = import_mod_image(cfg, name, src)
        if ok:
            applied.append(name)
        else:
            errors.append(f"{name}: {message}")
    return applied, errors


def apply_mods_batch(mods: List[ModItem], overwrite: bool = False) -> List[Tuple[bool, str]]:
    return [(item.success, item.message) for item in apply_mods_batch_result(mods, overwrite).items]


def apply_mods_batch_result(
    mods: List[ModItem], overwrite: bool = False, *, pending_only: bool = True,
    installation_records: dict | None = None, decisions: InstallDecisions | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> OperationResult:
    with mod_activity("progress_installing", tuple(mod.name for mod in mods)) as results:
        installed = install_mods(mods, overwrite, decisions, should_cancel=should_cancel)
        results.extend(installed.items)
        return OperationResult(tuple(results), installed.cancelled)

OVERWRITE_PREVIEW_COUNT = 10
OVERWRITE_MESSAGE = t('count_file_s_already_exist_in_the_game_mods_folder_names')

def existing_targets(mods: List[ModItem]) -> List[str]:
    """Names in the game mods folder that a copy install would overwrite."""
    return [
        str(f.dest) if m.custom_settings.mode == "custom" else f.dest.name
        for m in mods
        if m.copy_install
        for f in m.install_files
        if _is_installed(f.dest) or m.custom_settings.mode == "custom" and is_junction(f.dest)
    ]

def overwrite_message(names: List[str]) -> str:
    """Shared wording for the overwrite warning in every interface."""
    listed = "\n".join(names[:OVERWRITE_PREVIEW_COUNT])
    if len(names) > OVERWRITE_PREVIEW_COUNT:
        listed += f"\n... and {len(names) - OVERWRITE_PREVIEW_COUNT} more"
    return OVERWRITE_MESSAGE.format(count=len(names), names=listed)

def deactivate_mod(mod: ModItem) -> Tuple[bool, str]:
    result = deactivate_mod_result(mod)
    return result.success, result.message


def deactivate_mod_result(mod: ModItem, *, installation_records: dict | None = None) -> OperationItem:
    with mod_activity("progress_uninstalling", (mod.name,)) as results:
        result = _deactivate_mod_result(mod, installation_records)
        results.append(result)
        return result


def _deactivate_mod_result(mod: ModItem, installation_records: dict | None = None) -> OperationItem:
    if mod.broken_link:
        if not is_link_to(mod.dest, mod.src):
            success, message = False, t("not_a_broken_link_left_unchanged")
        else:
            success, message = unlink_broken_link(mod.dest)
        failures = () if success else (OperationFailure(mod.src, mod.dest, message),)
        return OperationItem(mod.name, "uninstalled", success, message, failures)
    return uninstall_mod(mod)

def mods_view(
    cfg: Dict,
    page: int,
    label_filter: str | Sequence[str],
    search_query: str | Sequence[str],
    order_mode: str,
    favorite_only: bool = False,
    *, state_filter: str = "all", snapshot=None,
) -> Tuple[List[ModItem], List[ModItem], int, int, Dict]:
    if snapshot is None:
        items_all = discover_mods(cfg)
        ensure_mod_records([m.name for m in items_all])
        manual_labels = load_labels()
        records = load_mod_records()
        state = state_from_records(records, load_label_definitions(), manual_labels)
        labels = ResolvedLabels(state, [item.name for item in items_all])
        labels.catalog_count = len(items_all)
    else:
        items_all, records, labels = list(snapshot.items), snapshot.records, snapshot.labels
    items = filter_items_by_query(items_all, search_query)
    if state_filter not in ("all", "installed", "not_installed"):
        raise ValueError(state_filter)
    if state_filter != "all":
        items = [mod for mod in items if mod.installed == (state_filter == "installed")]
    if label_filter:
        selected_labels = {name.casefold() for name in filter_values(label_filter)}
        items = [m for m in items if any(name.casefold() in selected_labels for name in label_names(labels, m.name))]
    if favorite_only:
        favorites = load_favorites(cfg) if snapshot is None else snapshot.favorites
        items = [m for m in items if m.name in favorites]
    reverse = order_mode.startswith("-")
    mode = order_mode[1:] if reverse else order_mode
    if mode in {"d", "default"}:
        link_prefix = (cfg.get("link_prefix") or "").strip()
        items = sorted(items, key=lambda m: ((not m.is_dir), _name_without_prefix(m.name, link_prefix)), reverse=reverse)
    elif mode == "name":
        items = sorted(items, key=lambda m: m.name.lower(), reverse=reverse)
    elif mode == "installed":
        items = sorted(items, key=lambda m: (m.installed, m.name.lower()), reverse=reverse)
    elif mode == "label":
        items = sorted(items, key=lambda m: ((labels.get(m.name) or "").lower(), m.name.lower()), reverse=reverse)
    elif mode == "last_managed":
        items = sorted(items, key=lambda m: (records.get(m.name, {}).get("last_managed") or "", m.name.lower()), reverse=reverse)
    elif mode in {"cd", "created_date", t('text_79158168a621')}:
        ctimes = ({m.name: (m.src.stat().st_ctime if m.src.exists() else 0) for m in items}
                  if snapshot is None else snapshot.created)
        items = sorted(items, key=lambda m: (ctimes[m.name], m.name.lower()), reverse=reverse)
    else:
        items = sort_items(items, order_mode)
    page, pages = paginate(len(items) if items else 1, page, cfg)
    shown = page_slice(items, page, cfg) if items else []
    return items, shown, page, pages, labels

def add_label_to_mods(label_name: str, targets: List[str]) -> str:
    state = load_label_state()
    label_name = state.canonical_name(label_name)
    state.assign(label_name, targets)
    save_label_state(state)
    mark_mods_managed(targets, "label")
    return t('label_added_value0_value1', value0=f'{label_name}', value1=f"{', '.join(targets)}")

def remove_label_from_mods(label_name: str, targets: List[str]) -> str:
    state = load_label_state()
    label_name = state.canonical_name(label_name)
    removed = state.assign(label_name, targets, assigned=False)
    if removed:
        save_label_state(state)
        mark_mods_managed(removed, "label")
        return t('label_removed_value0_value1', value0=f'{label_name}', value1=f"{', '.join(removed)}")
    return t('label_not_found')

def add_favorites_to_mods(cfg: Dict, targets: List[str]) -> str:
    update_favorites(cfg, targets, True)
    return t('favorites_added_value0', value0=f"{', '.join(targets)}")

def remove_favorites_from_mods(cfg: Dict, targets: List[str]) -> str:
    update_favorites(cfg, targets, False)
    return t('favorites_removed_value0', value0=f"{', '.join(targets)}")

def change_mods(
    mods: List[ModItem], action: str = "toggle", overwrite: bool = False, *, pending_only: bool = True,
    decisions: InstallDecisions | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> OperationResult:
    cfg = profile_config()
    records = load_install_records(cfg or {})
    if cfg is not None:
        mods = [replace(mod, copy_install=is_copy_install(cfg))
                if mod.custom_settings.mode == "automatic" else mod for mod in mods]
    pending = []
    uninstalling = []
    results = []
    cancelled = False
    report("progress_updating", total=len(mods))
    for mod in mods:
        uninstall = action != "install" and (mod.installed or action == "uninstall" and mod.partially_installed)
        if uninstall:
            uninstalling.append(mod)
        elif not mod.installed and action != "uninstall":
            pending.append(mod)
    for mod in uninstalling:
        if should_cancel is not None and should_cancel():
            cancelled = True
            break
        report("progress_uninstalling", mod.name, len(results), len(mods))
        report_preset_progress("progress_uninstalling", mod.name, item_action="uninstall", item_state="started")
        result = deactivate_mod_result(mod, installation_records=records)
        results.append(result)
        report_preset_progress("progress_uninstalling", mod.name, item_action="uninstall", item_state="finished",
                               item_result=result)
    if pending and not cancelled:
        report("progress_installing")
        installed = apply_mods_batch_result(
            pending, overwrite, pending_only=pending_only, installation_records=records,
            decisions=decisions, should_cancel=should_cancel,
        )
        results.extend(installed.items)
        cancelled = installed.cancelled
    for state in ("installed", "uninstalled"):
        names = [item.name for item in results if item.action == state and item.success]
        if names:
            mark_mods_managed(names, state)
    if not cancelled:
        report("progress_updating", completed=len(mods), total=len(mods))
    return OperationResult(tuple(results), cancelled)


def change_mods_page(
    cfg: Dict, page: int, label_filter: str | Sequence[str], search_query: str | Sequence[str], order_mode: str,
    favorite_only: bool = False, overwrite: bool = False, *, action: str = "install", state_filter: str = "all",
    targets: Sequence[ModItem] | None = None,
    decisions: InstallDecisions | None = None,
) -> Tuple[int, OperationResult]:
    if targets is not None:
        return page, change_mods(list(targets), action, overwrite, decisions=decisions)
    _items, shown, target_page, _pages, _labels = mods_view(
        cfg, page, label_filter, search_query, order_mode, favorite_only, state_filter=state_filter
    )
    return target_page, change_mods(shown, action, overwrite, decisions=decisions)


def deactivate_mods_page(
    cfg: Dict, page: int, label_filter: str, search_query: str, order_mode: str,
    favorite_only: bool = False,
) -> Tuple[int, int]:
    page, result = change_mods_page(cfg, page, label_filter, search_query, order_mode, favorite_only, action="uninstall")
    return page, sum(item.success for item in result.items)


def apply_mods_page(
    cfg: Dict, page: int, label_filter: str, search_query: str, order_mode: str,
    favorite_only: bool = False, overwrite: bool = False,
) -> Tuple[int, int, int]:
    page, result = change_mods_page(cfg, page, label_filter, search_query, order_mode, favorite_only, overwrite)
    return page, len(result.items), result.errors


def mods_by_indexes(shown: List[ModItem], indexes: List[int]) -> List[ModItem]:
    return [shown[num - 1] for num in indexes if 1 <= num <= len(shown)]


def toggle_mods_by_indexes(shown: List[ModItem], indexes: List[int], overwrite: bool = False) -> str:
    result = change_mods(mods_by_indexes(shown, indexes), overwrite=overwrite)
    return result.summary() if result.items else ""

def mods_records() -> Dict[str, Dict]:
    return load_mod_records()

def get_mod_file_name(items: List[ModItem], page: int, file_name: str, cfg: Dict) -> str:
    if file_name.isdigit() and int(file_name) > 0 and int(file_name) < int(cfg.get("page_size", 10)) + 1:
        return items[int(file_name) - 1 + (int(cfg.get("page_size", 10)) * (page - 1))].name
    else:
        return file_name
