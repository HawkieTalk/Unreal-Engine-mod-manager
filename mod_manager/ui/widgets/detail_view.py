from __future__ import annotations

from ...i18n import t

from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from ..theme import tokens
from .style_utils import LINK, apply_margins, clear_layout, fixed_size_policy, set_variant
from .buttons import icon_button, text_button
from .detail_preview_image import DetailImageLabel, DetailPreviewImage
from .detail_thumbnail_gallery import DetailThumbnailGallery
from .flow_layout import FlowLayout, WrappingWidget
from .section import muted_label


class DetailGalleryPreview(QtWidgets.QWidget):
    def __init__(self, image: DetailPreviewImage, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self._layout = apply_margins(
            QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.TopToBottom, self),
            spacing=tokens.SPACE_SM,
        )
        self.image = image
        self._layout.addWidget(self.image, 1, QtCore.Qt.AlignTop)
        self.setFocusProxy(self.image)
        self.thumbnails = DetailThumbnailGallery(self)
        self._layout.addWidget(self.thumbnails, alignment=QtCore.Qt.AlignTop)

    def rescale(self, target: QtCore.QSize) -> None:
        spacing = self._layout.spacing()
        spare_height = target.height() - self.image.fitted_height(target)
        columns, rows, side = self.thumbnails.fitted_grid(
            target.width() + tokens.DETAIL_IMAGE_INSET, target.height(), spare_height, spacing,
        )
        self._layout.setDirection(QtWidgets.QBoxLayout.LeftToRight if side else QtWidgets.QBoxLayout.TopToBottom)
        if side and not self.thumbnails.isHidden():
            target.setWidth(target.width() - tokens.DETAIL_THUMBNAIL_WIDTH - spacing)
        self.image.update_scaled_pixmap(target)
        self.thumbnails.set_grid(columns, rows, side)


def detail_name_label(text: str, parent=None) -> QtWidgets.QLabel:
    label = muted_label(text, parent)
    label.setMinimumWidth(tokens.DETAIL_LABEL_MIN_WIDTH)
    label.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Preferred)
    return label


def display_path(path: Path | str) -> str:
    full = str(path)
    windows = "\\" in full or (len(full) > 1 and full[1] == ":")
    parsed = PureWindowsPath(full) if windows else PurePosixPath(full)
    parts = parsed.parts[1:] if parsed.anchor else parsed.parts
    visible_parts = tokens.PATH_VISIBLE_DIRECTORIES + 1
    if len(parts) > visible_parts:
        separator = "\\" if windows else "/"
        full = "…" + separator + separator.join(parts[-visible_parts:])
    if len(full) > tokens.PATH_MAX_CHARS:
        first = tokens.PATH_MAX_CHARS // 2
        last = tokens.PATH_MAX_CHARS - first - 1
        full = full[:first] + "…" + full[-last:]
    return full


