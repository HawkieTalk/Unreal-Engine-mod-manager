from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ...settings_schema import LABEL_ICON_FIELD, LABEL_ICON_ONLY_FIELD
from ...i18n import t
from ..label_artwork import label_icon
from ..theme import tokens
from .buttons import icon_button
from .label_fields import label_field_group
from .select import select_box


class LabelIconEditor(QtCore.QObject):
    chooseRequested = QtCore.Signal()
    removeRequested = QtCore.Signal()
    displayChanged = QtCore.Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.preview = QtWidgets.QLabel()
        self.preview.setFixedSize(tokens.LABEL_ICON_PREVIEW_SIZE, tokens.LABEL_ICON_PREVIEW_SIZE)
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.choose = icon_button("image", LABEL_ICON_FIELD.tooltip, self.chooseRequested.emit)
        self.remove = icon_button("clear", t("remove_label_icon"), self.removeRequested.emit)
        self.display = select_box()
        self.display.addItems(LABEL_ICON_ONLY_FIELD.choices)
        self.display.currentIndexChanged.connect(lambda index: self.displayChanged.emit(bool(index)))
        self.groups = (
            label_field_group(LABEL_ICON_FIELD, self.preview, self.choose, self.remove),
            label_field_group(LABEL_ICON_ONLY_FIELD, self.display),
        )

    def set_definition(self, definition):
        with QtCore.QSignalBlocker(self.display):
            self.display.setCurrentIndex(int(definition.icon_only))
        self.remove.setEnabled(bool(definition.icon))
        self.display.setEnabled(bool(definition.icon))
        self.preview.setPixmap(label_icon(definition).pixmap(
            tokens.LABEL_ICON_PREVIEW_SIZE, tokens.LABEL_ICON_PREVIEW_SIZE))
        self.preview.setToolTip(LABEL_ICON_FIELD.tooltip)
