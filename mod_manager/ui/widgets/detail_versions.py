from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6 import QtCore, QtGui, QtWidgets

from ...i18n import t
from ..icons import standard_icon
from ..theme import colors, tokens
from .buttons import icon_button, text_button
from .select import SelectBox
from .style_utils import apply_margins, set_variant, vertical_separator


_VERSION_STATUSES = (
    ("", "version_status_clear", "exclude"),
    ("working", "version_status_works", "compatibility_check"),
    ("issues", "version_status_issues", "compatibility_warning"),
    ("crashes", "version_status_crashes", "remove"),
)


class _VersionStatusDelegate(QtWidgets.QStyledItemDelegate):
    def paint(self, painter, option, index) -> None:
        inset = tokens.SPACE_SM
        content = QtWidgets.QStyleOptionViewItem(option)
        content.rect.adjust(inset, 0, -inset, 0)
        super().paint(painter, content, index)

    def sizeHint(self, option, index) -> QtCore.QSize:
        size = super().sizeHint(option, index)
        size.setWidth(size.width() + 2 * tokens.SPACE_SM)
        return size


class _VersionStatusBox(SelectBox):
    def __init__(self, current_status: str, parent=None):
        super().__init__(parent)
        set_variant(self, "compatibilityStatus")
        self.setAccessibleName(t("version_status"))
        self.setFixedSize(tokens.ICON_BUTTON_SIZE, tokens.ICON_BUTTON_SIZE)
        self.setIconSize(QtCore.QSize(tokens.ICON_SIZE, tokens.ICON_SIZE))
        self.setItemDelegate(_VersionStatusDelegate(self.view()))
        for value, label, _glyph in _VERSION_STATUSES:
            self.addItem(t(label), value)
        self.setCurrentIndex(max(0, self.findData(current_status)))
        self.currentIndexChanged.connect(self._update_tooltip)
        self._update_tooltip()
        self._refresh_icons()

    def _update_tooltip(self) -> None:
        self.setToolTip(t("version_status_tooltip", status=self.currentText()))

    def _refresh_icons(self) -> None:
        background = self.palette().color(QtGui.QPalette.Base).name()
        mode = "dark" if colors.is_dark_color(background) else "light"
        palette = colors.DARK_BASE if mode == "dark" else colors.LIGHT_BASE
        status_colors = colors.COMPATIBILITY_ICON_COLORS[mode]
        for index, (value, _label, glyph) in enumerate(_VERSION_STATUSES):
            color = status_colors.get(value, palette["muted"])
            self.setItemIcon(index, standard_icon(glyph, color=color))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.PaletteChange, QtCore.QEvent.StyleChange) and self.count():
            self._refresh_icons()

    def paintEvent(self, event) -> None:
        option = QtWidgets.QStyleOptionComboBox()
        self.initStyleOption(option)
        option.subControls &= ~QtWidgets.QStyle.SC_ComboBoxArrow
        painter = QtWidgets.QStylePainter(self)
        painter.drawComplexControl(QtWidgets.QStyle.CC_ComboBox, option)
        target = QtWidgets.QStyle.alignedRect(
            option.direction, QtCore.Qt.AlignCenter, self.iconSize(), option.rect
        )
        mode = QtGui.QIcon.Normal if self.isEnabled() else QtGui.QIcon.Disabled
        option.currentIcon.paint(painter, target, mode=mode)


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
        layout = apply_margins(QtWidgets.QHBoxLayout(self), spacing=tokens.SPACE_SM)
        layout.addWidget(vertical_separator(self))
        self._version_area = QtWidgets.QWidget(self)
        version_layout = apply_margins(QtWidgets.QHBoxLayout(self._version_area))
        layout.addWidget(self._version_area)
        self._hover_version = False
        active = next((version for version in versions if version["active"]), versions[0])
        number = "v" + str(active["number"])
        self.version_button = text_button(
            number, number, parent=self._version_area, elide=True,
        )
        self.version_button.setProperty("versionEditOverlay", True)
        if len(versions) > 1:
            self.version_button.setIcon(self.style().standardIcon(QtWidgets.QStyle.SP_ArrowDown))
        self.version_button.setIconSize(QtCore.QSize(tokens.ICON_SIZE, tokens.ICON_SIZE))
        self.version_button.setMinimumWidth(tokens.DETAIL_VERSION_MIN_WIDTH + tokens.ICON_BUTTON_SIZE)
        self.version_button.setEnabled(len(versions) > 1)
        self.version_button.setProperty("actionAvailable", len(versions) > 1)
        version_layout.addWidget(self.version_button)
        self.edit_button = icon_button(
            "edit", t("version_number_help"), lambda: on_edit(str(active["id"])),
            self._version_area, accessible_name=t("version_number"),
        )
        self._edit_opacity = QtWidgets.QGraphicsOpacityEffect(self.edit_button)
        self.edit_button.setGraphicsEffect(self._edit_opacity)
        self._update_edit_overlay()
        self.version_menu = self._build_version_menu(
            versions, selected_id, on_activate, on_edit, on_trash
        ) if len(versions) > 1 else None
        if self.version_menu is not None:
            self.version_button.clicked.connect(self._popup_version_menu)
            self.destroyed.connect(self.version_menu.close)
        for control in (self._version_area, self.version_button, self.edit_button):
            control.installEventFilter(self)
        current_status = next((version.get("status") for version in versions
                               if str(version["id"]) == selected_id), "")
        self.status = _VersionStatusBox(current_status or "", self)
        self.status.currentIndexChanged.connect(lambda index: on_status(self.status.itemData(index)))
        layout.addWidget(self.status)
        layout.addStretch()

    def _update_edit_overlay(self) -> None:
        active = self._hover_version or self.version_button.hasFocus() or self.edit_button.hasFocus()
        self._edit_opacity.setOpacity(float(active))
        self.edit_button.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, not active)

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
        kind = event.type()
        if watched is self._version_area and kind in (QtCore.QEvent.Enter, QtCore.QEvent.Leave):
            self._hover_version = kind == QtCore.QEvent.Enter
            self._update_edit_overlay()
        elif watched is self._version_area and kind == QtCore.QEvent.Resize:
            self.edit_button.move(self._version_area.width() - self.edit_button.width(),
                                  (self._version_area.height() - self.edit_button.height()) // 2)
        elif kind in (QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut):
            self._update_edit_overlay()
        elif watched is self.version_button and kind == QtCore.QEvent.EnabledChange:
            if not self.version_button.isEnabled() and self.version_menu is not None:
                self.version_menu.close()
        return super().eventFilter(watched, event)

    def hideEvent(self, event) -> None:
        if self.version_menu is not None:
            self.version_menu.close()
        super().hideEvent(event)
