from __future__ import annotations

import re

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ...settings_schema import SECONDS_PER_MINUTE


class DurationSpinBox(QtWidgets.QAbstractSpinBox):
    valueChanged = QtCore.Signal(object)

    def __init__(self, minimum: int, parent=None):
        super().__init__(parent)
        self._minimum = minimum
        self._value = minimum
        self._units = {
            "": 1,
            t("mod_image_interval_seconds_value", seconds="").strip().casefold(): 1,
            t("mod_image_interval_minutes_value", minutes="").strip().casefold(): SECONDS_PER_MINUTE,
        }
        self.setAccelerated(True)
        self.lineEdit().textEdited.connect(self._track_text)
        self.editingFinished.connect(self._commit_text)
        self.setValue(minimum)

    def value(self) -> int:
        value = self._parse(self.text())[1]
        return self._value if value is None else value

    def setValue(self, seconds: int) -> None:
        seconds = max(self._minimum, seconds)
        self.lineEdit().setText(self.textFromValue(seconds))
        self._update_value(seconds)

    def textFromValue(self, seconds: int) -> str:
        minutes, remainder = divmod(seconds, SECONDS_PER_MINUTE)
        if not remainder:
            return t("mod_image_interval_minutes_value", minutes=minutes)
        return t("mod_image_interval_seconds_value", seconds=seconds)

    def validate(self, text: str, position: int) -> tuple[QtGui.QValidator.State, str, int]:
        return self._parse(text)[0], text, position

    def fixup(self, text: str) -> str:
        return self.textFromValue(self._value)

    def stepBy(self, steps: int) -> None:
        self.setValue(self.value() + steps)

    def stepEnabled(self) -> QtWidgets.QAbstractSpinBox.StepEnabledFlag:
        flags = QtWidgets.QAbstractSpinBox.StepEnabledFlag
        if self.value() > self._minimum:
            return flags.StepUpEnabled | flags.StepDownEnabled
        return flags.StepUpEnabled

    def _parse(self, text: str) -> tuple[QtGui.QValidator.State, int | None]:
        states = QtGui.QValidator.State
        text = text.strip()
        if not text:
            return states.Intermediate, None
        match = re.fullmatch(r"(\d+)\s*(.*)", text)
        if match is None:
            return states.Invalid, None
        amount, unit = match.groups()
        unit = unit.casefold()
        multiplier = self._units.get(unit)
        if multiplier is None:
            state = states.Intermediate if any(suffix.startswith(unit) for suffix in self._units) else states.Invalid
            return state, None
        try:
            value = int(amount) * multiplier
        except ValueError:
            return states.Invalid, None
        if value < self._minimum:
            return states.Intermediate, None
        return states.Acceptable, value

    def _track_text(self, text: str) -> None:
        value = self._parse(text)[1]
        if value is not None:
            self._update_value(value)

    def _commit_text(self) -> None:
        self.setValue(self.value())

    def _update_value(self, value: int) -> None:
        if self._value != value:
            self._value = value
            self.valueChanged.emit(value)
