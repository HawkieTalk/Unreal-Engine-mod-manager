from __future__ import annotations

from copy import deepcopy

from PySide6 import QtCore

from ...i18n import t
from ...trash import trash_version
from ...versions import activate_version, list_versions, normalize_version, set_mod_version, set_version_status
from ..dialogs import prompts
from ..widgets.detail_versions import DetailVersionsWidget


class DetailVersionsController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def refresh(self, mod) -> None:
        records = list_versions(self.window.cfg, mod)
        if not records:
            return
        versions = tuple({"id": version.id, "number": version.number, "status": version.status,
                          "active": version.active} for version in records)
        selected_id = next((str(version["id"]) for version in versions if version["active"]),
                           str(versions[0]["id"]))
        widget = DetailVersionsWidget(
            versions,
            selected_id,
            lambda version_id: self._activate(mod, version_id),
            lambda version_id: self._edit(mod, version_id),
            lambda version_id: self._trash(mod, version_id),
            lambda status: self._set_status(mod, selected_id, status),
        )
        self.window.detail_scroll.add_widget(widget)

    def _run(self, label: str, mod, operation, completed=None) -> None:
        window = self.window
        config = deepcopy(window.cfg)
        window._run_action(label, lambda: operation(config), completed, mod_names=(mod.name,), config=config)

    def _activate(self, mod, version_id: str) -> None:
        if any(str(version.id) == version_id and version.active for version in list_versions(self.window.cfg, mod)):
            return
        self._run(t("version_activate"), mod, lambda config: activate_version(config, mod, version_id),
                  lambda _result: self.window._invalidate_mod_image(mod.name))

    def _edit(self, mod, version_id: str) -> None:
        version = next((entry for entry in list_versions(self.window.cfg, mod)
                        if str(entry.id) == version_id), None)
        if version is None:
            return
        number, accepted = prompts.choose_text(
            self.window, t("version_number"), t("version_number"), str(version.number),
        )
        if not accepted or number == str(version.number):
            return
        try:
            number = normalize_version(number)
        except ValueError as error:
            prompts.show_error(self.window, t("version_number"), str(error))
            return
        self._run(t("version_number"), mod, lambda config: set_mod_version(config, mod, version_id, number))

    def _set_status(self, mod, version_id: str, status: str | None) -> None:
        current = next((entry for entry in list_versions(self.window.cfg, mod)
                        if str(entry.id) == version_id), None)
        status = status or ""
        if current is None or current.status == status:
            return
        self._run(t("version_status"), mod,
                  lambda config: set_version_status(config, mod, version_id, status))

    def _trash(self, mod, version_id: str) -> None:
        version = next((entry for entry in list_versions(self.window.cfg, mod)
                        if str(entry.id) == version_id), None)
        if version is None or version.active:
            return
        if not prompts.ask_yes_no(
            self.window, t("trash"),
            t("version_trash_confirm", number=str(version.number), name=mod.display_name),
            default_no=True,
        ):
            return
        self._run(
            t("version_trash"), mod, lambda config: trash_version(config, mod, version_id),
            lambda _result: self.window.trash.refresh(),
        )
