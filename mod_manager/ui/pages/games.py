from __future__ import annotations

from PySide6 import QtCore

from ...i18n import t
from ..widgets.profile_list import ProfileList
from ..widgets.style_utils import set_variant
from ..widgets.toolbar import IconToolbar
from ..widgets.workspace import WorkspacePage
from .toolbar_specs import GAMES_TOOLBAR_SECTIONS


class GameProfilesPage(WorkspacePage):
    selectRequested = QtCore.Signal(str)
    addRequested = QtCore.Signal()
    editRequested = QtCore.Signal(str)
    deleteRequested = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(t("game_profiles"), t("choose_a_game_or_add_a_profile_to_get_started"), parent)
        self.profiles = ProfileList(self)
        self.profiles.profileActivated.connect(self.selectRequested)
        self.body.addWidget(self.profiles, 1)
        self.toolbar = self._build_toolbar()
        self.body.addWidget(self.toolbar)

    def _build_toolbar(self) -> IconToolbar:
        toolbar = IconToolbar(self)
        choose, profiles = GAMES_TOOLBAR_SECTIONS
        toolbar.build((choose,))
        key, title, actions = profiles
        section = toolbar.add_section(key, title)
        button = section.add_text_action("add", t("add_profile"), "add", t("add_a_game_profile"))
        set_variant(button, "primary")
        section.add_actions(actions)
        toolbar.connect_actions({
            "select": lambda: self.selectRequested.emit(self.profiles.highlighted_id()),
            "add": self.addRequested.emit,
            "edit": lambda: self.editRequested.emit(self.profiles.highlighted_id()),
            "delete": lambda: self.deleteRequested.emit(self.profiles.highlighted_id()),
        })
        toolbar.add_stretch()
        return toolbar
