from __future__ import annotations

from ...i18n import t

from PySide6 import QtCore

from ...storage import (
    active_game_profile,
    create_game_profile,
    delete_game_profile,
    game_abbreviation,
    load_config,
    save_config,
    set_active_game_profile,
    update_game_profile,
)
from ..dialogs import prompts
from ..dialogs.game_profile import GameProfileDialog
from ..pages.games import GameProfilesPage
from .widget_registry import ACTIONS

NO_GAME_TOOLTIP = t('choose_game')
DELETE_TITLE = t('delete_game')
DELETE_QUESTION = t('delete_selected_game_profile')
ACTIVE_MARK = " *"


class GamesController(QtCore.QObject):
    def __init__(self, window, page: GameProfilesPage):
        super().__init__(window)
        self.window = window
        self.page = page
        self.page_list = page.profiles.list_widget
        self.page_toolbar = page.toolbar
        page.selectRequested.connect(self.select)
        page.addRequested.connect(self.add)
        page.editRequested.connect(self.edit)
        page.deleteRequested.connect(self.delete)
        self.window.registry.extend(ACTIONS, self.page_toolbar.buttons.values())

    @property
    def cfg(self) -> dict:
        return self.window.cfg

    def update_game_button(self) -> None:
        button = self.window.game_button
        profile = active_game_profile(self.cfg)
        if not profile:
            button.setText("")
            button.setToolTip(NO_GAME_TOOLTIP)
            return
        button.setText("")
        button.setToolTip(t('value0_manage_game_profiles', value0=f"{profile.get('name', 'Game')}"))

    def refresh_lists(self) -> None:
        profiles = self.cfg.get("game_profiles", []) or []
        active_id = self.cfg.get("active_game_profile_id", "")
        rows = []
        for profile in profiles:
            profile_id = profile.get("id", "")
            name = profile.get("name", t('game'))
            mark = ACTIVE_MARK if profile_id == active_id else ""
            rows.append((profile_id, f"{game_abbreviation(name)}  {name}{mark}"))
        self.page.profiles.set_rows(rows)
        self.update_game_button()
        self.window._sync_workspace()

    def _enqueue(self, label: str, mutation) -> None:
        if self.window.runner.barrier_pending or self.window._closing_after_queue:
            return
        cfg = {}

        def prepare():
            from copy import deepcopy

            if self.window.labels_controller._save_failed:
                return False
            cfg.update(deepcopy(self.cfg))
            return True

        def worker():
            mutation(cfg)
            save_config(cfg)
            return cfg

        def done(result):
            self.window._replace_config(result)
            self.refresh_lists()
            self.window._show_start_page()
            self.window.refresh_all()

        self.window._run_action(label, worker, done, barrier=True, prepare=prepare)

    def select(self, profile_id: str) -> None:
        if not profile_id:
            return
        if profile_id == self.cfg.get("active_game_profile_id"):
            if self.window.workspace.current_page == "labels" and not self.window.labels_controller.flush():
                return
            self.window._set_main_page(self.window.mods_tab)
            return
        if not self.window.labels_controller.flush():
            return

        def change(cfg):
            if not set_active_game_profile(cfg, profile_id):
                raise ValueError(t("trash_profile_unavailable"))

        self._enqueue(t("choose_game"), change)

    def delete(self, profile_id: str) -> None:
        if not profile_id or not prompts.ask_yes_no(self.window, DELETE_TITLE, DELETE_QUESTION):
            return
        if not self.window.labels_controller.flush():
            return

        def change(cfg):
            if not delete_game_profile(cfg, profile_id):
                raise ValueError(t("trash_profile_unavailable"))

        self._enqueue(DELETE_TITLE, change)

    def add(self) -> None:
        values = GameProfileDialog(self.window).values()
        if not values or not self.window.labels_controller.flush():
            return
        name = values.pop("name")
        self._enqueue(t("add_profile"), lambda cfg: create_game_profile(name, values, cfg))

    def edit(self, profile_id: str) -> None:
        profile = next((p for p in self.cfg.get("game_profiles", []) if p.get("id") == profile_id), None)
        if not profile:
            return
        values = GameProfileDialog(self.window, profile).values()
        if not values or not self.window.labels_controller.flush():
            return

        def change(cfg):
            if not update_game_profile(cfg, profile_id, values):
                raise ValueError(t("trash_profile_unavailable"))

        self._enqueue(t("edit_the_highlighted_game_profile"), change)
