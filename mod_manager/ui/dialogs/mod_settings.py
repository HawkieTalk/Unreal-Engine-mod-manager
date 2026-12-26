from __future__ import annotations

from pathlib import Path

from PySide6 import QtWidgets

from ...custom_mod_settings import ModInstallSettings, validate_mod_settings
from ...i18n import t
from ...mod_file_selection import validate_selected_files
from ...models import ModItem
from ...settings_schema import (
    MOD_SETTINGS_DISPLAY_NAME_FIELD, MOD_SETTINGS_FOLDER_FIELD, MOD_SETTINGS_LAYOUT_FIELD,
    MOD_SETTINGS_METHOD_FIELD, MOD_SETTINGS_MODE_FIELD,
)
from ..theme import tokens
from ..widgets.buttons import text_button
from ..widgets.covered_panel import CoveredPanel
from ..widgets.form import FormBuilder
from ..widgets.mod_file_selection import ModFileSelection
from ..widgets.segmented_control import SegmentedControl
from ..widgets.style_utils import apply_margins, set_variant
from . import prompts


class ModSettingsDialog(QtWidgets.QDialog):
    def __init__(self, parent, cfg: dict, mod: ModItem):
        super().__init__(parent)
        self.cfg = cfg
        self._locked = mod.has_installation
        current = mod.custom_settings
        self.setWindowTitle(t("mod_settings_title", name=mod.display_name))

        mode_spec = MOD_SETTINGS_MODE_FIELD
        self.mode_control = SegmentedControl((
            ("automatic", mode_spec.choice_labels[0], "", t("mod_settings_automatic_help")),
            ("custom", mode_spec.choice_labels[1], "", t("mod_settings_custom_help")),
        ), self)
        self.mode_control.setAccessibleName(mode_spec.label)
        self.mode_control.setToolTip(mode_spec.tooltip)
        self.mode_control.setEnabled(not self._locked)
        self.mode_control.valueChanged.connect(self._set_mode)

        fields = QtWidgets.QWidget(self)
        self.form = FormBuilder(fields)
        self.display_name_edit = self.form.add_spec(MOD_SETTINGS_DISPLAY_NAME_FIELD, current.display_name)
        self.display_name_edit.setPlaceholderText(mod.name)
        self.display_name_edit.setAccessibleName(MOD_SETTINGS_DISPLAY_NAME_FIELD.label)
        self.folder_edit = self.form.add_spec(
            MOD_SETTINGS_FOLDER_FIELD, current.folder or cfg.get("game_mods_dir", ""), self._browse_folder,
        )
        self.folder_edit.setMinimumWidth(tokens.FORM_MEDIUM_FIELD_WIDTH)
        self.folder_edit.setAccessibleName(MOD_SETTINGS_FOLDER_FIELD.label)
        self.install_mode = self.form.add_spec(
            MOD_SETTINGS_METHOD_FIELD, current.install_mode or cfg.get("install_mode", "link"),
        )
        self.install_mode.setAccessibleName(MOD_SETTINGS_METHOD_FIELD.label)
        self.layout_control = self.form.add_spec(MOD_SETTINGS_LAYOUT_FIELD, current.layout)
        self.layout_control.setAccessibleName(MOD_SETTINGS_LAYOUT_FIELD.label)
        self._source_is_folder = mod.src.is_dir()
        self.form.rows[MOD_SETTINGS_LAYOUT_FIELD.key].setVisible(self._source_is_folder)
        for spec in (MOD_SETTINGS_FOLDER_FIELD, MOD_SETTINGS_METHOD_FIELD, MOD_SETTINGS_LAYOUT_FIELD):
            self.form.rows[spec.key].setEnabled(not self._locked)
        self._fields_panel = CoveredPanel(fields, mode_spec.choice_labels[0], "settings", self)
        self.file_selection = ModFileSelection(mod.src, current.selected_files, self) if self._source_is_folder else None
        if self.file_selection is not None:
            self.file_selection.set_locked(self._locked)
        self._mode_message = QtWidgets.QLabel(self)
        self._mode_message.setWordWrap(True)
        self._validation_message = QtWidgets.QLabel(self)
        self._validation_message.setWordWrap(True)
        self._validation_message.hide()

        self.save_button = text_button(t("save"), t("mod_settings_save_help"), self.accept, icon_name="save")
        self._may_save = not self._locked or current.mode == "custom"
        self.save_button.setEnabled(self._may_save)
        self.save_button.setDefault(self._may_save)
        set_variant(self.save_button, "primary")
        cancel = text_button(t("cancel"), t("cancel"), self.reject)
        actions = apply_margins(QtWidgets.QHBoxLayout(), margins=None, spacing=tokens.SPACE_SM)
        actions.addStretch()
        actions.addWidget(self.save_button)
        actions.addWidget(cancel)

        layout = apply_margins(QtWidgets.QVBoxLayout(self), margins=tokens.PAGE_MARGIN, spacing=tokens.SPACE_MD)
        layout.addWidget(self.mode_control)
        layout.addWidget(self._mode_message)
        layout.addWidget(self._fields_panel)
        if self.file_selection is not None:
            layout.addWidget(self.file_selection, 1)
        layout.addWidget(self._validation_message)
        layout.addStretch()
        layout.addLayout(actions)
        initial_mode = current.mode if self._locked or self._source_is_folder else "custom"
        self._set_mode(initial_mode)

    @property
    def settings(self) -> ModInstallSettings:
        values = self.form.values()
        return ModInstallSettings(
            mode=self._mode,
            folder=values[MOD_SETTINGS_FOLDER_FIELD.key].strip(),
            install_mode=values[MOD_SETTINGS_METHOD_FIELD.key],
            display_name=values[MOD_SETTINGS_DISPLAY_NAME_FIELD.key].strip(),
            layout=values[MOD_SETTINGS_LAYOUT_FIELD.key],
            selected_files=self.file_selection.selected_files if self.file_selection is not None else None,
        )

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self.mode_control.set_value(mode)
        automatic = mode == "automatic"
        self.form.host.setEnabled(not automatic)
        self._fields_panel.set_covered(automatic)
        message = "custom_mod_uninstall_first" if self._locked else f"mod_settings_{mode}_help"
        self._mode_message.setText(t(message))
        self._validation_message.hide()

    def _browse_folder(self, _key: str) -> None:
        start = ""
        for value in (self.folder_edit.text().strip(), self.cfg.get("game_mods_dir")):
            if not value:
                continue
            try:
                directory = Path(value).expanduser()
                if directory.is_dir():
                    start = str(directory)
                    break
            except (OSError, RuntimeError, ValueError):
                continue
        selected = prompts.choose_directory(self, MOD_SETTINGS_FOLDER_FIELD.label, start)
        if selected:
            self.folder_edit.setText(selected)

    def accept(self) -> None:
        if not self._may_save:
            return
        settings = self.settings
        focus = self.display_name_edit if self._locked else self.folder_edit
        try:
            if settings.layout == "contents" and not self._source_is_folder:
                raise ValueError(t("custom_mod_invalid_settings"))
            if self.file_selection is not None and not self._locked:
                focus = self.file_selection.tree
                validate_selected_files(self.file_selection.source, settings.selected_files)
            focus = self.display_name_edit if self._locked else self.folder_edit
            validate_mod_settings(self.cfg, settings)
        except (OSError, ValueError) as error:
            self._validation_message.setText(str(error))
            self._validation_message.show()
            focus.setFocus()
            return
        super().accept()
