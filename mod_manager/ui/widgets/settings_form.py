from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ...settings_schema import INT, SETTINGS_SECTIONS, FieldSpec, all_specs
from ..theme.colors import Palette
from ..theme.manager import build_font
from .font_preview import FontPreview
from .form import FormBuilder, write_field
from .style_utils import apply_margins
from .theme_preview import ThemePreview

ACCENT_KEY = "gui_accent_color"
TEXT_KEY = "gui_text_color"
MODE_SUFFIX = "_mode"
COLOR_ACTIONS = {
    ACCENT_KEY: ("choose_accent", "image", t("choose_the_accent_colour")),
    TEXT_KEY: ("choose_text", "image", t("choose_the_text_colour")),
}
FIELD_CHANGE_SIGNALS = ("changed", "toggled", "currentTextChanged", "valueChanged", "textChanged")


class SettingsForm(QtWidgets.QScrollArea):
    edited = QtCore.Signal()
    colorRequested = QtCore.Signal(str)
    colorModeChanged = QtCore.Signal()
    fontChanged = QtCore.Signal()

    def __init__(self, values: Mapping[str, object], parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        wrapper = QtWidgets.QWidget()
        wrapper_layout = QtWidgets.QVBoxLayout(wrapper)
        wrapper_layout.setAlignment(QtCore.Qt.AlignTop)
        host = QtWidgets.QWidget()
        self.form = FormBuilder(host)
        for title, specs in SETTINGS_SECTIONS:
            self._add_section(title, specs, values)
        wrapper_layout.addWidget(host)
        wrapper_layout.addStretch(1)
        self.setWidget(wrapper)

        for key in COLOR_ACTIONS:
            self.fields[key + MODE_SUFFIX].currentTextChanged.connect(self._on_color_mode_changed)
        self.update_color_rows()
        self.fields["gui_font_family"].currentTextChanged.connect(self.fontChanged)
        self.fields["gui_font_size"].textChanged.connect(self.fontChanged)
        for field in self.fields.values():
            for name in FIELD_CHANGE_SIGNALS:
                signal = getattr(field, name, None)
                if signal is not None:
                    signal.connect(self.edited)
                    break

    @property
    def fields(self) -> dict[str, QtWidgets.QWidget]:
        return self.form.fields

    def _add_section(self, title: str, specs: Sequence[FieldSpec], values: Mapping[str, object]) -> None:
        self.form.add_section(title)
        pending_int = None
        for spec in specs:
            value = values[spec.key]
            if spec.kind == INT and spec.depends_on is None and not spec.uses_spin_box:
                if pending_int is None:
                    pending_int = (spec, value)
                else:
                    self.form.add_spec_pair(pending_int, (spec, value))
                    pending_int = None
                continue
            if pending_int is not None:
                self.form.add_spec(*pending_int)
                pending_int = None
            action = COLOR_ACTIONS.get(spec.key)
            self.form.add_spec(spec, value, action=(
                *action, lambda key=spec.key: self.colorRequested.emit(key)
            ) if action else None)
        if pending_int is not None:
            self.form.add_spec(*pending_int)
        if title == t("appearance"):
            self._add_previews()

    def _add_previews(self) -> None:
        container = QtWidgets.QWidget()
        self.font_preview = FontPreview(t("aa_the_quick_brown_fox_0123456789"), container)
        row = apply_margins(QtWidgets.QVBoxLayout(container), margins=None)
        row.addWidget(self.font_preview)
        self.font_preview.heightChanged.connect(container.setMinimumHeight)
        self.font_preview.heightChanged.connect(self._refresh_font_layout)
        container.setMinimumHeight(self.font_preview.minimumHeight())
        self.form.add_widget(t("font_preview"), container)

        self.theme_preview = ThemePreview()
        self.theme_preview.accentModeRequested.connect(lambda: self.toggle_color_mode(ACCENT_KEY))
        self.theme_preview.textModeRequested.connect(lambda: self.toggle_color_mode(TEXT_KEY))
        self.form.add_widget(t("theme_preview"), self.theme_preview)

    def _refresh_font_layout(self, _height: int) -> None:
        section = self.form.sections[t("appearance")]
        section.form_layout.invalidate()
        section.layout().invalidate()
        section.updateGeometry()

    def set_font_preview(self, base_font: QtGui.QFont) -> None:
        draft = {
            "gui_font_family": self.fields["gui_font_family"].currentText(),
            "gui_font_size": self.fields["gui_font_size"].text(),
        }
        self.font_preview.setFont(build_font(draft, base_font) or base_font)

    def draft_color(self, key: str) -> QtGui.QColor:
        return QtGui.QColor(self.fields[key].text())

    def set_color(self, key: str, color: QtGui.QColor) -> None:
        self.fields[key].setText(color.name())

    def color_for_picker(self, key: str, palette: Palette) -> QtGui.QColor:
        draft = self.draft_color(key)
        return draft if draft.isValid() else self._fallback_color(key, palette)

    def color(self, key: str, palette: Palette) -> QtGui.QColor:
        if self.fields[key + MODE_SUFFIX].currentText() == "custom":
            return self.color_for_picker(key, palette)
        return self._fallback_color(key, palette)

    @staticmethod
    def _fallback_color(key: str, palette: Palette) -> QtGui.QColor:
        return QtGui.QColor(palette.accent if key == ACCENT_KEY else palette.fg)

    def set_theme_preview(self, palette: Palette) -> None:
        accent = self.color(ACCENT_KEY, palette)
        text = self.color(TEXT_KEY, palette)
        self.theme_preview.set_colors(palette.mode, accent, text)

    def toggle_color_mode(self, key: str) -> None:
        combo = self.fields[key + MODE_SUFFIX]
        combo.setCurrentText("custom" if combo.currentText() == "system" else "system")

    def update_color_rows(self) -> None:
        for spec in all_specs():
            if spec.depends_on:
                other_key, required = spec.depends_on
                self.form.set_row_visible(spec.key, self.fields[other_key].currentText() == required)

    def _on_color_mode_changed(self) -> None:
        self.update_color_rows()
        self.colorModeChanged.emit()

    def set_values(self, values: Mapping[str, object]) -> None:
        for key, value in values.items():
            write_field(self.fields[key], value)
        self.update_color_rows()

    def values(self) -> dict:
        return self.form.values()
