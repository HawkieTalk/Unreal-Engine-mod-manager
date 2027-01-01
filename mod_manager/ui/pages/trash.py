from __future__ import annotations

from ...i18n import t
from ..widgets.trash_view import TrashView
from ..widgets.workspace import WorkspacePage


class TrashPage(WorkspacePage):
    def __init__(self, cfg, runner):
        super().__init__(t("trash"), t("trash_help"))
        self.view = TrashView(self, cfg, runner)
        self.body.addWidget(self.view)
