from __future__ import annotations

from ...i18n import t
from ..widgets.label_editor import LabelEditor
from ..widgets.workspace import WorkspacePage


class LabelsPage(WorkspacePage):
    def __init__(self, parent=None):
        super().__init__(t("labels"), t("labels_autosave_help"), parent)
        self.editor = LabelEditor(self)
        self.body.addWidget(self.editor)
