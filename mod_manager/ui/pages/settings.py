from __future__ import annotations

from collections.abc import Mapping

from PySide6 import QtCore, QtWidgets

from ...i18n import t
from ..widgets.settings_form import SettingsForm
from ..widgets.style_utils import set_variant
from ..widgets.toolbar import IconToolbar
from ..widgets.workspace import WorkspacePage


class SettingsPage(WorkspacePage):
    saveRequested = QtCore.Signal()
    resetRequested = QtCore.Signal()
    emptyTrashRequested = QtCore.Signal()

    def __init__(self, values: Mapping[str, object], parent=None):
        super().__init__(t("settings"), t("changes_apply_only_when_you_save_drafts_remain_here_while_you_navigate"), parent)
        self.settings_form = SettingsForm(values, self)
        self.toolbar = self._settings_toolbar()
        self.draft_status = QtWidgets.QLabel(t("all_saved"), self)
        self.transparency_notice = QtWidgets.QLabel(t("background_transparency_unavailable"), self)
        self.transparency_notice.setWordWrap(True)
        self.transparency_notice.hide()
        self.trash_toolbar = self._trash_toolbar()
        for widget in (self.settings_form, self.toolbar, self.draft_status, self.transparency_notice, self.trash_toolbar):
            self.body.addWidget(widget)

    def _settings_toolbar(self) -> IconToolbar:
        toolbar = IconToolbar(self)
        section = toolbar.add_section("settings", t("settings"))
        button = section.add_text_action("save_settings", t("save"), "save", t("save_settings"), self.saveRequested.emit)
        set_variant(button, "primary")
        section.add_text_action(
            "reset_settings", t("reset_changes"), "reset", t("restore_the_last_saved_settings"), self.resetRequested.emit,
        )
        toolbar.add_stretch()
        return toolbar

    def _trash_toolbar(self) -> IconToolbar:
        toolbar = IconToolbar(self)
        section = toolbar.add_section("trash", t("trash"))
        section.add_text_action("empty", t("trash_empty_all"), "delete", t("trash_empty_help"), self.emptyTrashRequested.emit)
        return toolbar

    def set_dirty(self, dirty: bool) -> None:
        self.draft_status.setText(t("unsaved_changes") if dirty else t("all_saved"))

    def set_transparency_available(self, available: bool) -> None:
        self.transparency_notice.setVisible(not available)
