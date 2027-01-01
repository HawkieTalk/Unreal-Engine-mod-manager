from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6 import QtCore, QtWidgets

from ...i18n import t
from ..theme import tokens
from .buttons import icon_button, text_button
from .style_utils import apply_margins


class DetailVersionsWidget(QtWidgets.QWidget):
    def __init__(
        self,
        versions: Sequence[dict],
        selected_id: str,
        on_activate: Callable[[str], None],
        on_edit: Callable[[str], None],
        on_trash: Callable[[str], None],
        on_status: Callable[[str], None],
        parent=None,
    ):
        super().__init__(parent)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        layout = apply_margins(QtWidgets.QVBoxLayout(self), margins=None, spacing=tokens.SPACE_SM)
        self.meta_row = QtWidgets.QWidget(self)
        self.metadata = apply_margins(QtWidgets.QGridLayout(self.meta_row), spacing=tokens.SPACE_SM)
        self.metadata.setColumnStretch(2, 1)
        active_controls = apply_margins(QtWidgets.QHBoxLayout(), spacing=tokens.SPACE_SM)
        self.metadata.addLayout(active_controls, 0, 0)
        self._status_below = False
        active = next((version for version in versions if version["active"]), versions[0])
        self.version_button = text_button(
            "v" + str(active["number"]),
            "v" + str(active["number"]),
            parent=self.meta_row,
            elide=True,
        )
        if len(versions) > 1:
            self.version_button.setIcon(self.style().standardIcon(QtWidgets.QStyle.SP_ArrowDown))
        self.version_button.setIconSize(QtCore.QSize(tokens.ICON_SIZE, tokens.ICON_SIZE))
        self.version_button.setAccessibleName("v" + str(active["number"]))
        self.version_button.setEnabled(len(versions) > 1)
        self.version_button.setProperty("actionAvailable", len(versions) > 1)
        active_controls.addWidget(self.version_button)
        edit = icon_button("edit", t("version_number_help"), lambda: on_edit(str(active["id"])))
        edit.setAccessibleName(t("version_number"))
        active_controls.addWidget(edit)
        self.version_menu = self._build_version_menu(
            versions, selected_id, on_activate, on_edit, on_trash
        ) if len(versions) > 1 else None
        if self.version_menu is not None:
            self.version_button.clicked.connect(self._popup_version_menu)
            self.version_button.installEventFilter(self)
            self.destroyed.connect(self.version_menu.close)
        self.status = QtWidgets.QComboBox(self.meta_row)
        self.status.setAccessibleName(t("version_status"))
        self.status.setToolTip(t("version_status"))
        self.status.addItem(t("version_status_clear"), "")
        for value, label in (("working", "version_status_works"), ("issues", "version_status_issues"),
                             ("crashes", "version_status_crashes")):
            self.status.addItem(t(label), value)
        self._size_status()
        current_status = next((version.get("status") for version in versions
                               if str(version["id"]) == selected_id), "")
        index = self.status.findData(current_status or "")
        self.status.setCurrentIndex(max(0, index))
        self.status.currentIndexChanged.connect(lambda index: on_status(self.status.itemData(index)))
        self.metadata.addWidget(self.status, 0, 1)
        layout.addWidget(self.meta_row)

    def _build_version_menu(self, versions, selected_id, on_activate, on_edit, on_trash):
        menu = QtWidgets.QMenu(self)
        menu.setAccessibleName(t("version_history"))
        inactive = []
        for version in versions:
            version_id = str(version["id"])
            number = "v" + str(version["number"])
            action = menu.addAction(number)
            action.setToolTip(t("version_activate_number", number=number))
            action.setCheckable(version_id == selected_id)
            action.setChecked(version_id == selected_id)
            action.setEnabled(version_id != selected_id)
            action.setData(version_id)
            if not version["active"]:
                inactive.append((number, version_id))
            action.triggered.connect(
                lambda _checked=False, item=action: self._run_menu_action(
                    menu, on_activate, item.data()
                )
            )
        if inactive:
            menu.addSeparator()
            management = menu.addMenu(t("version_history"))
            for number, version_id in inactive:
                version_menu = management.addMenu(number)
                edit = version_menu.addAction(t("version_number_help"))
                edit.setData(version_id)
                edit.triggered.connect(
                    lambda _checked=False, current=version_id: self._run_menu_action(
                        menu, on_edit, current
                    )
                )
                remove = version_menu.addAction(t("version_trash"))
                remove.setData(version_id)
                remove.triggered.connect(
                    lambda _checked=False, current=version_id: self._run_menu_action(
                        menu, on_trash, current
                    )
                )
        return menu

    @staticmethod
    def _run_menu_action(menu, callback, version_id) -> None:
        menu.close()
        callback(str(version_id))

    def _popup_version_menu(self) -> None:
        if self.version_menu is None or not self.version_button.isEnabled():
            return
        self.version_menu.popup(self.version_button.mapToGlobal(
            QtCore.QPoint(0, self.version_button.height())
        ))

    def eventFilter(self, watched, event) -> bool:
        if watched is self.version_button and event.type() == QtCore.QEvent.EnabledChange:
            if not self.version_button.isEnabled() and self.version_menu is not None:
                self.version_menu.close()
        return super().eventFilter(watched, event)

    def hideEvent(self, event) -> None:
        if self.version_menu is not None:
            self.version_menu.close()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._size_status()
            self._layout_status()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_status()

    def _size_status(self) -> None:
        metrics = self.status.fontMetrics()
        widest_label = max((metrics.horizontalAdvance(self.status.itemText(index))
                            for index in range(self.status.count())), default=0)
        frame = tokens.COMBO_PAD_LEFT + tokens.COMBO_PAD_RIGHT + 2 * tokens.BORDER_WIDTH
        self.status.setFixedWidth(max(tokens.FORM_SHORT_FIELD_WIDTH, widest_label + frame))

    def _layout_status(self) -> None:
        dropdown_width = (
            self.version_button.iconSize().width() + tokens.SPACE_SM
            if not self.version_button.icon().isNull() else 0
        )
        width = (tokens.DETAIL_VERSION_MIN_WIDTH + dropdown_width + tokens.ICON_BUTTON_SIZE
                 + self.status.width() + 2 * tokens.SPACE_SM)
        below = width > self.width()
        if below == self._status_below:
            return
        self._status_below = below
        self.metadata.removeWidget(self.status)
        if below:
            self.metadata.addWidget(self.status, 1, 0, 1, 3, QtCore.Qt.AlignLeft)
        else:
            self.metadata.addWidget(self.status, 0, 1)
