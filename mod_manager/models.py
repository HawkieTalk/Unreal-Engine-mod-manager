from __future__ import annotations

from .custom_mod_settings import ModInstallSettings
from .i18n import t

from dataclasses import dataclass, field
from pathlib import Path

@dataclass(frozen=True)
class ModFile:
    src: Path
    dest: Path
    is_dir: bool

@dataclass
class ModItem:
    name: str
    src: Path
    dest: Path
    is_dir: bool
    installed: bool
    files: tuple[ModFile, ...] = ()
    copy_install: bool = False
    custom_settings: ModInstallSettings = ModInstallSettings()
    partially_installed: bool = False
    custom_install_key: str = ""
    custom_source_root: Path | None = None
    custom_copies: tuple[tuple[str, tuple[int, int]], ...] = ()
    broken_link: bool = False
    custom_mod_mode: str = ""
    deployment_config: dict | None = field(default=None, repr=False, compare=False)
    deployment_receipt: dict | None = field(default=None, repr=False, compare=False)
    legacy_install_marked: bool = field(default=False, repr=False, compare=False)

    @property
    def display_name(self) -> str:
        if self.custom_settings.mode == "custom" and self.custom_settings.display_name:
            return self.custom_settings.display_name
        return self.name

    @property
    def has_installation(self) -> bool:
        return self.installed or self.partially_installed

    @property
    def install_files(self) -> tuple[ModFile, ...]:
        """Every file the mod installs; a plain mod installs itself alone."""
        return self.files or (ModFile(self.src, self.dest, self.is_dir),)

    @property
    def deployment_files(self) -> tuple[ModFile, ...]:
        from .install_manifest import deployment_files

        return deployment_files(self)


@dataclass(frozen=True)
class OperationFailure:
    src: Path
    dest: Path
    message: str
    code: str = ""


@dataclass(frozen=True)
class OperationItem:
    name: str
    action: str
    success: bool
    message: str
    failures: tuple[OperationFailure, ...] = ()
    mod: ModItem | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class OperationResult:
    items: tuple[OperationItem, ...] = ()
    cancelled: bool = False

    @property
    def errors(self) -> int:
        return sum(not item.success for item in self.items)

    def summary(self) -> str:
        parts = []
        for action in ("installed", "partial", "skipped", "uninstalled", "trashed", "restored", "deleted"):
            selected = [item for item in self.items if item.action == action]
            if selected:
                success = sum(item.success for item in selected)
                label = t("mod_partially_installed") if action == "partial" else action.capitalize()
                parts.append(f"{label} {success}/{len(selected)}. Errors: {len(selected) - success}.")
        parts.extend(item.message for item in self.items if item.success and item.failures)
        return " ".join(parts) or t('nothing_to_change')
