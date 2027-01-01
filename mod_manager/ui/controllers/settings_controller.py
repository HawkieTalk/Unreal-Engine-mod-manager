from __future__ import annotations

from copy import deepcopy

from PySide6 import QtCore, QtGui

from ... import settings_schema
from ...i18n import t
from ...workers import _run_save_settings
from ..dialogs import prompts
from ..pages.settings import SettingsPage
from ..widgets.settings_form import ACCENT_KEY, TEXT_KEY
from .widget_registry import ACTIONS

TITLE = t("settings")
THEME_KEYS = (
    "gui_theme",
    "gui_accent_color_mode",
    ACCENT_KEY,
    "gui_text_color_mode",
    TEXT_KEY,
    "gui_font_family",
    "gui_font_size",
)


class SettingsController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.page = SettingsPage(settings_schema.read_settings(self.cfg))
        self.settings_form = self.page.settings_form
        self.form = self.settings_form.form
        self.toolbar = self.page.toolbar
        self.trash_toolbar = self.page.trash_toolbar
        self.draft_status = self.page.draft_status
        self.transparency_notice = self.page.transparency_notice
        self.font_preview = self.settings_form.font_preview
        preview = self.settings_form.theme_preview
        self.accent_badge = preview.accent_badge
        self.accent_button = preview.accent_button
        self.text_badge = preview.text_badge

        self.page.saveRequested.connect(self.save)
        self.page.resetRequested.connect(self.reset)
        self.page.emptyTrashRequested.connect(lambda: self.window.trash.empty())
        self.settings_form.edited.connect(self.update_dirty)
        self.settings_form.colorRequested.connect(self.choose_color)
        self.settings_form.colorModeChanged.connect(self.update_preview)
        self.settings_form.fontChanged.connect(self.update_font_preview)
        self.window.registry.extend(ACTIONS, self.toolbar.buttons.values())
        self.update_preview()
        self.update_font_preview()

    @property
    def cfg(self) -> dict:
        return self.window.cfg

    @property
    def fields(self) -> dict:
        return self.settings_form.fields

    def update_dirty(self) -> None:
        saved = settings_schema.read_settings(self.cfg)
        values = self.settings_form.values()
        dirty = any(str(values[key]) != str(saved[key]) for key in values)
        self.page.set_dirty(dirty)
        if hasattr(self.window, "workspace"):
            self.window.workspace.set_dirty("settings", dirty)

    def set_transparency_available(self, available: bool) -> None:
        self.page.set_transparency_available(available)

    def update_font_preview(self) -> None:
        self.settings_form.set_font_preview(self.window.theme.base_font)

    def color(self, key: str) -> QtGui.QColor:
        return self.settings_form.color(key, self.window.theme.palette)

    def choose_color(self, key: str) -> None:
        current = self.settings_form.color_for_picker(key, self.window.theme.palette)
        title = t("choose_value0", value0=settings_schema.label_for(key).lower())
        chosen = prompts.choose_color(self.window, current, title)
        if chosen.isValid():
            self.settings_form.set_color(key, chosen)
            self.update_preview()

    def update_preview(self) -> None:
        self.settings_form.set_theme_preview(self.window.theme.palette)

    def theme_settings(self, cfg: dict | None = None) -> tuple:
        source = self.cfg if cfg is None else cfg
        return tuple(str(source.get(key, "") or "") for key in THEME_KEYS)

    def save(self) -> None:
        old_theme = self.theme_settings()
        values = self.settings_form.values()
        try:
            settings_schema.coerce_settings(values)
        except ValueError as error:
            prompts.show_error(self.window, TITLE, str(error))
            return

        def done(new_cfg):
            self.window.apply_saved_settings(new_cfg, old_theme != self.theme_settings(new_cfg))

        base = {}

        def prepare():
            base.update(deepcopy(self.cfg))
            return True

        self.window._run_action(t("saving_settings"), lambda: _run_save_settings(base, values), done, prepare=prepare)

    def reset(self) -> None:
        self.settings_form.set_values(settings_schema.read_settings(self.cfg))
        self.update_preview()
        self.update_font_preview()
        self.update_dirty()
