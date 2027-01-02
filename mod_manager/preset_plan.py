from __future__ import annotations

from .i18n import t

from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from .install_conflicts import InstallDecisions

from .link_recovery import PROFILE_KEYS
from .models import ModItem, OperationItem, OperationResult
from .mods import change_mods, discover_mods
from .storage import load_presets, mark_preset_managed
from .storage_policy import profile_config
from .progress import preset_activity, report


@dataclass(frozen=True)
class PresetChange:
    preset: str
    name: str
    action: str
    mod: ModItem | None = None


@dataclass(frozen=True)
class PresetPlan:
    profile: tuple
    definitions: tuple
    changes: tuple[PresetChange, ...]
    config: dict = field(default_factory=dict, compare=False, repr=False)


def plan_presets(cfg: dict, names: list[str]) -> PresetPlan:
    definitions = load_presets()
    mods = {mod.name: mod for mod in discover_mods(cfg)}
    initial = {name for name, mod in mods.items() if mod.installed}
    simulated = set(initial)
    changes = []
    for preset in names:
        members = definitions.get(preset)
        if members is None:
            changes.append(PresetChange(preset, preset, "missing"))
            continue
        uninstall = bool(members) and all(name in initial for name in members)
        for name in dict.fromkeys(members):
            mod = mods.get(name)
            installed = name in simulated
            action = "unchanged"
            if mod is None:
                action = "missing"
            elif uninstall and name in simulated:
                action = "uninstall"
                simulated.remove(name)
            elif not uninstall and name not in simulated:
                action = "install"
                simulated.add(name)
            changes.append(PresetChange(preset, name, action, replace(mod, installed=installed) if mod else None))
    return PresetPlan(
        tuple(cfg.get(key) for key in PROFILE_KEYS),
        tuple((name, tuple(definitions[name]) if name in definitions else None) for name in names),
        tuple(changes),
        deepcopy(cfg),
    )


def validate_preset_plan(plan: PresetPlan, cfg: dict | None = None) -> None:
    config = cfg if cfg is not None else profile_config() or plan.config
    if plan.config and plan_presets(config, [name for name, _members in plan.definitions]) != plan:
        raise ValueError(t("preset_changed"))


def execute_preset_plan(
    plan: PresetPlan, overwrite: bool = False, *, decisions: InstallDecisions | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> OperationResult:
    validate_preset_plan(plan)
    report("preset_execution_validated")
    results = []
    installed = {}
    for change in plan.changes:
        if change.mod is not None:
            installed.setdefault(change.name, change.mod.installed)
    cancelled = False
    for preset, members in plan.definitions:
        if should_cancel is not None and should_cancel():
            cancelled = True
            break
        changes = [change for change in plan.changes if change.preset == preset]
        work = [change.mod for change in changes if change.mod is not None and change.action in ("install", "uninstall")]
        action = next((change.action for change in changes if change.action in ("install", "uninstall")), "install")
        with preset_activity(preset, lambda: cancelled) as items:
            for change in changes:
                if change.action == "missing":
                    items.append(OperationItem(change.name, "missing", False, t('not_in_source')))
            if work:
                options = {"decisions": decisions} if decisions is not None else {}
                operation = change_mods(
                    work, action=action, overwrite=overwrite, should_cancel=should_cancel, **options,
                )
                items.extend(operation.items)
                cancelled = operation.cancelled
            results.extend(items)
            for item in items:
                if item.success and item.action in ("installed", "uninstalled"):
                    installed[item.name] = item.action == "installed"
            if not cancelled and members is not None and all(
                item.success and item.action in ("installed", "uninstalled") for item in items
            ):
                state = "deactivated" if any(change.action == "uninstall" for change in changes) else "applied"
                if state == "deactivated" or all(installed.get(name, False) for name in members):
                    mark_preset_managed(preset, state)
        if cancelled:
            break
    return OperationResult(tuple(results), cancelled)
