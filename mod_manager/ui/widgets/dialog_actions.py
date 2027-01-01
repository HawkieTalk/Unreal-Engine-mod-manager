from __future__ import annotations

from PySide6 import QtWidgets

from ...i18n import t
from ..theme import tokens
from .style_utils import apply_margins


def trailing_dialog_actions(*buttons: QtWidgets.QPushButton) -> QtWidgets.QHBoxLayout:
    layout = apply_margins(QtWidgets.QHBoxLayout(), margins=None, spacing=tokens.SPACE_SM)
    layout.addStretch()
    for button in buttons:
        layout.addWidget(button)
    return layout


def plan_review_actions(dialog: QtWidgets.QDialog) -> QtWidgets.QDialogButtonBox:
    buttons = QtWidgets.QDialogButtonBox(dialog)
    apply_button = buttons.addButton(t("apply_plan"), QtWidgets.QDialogButtonBox.AcceptRole)
    buttons.addButton(t("cancel_action"), QtWidgets.QDialogButtonBox.RejectRole)
    apply_button.setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons
