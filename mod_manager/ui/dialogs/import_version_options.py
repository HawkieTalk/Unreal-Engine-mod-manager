from __future__ import annotations

from PySide6 import QtWidgets

from ...i18n import t
from ..theme import tokens
from ..widgets.dialog_actions import plan_review_actions
from ..widgets.import_version_options import ImportVersionOptions
from ..widgets.style_utils import apply_margins


class ImportVersionOptionsDialog(QtWidgets.QDialog):
    def __init__(self, parent, cfg, plans, targets):
        super().__init__(parent)
        self.setWindowTitle(t("import_version_options"))
        self.resize(*tokens.DIALOG_SIZE)
        self.options = ImportVersionOptions(self, cfg, plans, targets)
        self.status = QtWidgets.QLabel(self)
        self.status.setWordWrap(True)
        self.plans = []
        layout = apply_margins(QtWidgets.QVBoxLayout(self), tokens.DETAIL_MARGIN, tokens.SPACE_MD)
        layout.addWidget(self.options, 1)
        layout.addWidget(self.status)
        layout.addWidget(plan_review_actions(self))

    def accept(self) -> None:
        try:
            self.plans = self.options.validated_plans()
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return
        super().accept()
