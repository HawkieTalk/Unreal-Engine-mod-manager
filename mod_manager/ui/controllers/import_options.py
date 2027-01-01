from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ...i18n import t
from ...import_preview import destination_rows
from ...imports import resolve_plans
from ...mods import discover_mods
from ...versions import DEFAULT_VERSION
from ..dialogs import prompts
from ..widgets.import_version_options import IMPORT_ACTIONS


def import_target_items(window, cfg):
    snapshot = window.library.snapshot
    if snapshot is not None and snapshot.profile_id == str(cfg.get("active_game_profile_id") or ""):
        return snapshot.items
    return tuple(discover_mods(cfg))


def _source_key(plan):
    return plan.name, plan.files, plan.is_directory, plan.custom_mod_mode


def choose_import_plans(parent, cfg, plans, targets, *, drafts=None):
    if not plans:
        return []
    by_path = {mod.src: mod for mod in targets}
    initial = []
    for plan in plans:
        draft = drafts.get(_source_key(plan)) if drafts is not None else None
        target = by_path.get(draft.target.src) if draft and draft.target else None
        if draft and (draft.version_mode == "new" or target):
            plan = replace(plan, version=draft.version, version_mode=draft.version_mode, target=target)
        else:
            plan = replace(plan, version=plan.version or plan.suggested_version or DEFAULT_VERSION)
        initial.append(plan)
    chosen = prompts.choose_import_versions(parent, cfg, initial, targets)
    if chosen is None:
        return None
    if drafts is not None:
        drafts.update((_source_key(plan), plan) for plan in chosen)
    existing = {member.src.name for mod in targets for member in mod.install_files}
    fresh = iter(resolve_plans(cfg, [plan for plan in chosen if plan.target is None],
                               lambda _name: "keep_both", existing, independent_groups=True))
    return [plan if plan.target is not None else next(fresh) for plan in chosen]


def import_review_rows(cfg, plans):
    rows = []
    root = cfg.get("mods_source_dir", "")
    for plan in plans:
        name = plan.target.display_name if plan.target else plan.name
        heading = t("import_version_review_step", action=t(IMPORT_ACTIONS[plan.version_mode]),
                    version=plan.version, name=name)
        if plan.target:
            destinations = plan.reviewed_destinations or (plan.target.src,)
            if plan.is_directory and plan.folder_source is None:
                location = str(destinations[0])
                rows.extend((heading, location, *relative.parts) for _source, relative in plan.files)
                rows.extend((heading, location, *relative.parts) for relative in plan.directories)
                if not plan.files and not plan.directories:
                    rows.append((heading, location))
            else:
                rows.extend((heading, str(path)) for path in destinations)
        elif plan.folder_source is not None:
            rows.append((heading, str(Path(root) / plan.name)))
        else:
            rows.extend((heading, *parts) for parts in destination_rows(root, [plan]))
    return rows