class PathButton(QtWidgets.QPushButton):
    def __init__(self, path: Path, on_click: Callable, parent=None):
        self._display_path = display_path(path)
        super().__init__(self._display_path, parent)
        set_variant(self, LINK)
        self.setFlat(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setMinimumWidth(0)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.setToolTip(str(path))
        self.setAccessibleName(str(path))
        self.clicked.connect(lambda _checked=False, target=Path(path): on_click(target))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_text()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._update_text()

    def _update_text(self) -> None:
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        content = self.style().subElementRect(QtWidgets.QStyle.SE_PushButtonContents, option, self)
        self.setText(self.fontMetrics().elidedText(self._display_path, QtCore.Qt.ElideMiddle, max(0, content.width())))


def path_button(path: Path, on_click: Callable, parent=None) -> QtWidgets.QPushButton:
    return PathButton(path, on_click, parent)


def action_button(text: str, icon: QtGui.QIcon, tooltip: str, on_click: Callable, parent=None) -> QtWidgets.QPushButton:
    button = QtWidgets.QPushButton(text, parent)
    button.setIcon(icon)
    button.setToolTip(tooltip)
    button.clicked.connect(lambda _checked=False: on_click())
    return fixed_size_policy(button)


def selection_action(text: str, tooltip: str, icon: str, count: int, on_click: Callable) -> QtWidgets.QPushButton:
    button = text_button(text, tooltip, on_click, icon_name=icon)
    button.setEnabled(count > 0)
    button.setProperty("actionAvailable", count > 0)
    return button


def delete_mods_button(on_click: Callable) -> QtWidgets.QPushButton:
    return icon_button("delete", t("trash_help"), on_click, accessible_name=t("trash_delete_mods"))


class DetailPanel(QtWidgets.QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.frame = QtWidgets.QWidget()
        self.frame.setAutoFillBackground(True)
        set_variant(self.frame, "panel")
        self.layout = apply_margins(
            QtWidgets.QVBoxLayout(self.frame),
            margins=tokens.DETAIL_MARGIN,
            spacing=tokens.SPACE_SM,
        )
        self.layout.setAlignment(QtCore.Qt.AlignTop)
        self.layout.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setWidget(self.frame)
        self._rescale_timer = QtCore.QTimer(self)
        self._rescale_timer.setSingleShot(True)
        self._rescale_timer.timeout.connect(self.rescale_images)
        self.frame.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.frame and event.type() in (
            QtCore.QEvent.LayoutRequest,
            QtCore.QEvent.FontChange,
            QtCore.QEvent.StyleChange,
            QtCore.QEvent.Show,
        ):
            self._schedule_rescale()
        return super().eventFilter(obj, event)

    def viewportEvent(self, event):
        result = super().viewportEvent(event)
        if event.type() == QtCore.QEvent.Resize and hasattr(self, "_rescale_timer"):
            self._schedule_rescale()
        return result

    def _schedule_rescale(self) -> None:
        if not self._rescale_timer.isActive():
            self._rescale_timer.start(tokens.IMMEDIATE_MS)

    def clear(self) -> None:
        clear_layout(self.layout)

    def add_widget(self, widget: QtWidgets.QWidget) -> QtWidgets.QWidget:
        self.layout.addWidget(widget)
        return widget

    def add_heading(
        self, title: str, on_close: Callable | None = None, on_edit: Callable | None = None,
        on_settings: Callable | None = None, *, versions: QtWidgets.QWidget | None = None,
    ) -> None:
        label = QtWidgets.QLabel(title)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        set_variant(label, "heading")
        font = label.font()
        font.setPointSize(font.pointSize() + tokens.DETAIL_TITLE_FONT_STEP)
        font.setBold(True)
        label.setFont(font)
        actions = []
        if on_edit is not None:
            actions.append(icon_button("edit", t("rename_mod_help"), on_edit))
        if on_settings is not None:
            actions.append(icon_button("settings", t("mod_settings_help"), on_settings, accessible_name=t("mod_settings")))
        close = icon_button("remove", t("hide_details"), on_close) if on_close is not None else None
        if versions is None:
            label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
            if close is not None:
                actions.append(close)
            if actions:
                self.add_row(label, *actions)
            else:
                self.add_widget(label)
            return

        heading = WrappingWidget()
        row = apply_margins(QtWidgets.QHBoxLayout(heading), spacing=tokens.SPACE_SM)
        content = self._flow_row([label, *actions, versions])
        label.setProperty("toolbarStretch", 1)
        row.addWidget(content, 1)
        if close is not None:
            row.addWidget(close, alignment=QtCore.Qt.AlignTop)
        self.add_widget(heading)

    def add_actions(self, buttons: list[QtWidgets.QPushButton]) -> None:
        self.add_flow_row(buttons)

    def add_empty_selection(self, close: Callable) -> None:
        self.add_heading(t("no_mod_selected"), close)
        self.add_text_row(t("details"), t("select_a_mod_to_see_its_information_and_available_actions"))

    def add_selection_summary(self, total: int, installed: int, active: int, close: Callable) -> None:
        self.add_heading(t("value0_mods_selected", value0=str(total)), close)
        self.add_text_row(t("installed_mods"), str(installed))
        if active > installed:
            self.add_text_row(t("mod_partially_installed"), str(active - installed))
        self.add_text_row(t("not_installed_mods"), str(total - active))

    def add_selection_actions(
        self, inactive: int, active: int, *,
        install: Callable, uninstall: Callable, delete: Callable, favorite: Callable,
    ) -> None:
        self.add_actions([
            selection_action(t("install_value0", value0=str(inactive)),
                             t("install_selected_mods_that_are_not_installed"), "install", inactive, install),
            selection_action(t("uninstall_value0", value0=str(active)),
                             t("uninstall_selected_mods_that_are_installed"), "uninstall", active, uninstall),
            delete_mods_button(delete),
        ])
        self.add_actions([
            text_button(t("favorite"), t("add_or_remove_selected_mods_from_favorites"), favorite, icon_name="favorite"),
        ])

    def add_mod_actions(
        self, status: str, favorite: QtWidgets.QPushButton, install: QtWidgets.QPushButton, delete: Callable,
        fields: list[tuple[str, str]],
    ) -> None:
        status_label = muted_label(status)
        status_label.setWordWrap(True)
        self.add_flow_row([
            status_label, favorite, install, delete_mods_button(delete),
            *(self._inline_field(title, value) for title, value in fields),
        ])

    def add_path_row(self, label: str, path: Path, on_click: Callable) -> None:
        self.add_row(detail_name_label(label), path_button(path, on_click), stretch_last=True)

    def add_flow_row(self, widgets: list[QtWidgets.QWidget]) -> QtWidgets.QWidget:
        return self.add_widget(self._flow_row(widgets))

    @staticmethod
    def _flow_row(widgets: list[QtWidgets.QWidget]) -> WrappingWidget:
        host = WrappingWidget()
        layout = FlowLayout(host, constrain_items=True, center_rows=True)
        layout.setSpacing(tokens.SPACE_SM)
        for widget in widgets:
            layout.addWidget(widget)
        host.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        return host

    def add_label_buttons(self, buttons: list[QtWidgets.QPushButton]) -> None:
        if not buttons:
            self.add_text_row(t('labels'), "-")
            return
        for button in buttons:
            button.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        self.add_flow_row([detail_name_label(t('labels')), *buttons])

    def add_fields(self, fields: list[tuple[str, str]]) -> None:
        if fields:
            self.add_flow_row([self._inline_field(title, value) for title, value in fields])

    @staticmethod
    def _inline_field(title: str, value: str) -> QtWidgets.QWidget:
        host = QtWidgets.QWidget()
        row = apply_margins(QtWidgets.QHBoxLayout(host), spacing=tokens.SPACE_SM)
        label = muted_label(title)
        label.setWordWrap(True)
        text = QtWidgets.QLabel(value)
        text.setWordWrap(True)
        row.addWidget(label, alignment=QtCore.Qt.AlignVCenter)
        row.addWidget(text, alignment=QtCore.Qt.AlignVCenter)
        return host

    def add_row(self, *widgets, stretch_last: bool = False, trailing_stretch: bool = False):
        row = apply_margins(QtWidgets.QHBoxLayout(), margins=None)
        for index, widget in enumerate(widgets):
            last = index == len(widgets) - 1
            row.addWidget(widget, 1 if stretch_last and last else 0)
        if trailing_stretch:
            row.addStretch(1)
        self.layout.addLayout(row)
        return row

    def add_text_row(self, label: str, value: str) -> None:
        value_label = QtWidgets.QLabel(value)
        value_label.setWordWrap(True)
        self.add_row(detail_name_label(label), value_label, stretch_last=True)

    def add_stretch(self) -> None:
        self.layout.addStretch(1)

    def available_width(self) -> int:
        margins = self.layout.contentsMargins()
        width = self.viewport().width() or self.width()
        return max(1, width - margins.left() - margins.right())

    def image_target_size(self, image: DetailImageLabel | None = None) -> QtCore.QSize:
        width = self.available_width()
        margins = self.layout.contentsMargins()
        occupied_height = margins.top() + margins.bottom()
        content_count = 0
        container = image.parentWidget() if image is not None else None
        preview = container if isinstance(container, DetailGalleryPreview) else image
        for index in range(self.layout.count()):
            item = self.layout.itemAt(index)
            if item.spacerItem() is not None or item.isEmpty():
                continue
            content_count += 1
            if isinstance(item.widget(), (DetailImageLabel, DetailGalleryPreview)):
                continue
            height = item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()
            occupied_height += max(item.minimumSize().height(), height)
        if preview is None or self.layout.indexOf(preview) < 0:
            content_count += 1
        occupied_height += max(0, content_count - 1) * self.layout.spacing()
        return QtCore.QSize(
            max(1, width - tokens.DETAIL_IMAGE_INSET),
            max(1, self.viewport().height() - occupied_height),
        )

    def rescale_images(self) -> None:
        for index in range(self.layout.count()):
            widget = self.layout.itemAt(index).widget()
            if isinstance(widget, DetailGalleryPreview):
                widget.rescale(self.image_target_size(widget.image))
            elif isinstance(widget, DetailImageLabel):
                widget.update_scaled_pixmap(self.image_target_size(widget))
