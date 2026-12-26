from __future__ import annotations

from copy import deepcopy

from PySide6 import QtCore

from ...custom_mod_settings import save_mod_settings
from ...i18n import t
from ..dialogs import prompts


class ModSettingsController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def open(self) -> None:
        window = self.window
        indexes = window._selected_indexes()
        if len(indexes) != 1 or not 1 <= indexes[0] <= len(window.current_mods_shown):
            return
        mod = window.current_mods_shown[indexes[0] - 1]
        if not window._mods_available((mod.name,)):
            return
        cfg = deepcopy(window.cfg)
        settings = prompts.choose_mod_settings(window, cfg, mod)
        if settings is None or settings == mod.custom_settings:
            return

        def completed(_result):
            window._set_status(t("mod_settings_saved", name=mod.name))
            window.refresh_mods([mod.name])

        window._run_action(
            t("save_settings"), lambda: save_mod_settings(cfg, mod, settings), completed,
            mod_names=(mod.name,), barrier=True, config=cfg,
        )
