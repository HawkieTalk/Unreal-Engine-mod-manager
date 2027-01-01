from __future__ import annotations

from PySide6 import QtCore

from ...i18n import t
from ...settings_schema import all_specs
from ..controllers.mod_context_menu import ModContextMenu
from ..controllers.quick_tools_controller import launch_quick_tool
from ..controllers.widget_registry import ACTIONS, SELECTION
from ..models.mod_model import ModTableModel
from ..models.tile_delegate import TileDelegate
from ..theme import tokens
from ..view_modes import MOD_ORDER_OPTIONS, order_label_for_key
from ..widgets.buttons import text_button
from ..widgets.filter_input import FilterInput
from ..widgets.filter_summary import FilterSummary
from ..widgets.item_feedback import ItemFeedback
from ..widgets.label_chips import LabelChipInteraction
from ..widgets.library_browser import (
    LibraryBrowser,
    LibraryScrollArea,
    LibraryTable,
    LibraryTiles,
    add_library_header_controls,
    setup_library_drop_target,
)
from ..widgets.library_status import LibraryStatus
from ..widgets.library_toolbars import LibraryActions, LibraryToolbar, configure_toolbar_combo
from ..widgets.quick_tools_bar import QuickToolsBar
from ..widgets.toolbar import IconToolbar
from .toolbar_specs import MODS_ACTION_SECTIONS, MODS_TOOLBAR_SECTIONS, SELECTION_ACTIONS


def build_mods_toolbar(window) -> IconToolbar:
    window.search_box = window._filter_box(t("search"), "search")
    window.label_filter_box = window._filter_box(t("label"), "label")
    configure_toolbar_combo(window.search_box, tokens.SEARCH_MIN_WIDTH)
    configure_toolbar_combo(window.label_filter_box, tokens.LABEL_FILTER_MIN_WIDTH)
    window.filter_boxes = (window.search_box, window.label_filter_box)
    window.filter_input = FilterInput(window.search_box, window.label_filter_box, window)
    toolbar = LibraryToolbar(
        window.mods_tab, MODS_TOOLBAR_SECTIONS, window.filter_input,
        tuple(MOD_ORDER_OPTIONS), order_label_for_key(window.mod_sort_key),
    )

    window.filter_modes = toolbar.filter_modes
    window.filter_modes.valueChanged.connect(window._change_filter_mode)
    window.order_box = toolbar.order_box
    window.order_box.activated.connect(window._activate_mod_order)
    window.order_direction_button = toolbar.order_direction_button
    window.view_list_button = toolbar.view_list_button
    window.view_tiles_button = toolbar.view_tiles_button
    window._set_icon_button_checked(window.view_list_button, not window._is_tile_view())
    window._set_icon_button_checked(window.view_tiles_button, window._is_tile_view())

    toolbar.connect_actions({
        "import_files": window._import_mod_files,
        "import_folder": window._import_mod_folder,
        "order_direction": window._toggle_mod_order_direction,
        "view_list": lambda: window._set_view_mode("list"),
        "view_tiles": lambda: window._set_view_mode("tiles"),
    })
    window.registry.extend(ACTIONS, toolbar.buttons.values())
    toolbar.add_stretch()
    window._update_mod_order_direction_button()
    return toolbar


def build_mods_actions(window) -> IconToolbar:
    toolbar = LibraryActions(
        window.mods_tab, MODS_ACTION_SECTIONS, lambda step: window._change_mod_page(step), window._set_mod_page,
    )
    window.page_control = toolbar.page_control
    window.page_label = window.page_control

    toolbar.connect_actions({
        "install_page": window._install_page,
        "uninstall_page": window._uninstall_page,
        "install_selected": window._install_selected_mods,
        "uninstall_selected": window._uninstall_selected_mods,
        "set_image": window._set_mod_image,
        "add_images": window._add_mod_images,
        "delete_mods": window._delete_selected_mods,
        "rename_mod": window._rename_selected_mod,
        "mod_settings": window._open_mod_settings,
    })
    window.registry.extend(ACTIONS, toolbar.buttons.values())
    for key in SELECTION_ACTIONS:
        button = toolbar.buttons[key]
        button.setEnabled(False)
        window.registry.add(SELECTION, button)
    toolbar.add_stretch()
    return toolbar


