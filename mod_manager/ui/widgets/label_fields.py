from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ...settings_schema import LABEL_NAME_FIELD, LABEL_MODE_FIELD, FieldSpec
from ..theme import tokens
from .flow_layout import FlowLayout, WrappingWidget
from .section import muted_label
from .style_utils import apply_margins, fixed_size_policy


def text_control_width(widget: QtWidgets.QLineEdit, text: str) -> int:
    contents = QtCore.QSize(widget.fontMetrics().horizontalAdvance(text), widget.fontMetrics().height())
    option = QtWidgets.QStyleOptionFrame()
    widget.initStyleOption(option)
    return widget.style().sizeFromContents(
        QtWidgets.QStyle.CT_LineEdit, option, contents, widget,
    ).width() + tokens.SPACE_LG


class LabelNameEdit(QtWidgets.QLineEdit):
    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(
            text_control_width(self, "0" * tokens.LABEL_FIELD_MIN_CHARS),
            super().sizeHint().height(),
        )

    def minimumSizeHint(self) -> QtCore.QSize:
        return self.sizeHint()


def label_field_group(spec: FieldSpec, *controls: QtWidgets.QWidget) -> QtWidgets.QWidget:
    group = fixed_size_policy(QtWidgets.QWidget())
    row = apply_margins(QtWidgets.QHBoxLayout(group), spacing=tokens.SPACE_SM)
    caption = muted_label(spec.label)
    caption.setToolTip(spec.tooltip)
    row.addWidget(caption)
    if len(controls) == 1:
        controls[0].setToolTip(spec.tooltip)
        controls[0].setAccessibleName(spec.label)
        caption.setBuddy(controls[0])
    for control in controls:
        row.addWidget(control)
    return group


class LabelFields(WrappingWidget):
    def __init__(self, name_edit: LabelNameEdit, mode_box: QtWidgets.QComboBox,
                 artwork_groups: tuple[QtWidgets.QWidget, QtWidgets.QWidget], parent=None):
        super().__init__(parent)
        layout = FlowLayout(self)
        self.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        layout.addWidget(label_field_group(LABEL_NAME_FIELD, name_edit))
        layout.addWidget(label_field_group(LABEL_MODE_FIELD, mode_box))
        for group in artwork_groups:
            layout.addWidget(group)
