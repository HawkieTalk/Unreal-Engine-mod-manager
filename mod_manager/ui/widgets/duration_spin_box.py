from __future__ import annotations

from PySide6 import QtGui, QtWidgets

from ...i18n import t
from ...settings_schema import SECONDS_PER_MINUTE


class DurationSpinBox(QtWidgets.QSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccelerated(True)

    def textFromValue(self, seconds: int) -> str:
        if seconds == SECONDS_PER_MINUTE:
            return t("mod_image_interval_minute_value")
        return t("mod_image_interval_seconds_value", seconds=self.locale().toString(seconds))

    def valueFromText(self, text: str) -> int:
        if text.strip() == t("mod_image_interval_minute_value"):
            return SECONDS_PER_MINUTE
        return super().valueFromText(self._seconds_text(text))

    def validate(self, text: str, position: int) -> tuple[QtGui.QValidator.State, str, int]:
        minute = t("mod_image_interval_minute_value")
        if text.strip() == minute:
            return QtGui.QValidator.State.Acceptable, text, position
        seconds = self._seconds_text(text)
        state, _, _ = super().validate(seconds, len(seconds))
        if state == QtGui.QValidator.State.Invalid and minute.startswith(text.strip()):
            state = QtGui.QValidator.State.Intermediate
        return state, text, position

    def _seconds_text(self, text: str) -> str:
        prefix, _, suffix = t("mod_image_interval_seconds_value").partition("{seconds}")
        return text.removeprefix(prefix).removesuffix(suffix).strip()