def _build_library_views(window) -> LibraryBrowser:
    window.mods_model = ModTableModel(window.theme.palette.accent, window)
    window.mods_table = LibraryTable(window.mods_model)
    setup_library_drop_target(window.mods_table, window)
    window._apply_state_column_width()
    window.mods_table.horizontalHeader().sectionClicked.connect(window._sort_mods_by_section)
    window.mods_table.doubleClicked.connect(lambda _index: window._toggle_selected_mods())
    selection = window.mods_table.selectionModel()
    selection.selectionChanged.connect(lambda _selected, _deselected: window._on_mod_selection_changed())
    window.label_delegate = window.mods_table.label_delegate
    window.favorite_delegate = window.mods_table.favorite_delegate
    window.favorite_delegate.favoriteToggled.connect(window._toggle_favorite_name)

    window.tile_delegate = TileDelegate(window.cfg, window.theme.palette, window)
    window.tiles_view = LibraryTiles(selection, window.tile_delegate)
    ItemFeedback(window.mods_table)
    ItemFeedback(window.tiles_view)
    setup_library_drop_target(window.tiles_view, window)
    window.tiles_view.zoomRequested.connect(window._zoom_tiles)
    window.tiles_view.doubleClicked.connect(lambda _index: window._toggle_selected_mods())
    window.tile_delegate.favoriteToggled.connect(window._toggle_favorite_name)
    window.tile_delegate.labelsRequested.connect(window._show_label_choices)

    window.label_interactions = []
    for view, delegate in ((window.mods_table, window.label_delegate), (window.tiles_view, window.tile_delegate)):
        interaction = LabelChipInteraction(view, delegate, lambda: not window.busy and window.library.ready)
        interaction.activated.connect(window._library_label_requested)
        interaction.choicesRequested.connect(window._show_label_choices)
        window.label_interactions.append(interaction)

    browser = LibraryBrowser(window.mods_table, window.tiles_view)
    window.mods_stack = browser.stack
    window.library_empty = browser.empty
    window.detail_scroll = browser.details
    window.detail_frame = browser.details.frame
    window.detail_layout = browser.details.layout
    return browser


def build_mods(window) -> None:
    window.quick_tools = QuickToolsBar(window.mods_tab)
    window.quick_tools.launchRequested.connect(lambda label, path: launch_quick_tool(window, label, path))
    window.registry.add(ACTIONS, window.quick_tools)
    spec = next(spec for spec in all_specs() if spec.key == "mod_details_visible")
    window.details_button = text_button(spec.label, spec.tooltip, window._toggle_details, icon_name="details")
    window.details_button.setCheckable(True)
    window.details_button.setChecked(bool(window.cfg.get(spec.key, True)))
    add_library_header_controls(window.mods_tab, window.quick_tools, window.details_button)
    window.registry.add(ACTIONS, window.details_button)

    window.mods_toolbar = window._build_mods_toolbar()
    window.filter_summary = FilterSummary(window.mods_tab)
    window.filter_summary.removeRequested.connect(window._clear_one_filter)
    window.filter_summary.clearRequested.connect(window._mods_clear)
    window.library_status = LibraryStatus(window.refresh_mods, window.mods_tab)
    window.statusBar().addPermanentWidget(window.library_status, 1)
    window.statusBar().setMinimumHeight(window.library_status.retry.sizeHint().height() + tokens.SPACE_SM)

    window.tile_splitter = _build_library_views(window)
    window.tile_splitter.splitterMoved.connect(lambda _pos, _index: window._save_tile_splitter_sizes())
    QtCore.QTimer.singleShot(tokens.IMMEDIATE_MS, window._restore_tile_splitter_sizes)
    window.library_scroll = LibraryScrollArea(
        window.mods_toolbar, window.filter_summary, window.tile_splitter, window.mods_tab,
    )
    window.mods_tab.body.addWidget(window.library_scroll, 1)
    window.mods_actions = window._build_mods_actions()
    window.mods_tab.body.addWidget(window.mods_actions)
    window.mod_menu = ModContextMenu(window)
    window._show_mod_view()
