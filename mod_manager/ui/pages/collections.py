from __future__ import annotations

from ...i18n import t
from ..controllers.widget_registry import ACTIONS
from ..models.broken_model import BrokenTableModel
from ..models.preset_model import PresetTableModel
from ..widgets.collection_page import CollectionPage, CollectionTable
from ..widgets.item_feedback import AnimatedItemDelegate, ItemFeedback
from ..widgets.pager import add_pager
from .toolbar_specs import BROKEN_TOOLBAR_SECTIONS, PRESETS_TOOLBAR_SECTIONS


def build_presets(window) -> None:
    window.presets_model = PresetTableModel(window.theme.palette, window)
    table = CollectionTable(window.presets_model, PresetTableModel.COLUMNS)
    table.setItemDelegate(AnimatedItemDelegate(table))
    ItemFeedback(table)
    table.doubleClicked.connect(window._toggle_preset_at_index)
    page = CollectionPage(
        t("presets"),
        t("save_and_restore_sets_of_mods"),
        table,
        t("no_presets_yet"),
        t("create_a_preset_to_save_a_set_of_mods"),
        PRESETS_TOOLBAR_SECTIONS,
    )
    window.presets_page = page
    window.presets_table = page.table
    window.presets_stack = page.stack
    window.presets_empty = page.empty
    window.presets_toolbar = page.toolbar

    window.preset_page_control = add_pager(
        page.toolbar.sections["page"],
        t("previous_presets_page"),
        t("next_presets_page"),
        lambda step: window._change_preset_page(step),
        window._set_preset_page,
    )
    window.preset_page_label = window.preset_page_control
    page.toolbar.connect_actions({
        "save": window._save_preset,
        "toggle": window._toggle_selected_presets,
        "delete": window._delete_selected_presets,
    })
    window.registry.extend(ACTIONS, page.toolbar.buttons.values())
    page.toolbar.add_stretch()


def build_broken(window) -> None:
    window.broken_model = BrokenTableModel(window)
    table = CollectionTable(window.broken_model, BrokenTableModel.COLUMNS)
    table.horizontalHeader().setStretchLastSection(True)
    page = CollectionPage(
        t("cleanup"),
        t("remove_broken_managed_links_while_preserving_your_source_mods"),
        table,
        t("no_broken_links"),
        t("managed_links_for_this_game_are_ready_to_use"),
        BROKEN_TOOLBAR_SECTIONS,
    )
    window.broken_page = page
    window.broken_table = page.table
    window.broken_stack = page.stack
    window.broken_empty = page.empty
    window.broken_toolbar = page.toolbar

    page.toolbar.connect_actions({
        "remove_selected": window._remove_selected_broken,
        "remove_all": window._remove_all_broken,
    })
    window.registry.extend(ACTIONS, page.toolbar.buttons.values())
    page.toolbar.add_stretch()
