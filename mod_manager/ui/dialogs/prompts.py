from __future__ import annotations

from ...i18n import t

from PySide6 import QtGui, QtWidgets


def choose_preset_creation(parent, snapshot):
    from .preset_creation import PresetCreationDialog

    dialog = PresetCreationDialog(parent, snapshot)
    try:
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return None
        return dialog.preset_name, dialog.selected_mod_names
    finally:
        dialog.deleteLater()


def choose_install_conflict(parent, conflict) -> str:
    from .install_conflict import InstallConflictDialog

    dialog = InstallConflictDialog(parent, conflict)
    try:
        dialog.exec()
        return dialog.choice
    finally:
        dialog.deleteLater()


def review_preset_plan(parent, plan) -> bool:
    from ..widgets.preset_review import PresetReview
    dialog = PresetReview(parent, plan)
    try:
        return dialog.exec() == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()


def review_plan(parent, title: str, rows, summary: str = "") -> bool:
    from ..widgets.plan_review import PlanReview
    dialog = PlanReview(parent, title, rows, summary)
    try:
        return dialog.exec() == QtWidgets.QDialog.Accepted
    finally:
        dialog.deleteLater()


def choose_import_versions(parent, cfg, plans, targets):
    from .import_version_options import ImportVersionOptionsDialog

    dialog = ImportVersionOptionsDialog(parent, cfg, plans, targets)
    try:
        return dialog.plans if dialog.exec() == QtWidgets.QDialog.Accepted else None
    finally:
        dialog.deleteLater()


def show_error(parent, title: str, message: str) -> None:
    QtWidgets.QMessageBox.critical(parent, title, message)


def show_warning(parent, title: str, message: str) -> None:
    QtWidgets.QMessageBox.warning(parent, title, message)


def show_info(parent, title: str, message: str) -> None:
    QtWidgets.QMessageBox.information(parent, title, message)


def ask_yes_no(parent, title: str, message: str, *, default_no: bool = False) -> bool:
    answer = QtWidgets.QMessageBox.question(
        parent,
        title,
        message,
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
        QtWidgets.QMessageBox.No if default_no else QtWidgets.QMessageBox.NoButton,
    )
    return answer == QtWidgets.QMessageBox.Yes


def choose_directory(parent, title: str, directory: str = "") -> str:
    return QtWidgets.QFileDialog.getExistingDirectory(parent, title, directory)


def choose_files(parent, title: str, file_filter: str = "") -> list[str]:
    paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(parent, title, "", file_filter)
    return list(paths)


def choose_open_file(parent, title: str, file_filter: str = "") -> str:
    path, _selected = QtWidgets.QFileDialog.getOpenFileName(parent, title, "", file_filter)
    return path


def choose_color(parent, current: QtGui.QColor, title: str) -> QtGui.QColor:
    return QtWidgets.QColorDialog.getColor(current, parent, title)


def choose_preview_image(parent, source, count: int, clipboard: bool = False, *, added: int = 0) -> str:
    from .preview_confirmation import PreviewConfirmationDialog

    dialog = PreviewConfirmationDialog(parent, source, count, clipboard, added=added)
    try:
        dialog.exec()
        return dialog.choice
    finally:
        dialog.deleteLater()


def choose_item(parent, title: str, label: str, items: list[str], current: int = 0) -> tuple[str, bool]:
    return QtWidgets.QInputDialog.getItem(parent, title, label, items, current, False)


def choose_label(parent, names, definitions=None) -> tuple[str, bool]:
    from .label_choice import LabelChoiceDialog

    dialog = LabelChoiceDialog(parent, names, definitions)
    try:
        accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        return dialog.selected_label, accepted
    finally:
        dialog.deleteLater()


def choose_text(parent, title: str, label: str, text: str = "") -> tuple[str, bool]:
    return QtWidgets.QInputDialog.getText(parent, title, label, text=text)


def choose_mod_name(parent, mod) -> tuple[str, bool]:
    from .rename_mod import RenameModDialog
    dialog = RenameModDialog(parent, mod)
    try:
        accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        return dialog.new_name, accepted
    finally:
        dialog.deleteLater()


def choose_mod_settings(parent, cfg, mod):
    from .mod_settings import ModSettingsDialog
    dialog = ModSettingsDialog(parent, cfg, mod)
    try:
        accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        return dialog.settings if accepted else None
    finally:
        dialog.deleteLater()


def choose_import_conflict(parent, name: str) -> str:
    dialog = QtWidgets.QMessageBox(parent)
    dialog.setWindowTitle(t('import_name_conflict'))
    dialog.setText(t('the_import_target_value0_already_exists_choose_how_to_import_the_new_mod', value0=f'{name}'))
    replace = dialog.addButton(t('replace'), QtWidgets.QMessageBox.DestructiveRole)
    keep = dialog.addButton(t('keep_both'), QtWidgets.QMessageBox.AcceptRole)
    skip = dialog.addButton(t('skip'), QtWidgets.QMessageBox.RejectRole)
    dialog.setDefaultButton(keep)
    dialog.setEscapeButton(skip)
    dialog.exec()
    return "replace" if dialog.clickedButton() is replace else "keep_both" if dialog.clickedButton() is keep else "skip"
