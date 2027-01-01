from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ..models.columns import configure_header
from .toolbar import IconToolbar
from .workspace import EmptyState, WorkspacePage


def configure_tiles(
    view: QtWidgets.QListView,
    selection: QtCore.QItemSelectionModel,
    delegate: QtWidgets.QAbstractItemDelegate,
) -> None:
    view.setModel(selection.model())
    view.setSelectionModel(selection)
    view.setItemDelegate(delegate)
    view.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
    view.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
    view.setMovement(QtWidgets.QListView.Movement.Static)
    view.setUniformItemSizes(True)
    view.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)


class CollectionTable(QtWidgets.QTableView):
    def __init__(self, model: QtCore.QAbstractTableModel, columns):
        super().__init__()
        self.setModel(model)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        configure_header(self, columns)


class CollectionPage(WorkspacePage):
    def __init__(
        self,
        title: str,
        subtitle: str,
        table: CollectionTable,
        empty_title: str,
        empty_description: str,
        toolbar_sections,
    ):
        super().__init__(title, subtitle)
        self.table = table
        self.empty = EmptyState(empty_title, empty_description)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        self.body.addWidget(self.stack, 1)
        self.toolbar = IconToolbar(self)
        self.toolbar.build(toolbar_sections)
        self.body.addWidget(self.toolbar)
