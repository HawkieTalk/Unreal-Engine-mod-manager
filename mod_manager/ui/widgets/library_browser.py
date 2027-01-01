from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ...i18n import t
from ..models.favorite_delegate import FavoriteDelegate
from ..models.label_delegate import LabelChipsDelegate
from ..models.list_view import ModListView
from ..models.mod_model import ModTableModel
from ..theme import tokens
from .collection_page import CollectionTable, configure_tiles
from .detail_view import DetailPanel
from .item_feedback import AnimatedItemDelegate
from .style_utils import apply_margins
from .workspace import EmptyState, WorkspacePage


def setup_library_drop_target(view: QtWidgets.QAbstractItemView, event_filter: QtCore.QObject) -> None:
    view.setMouseTracking(True)
    view.setAcceptDrops(True)
    view.viewport().setAcceptDrops(True)
    view.viewport().installEventFilter(event_filter)


class LibraryTable(CollectionTable):
    def __init__(self, model: ModTableModel):
        super().__init__(model, model.COLUMNS)
        self.setItemDelegate(AnimatedItemDelegate(self))
        self.horizontalHeader().setSectionsClickable(True)
        self.label_delegate = LabelChipsDelegate(self)
        self.setItemDelegateForColumn(tokens.MOD_LABEL_COLUMN, self.label_delegate)
        self.favorite_delegate = FavoriteDelegate(self)
        self.setItemDelegateForColumn(1, self.favorite_delegate)


class LibraryTiles(ModListView):
    def __init__(
        self,
        selection_model: QtCore.QItemSelectionModel,
        delegate: QtWidgets.QAbstractItemDelegate,
    ):
        super().__init__()
        configure_tiles(self, selection_model, delegate)


class LibraryBrowser(QtWidgets.QSplitter):
    def __init__(self, table: LibraryTable, tiles: LibraryTiles):
        super().__init__()
        self.setMinimumHeight(tokens.EMPTY_STATE_MIN_HEIGHT)
        self.setHandleWidth(tokens.SPLITTER_WIDTH)
        self.setChildrenCollapsible(False)

        self.stack = QtWidgets.QStackedWidget()
        self.empty = EmptyState(t("no_mods_to_show"), t("import_files_or_a_folder_or_clear_the_current_filters"))
        for widget in (table, tiles, self.empty):
            self.stack.addWidget(widget)

        self.details = DetailPanel()
        self.details.setMinimumWidth(tokens.DETAIL_PANEL_MIN_WIDTH)
        self.addWidget(self.stack)
        self.addWidget(self.details)
        self.setStretchFactor(0, tokens.TILE_LIST_STRETCH)
        self.setStretchFactor(1, tokens.TILE_DETAIL_STRETCH)


class LibraryScrollArea(QtWidgets.QScrollArea):
    def __init__(
        self,
        toolbar: QtWidgets.QWidget,
        summary: QtWidgets.QWidget,
        browser: LibraryBrowser,
        parent: QtWidgets.QWidget,
    ):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QtWidgets.QWidget()
        layout = apply_margins(QtWidgets.QVBoxLayout(content), spacing=tokens.SPACE_2XL)
        layout.addWidget(toolbar)
        layout.addWidget(summary)
        layout.addWidget(browser, 1)
        self.setWidget(content)


def add_library_header_controls(
    page: WorkspacePage, quick_tools: QtWidgets.QWidget, details_button: QtWidgets.QAbstractButton
) -> None:
    page.header.setStretch(0, tokens.LIBRARY_HEADER_TITLE_STRETCH)
    page.header.addWidget(quick_tools, tokens.QUICK_TOOLS_HEADER_STRETCH)
    page.header.addWidget(details_button)
