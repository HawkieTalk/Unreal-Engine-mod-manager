from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6 import QtWidgets

from ...i18n import t
from ..localization import system_action_text
from ..theme import tokens
from .filter_input import FilterInput
from .pager import add_pager
from .segmented_control import SegmentedControl
from .select import select_box
from .style_utils import set_variant
from .toolbar import IconToolbar


def configure_toolbar_combo(box: QtWidgets.QComboBox, width: int) -> None:
    box.setMinimumWidth(width)
    box.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(0)


class LibraryToolbar(IconToolbar):
    def __init__(
        self,
        parent: QtWidgets.QWidget,
        sections,
        filter_input: FilterInput,
        order_labels: Sequence[str],
        current_order_label: str,
    ):
        super().__init__(parent)
        self.build(sections)

        import_section = self.sections["import"]
        import_button = import_section.add_text_action("import_files", t("import_files"), "import", t("import_mod_files"))
        set_variant(import_button, "primary")
        import_section.add_action("import_folder", "folder", t("import_a_mod_folder"))

        filter_section = self.sections["filter"]
        filter_section.setProperty("toolbarStretch", 1)
        filter_section.add_widget(filter_input, 1)
        self.filter_modes = SegmentedControl((
            ("all", t("all"), "", t("all_mods")),
            ("installed", t("installed"), "", t("installed_mods")),
            ("not_installed", t("not_installed"), "", t("not_installed_mods")),
            ("favorite", "", "favorite", t("show_favorite_mods_only")),
        ))
        self.sections["show"].add_widget(self.filter_modes)

        self.order_box = select_box()
        configure_toolbar_combo(self.order_box, tokens.ORDER_MIN_WIDTH)
        self.order_box.addItems(order_labels)
        self.order_box.setCurrentText(current_order_label)
        order_section = self.sections["order"]
        order_section.add_widget(self.order_box)
        self.order_direction_button = order_section.add_action("order_direction", "toggle", t("sort_ascending"))

        self.view_list_button = self.buttons["view_list"]
        self.view_tiles_button = self.buttons["view_tiles"]
        for button in (self.view_list_button, self.view_tiles_button):
            button.setCheckable(True)


class LibraryActions(IconToolbar):
    def __init__(
        self,
        parent: QtWidgets.QWidget,
        sections,
        change_page: Callable[[int], None],
        set_page: Callable[[int], None],
    ):
        super().__init__(parent)
        self.build(sections)
        state = self.sections["state"]
        state.setProperty("wideSection", True)
        state.add_separator()
        state.add_text_action("install_selected", t("install_selected", count=0), "install", t("install_command"))
        state.add_text_action("uninstall_selected", t("uninstall_selected", count=0), "uninstall", t("uninstall_command"))

        self.page_control = add_pager(
            self.sections["page"], t("previous_mods_page"), t("next_mods_page"), change_page, set_page,
        )
        self.buttons["install_page"].setAccessibleName(system_action_text("install"))
        self.buttons["uninstall_page"].setAccessibleName(system_action_text("uninstall"))
