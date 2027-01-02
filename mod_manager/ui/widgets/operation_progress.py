from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

from ..theme import colors, tokens
from .operation_progress_strip import OperationProgressStrip as OperationProgressStrip
from .style_utils import apply_margins, set_variant
from .window_background import WindowBackground


_STEP_STATES = {"pending", "running", "current", "completed", "partial", "failed", "cancelled", "skipped"}


def _wrapped_label(parent: QtWidgets.QWidget, text: str = "") -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text, parent)
    label.setWordWrap(True)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
    label.setSizePolicy(policy)
    return label


@dataclass(frozen=True)
class ProgressStep:
    title: str
    state: str = "pending"
    detail: str = ""
    completed: int | None = None
    total: int | None = None

    def __post_init__(self) -> None:
        if self.state not in _STEP_STATES:
            raise ValueError(f"Unsupported progress step state: {self.state}")
        if self.completed is not None and self.completed < 0:
            raise ValueError("completed must not be negative")
        if self.total is not None and self.total < 0:
            raise ValueError("total must not be negative")
        if self.completed is not None and self.total is not None and self.completed > self.total:
            raise ValueError("completed must not exceed total")


class _StepMarker(QtWidgets.QWidget):
    def __init__(self, state: str, first: bool, last: bool, parent=None):
        super().__init__(parent)
        self.state = state
        self.first = first
        self.last = last
        self.setFixedWidth(tokens.OPERATION_PROGRESS_MARKER_SIZE)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
        self.setAccessibleName(state)

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(tokens.OPERATION_PROGRESS_MARKER_SIZE, tokens.OPERATION_PROGRESS_MARKER_SIZE)

    def set_state(self, state: str) -> None:
        if self.state == state:
            return
        self.state = state
        self.setAccessibleName(state)
        self.update()

    def paintEvent(self, _event) -> None:
        palette = self.palette()
        center_x = self.width() / 2
        marker_y = tokens.OPERATION_PROGRESS_MARKER_SIZE / 2
        painter = QtGui.QPainter(self)
        if not (self.first and self.last):
            pen = QtGui.QPen(palette.color(QtGui.QPalette.ColorRole.Mid), tokens.OPERATION_PROGRESS_CONNECTOR_WIDTH)
            painter.setPen(pen)
            painter.drawLine(QtCore.QPointF(center_x, marker_y if self.first else 0),
                             QtCore.QPointF(center_x, marker_y if self.last else self.height()))
        if self.state == "completed":
            fill = QtGui.QColor(colors.STATE_OK)
        elif self.state in {"current", "running"}:
            fill = QtWidgets.QApplication.palette().color(QtGui.QPalette.ColorRole.Highlight)
        elif self.state in {"failed", "cancelled"}:
            fill = QtGui.QColor(colors.STATE_BAD)
        elif self.state == "partial":
            mode = "dark" if palette.color(QtGui.QPalette.ColorRole.Window).lightness() < 128 else "light"
            fill = QtGui.QColor(colors.STATE_PARTIAL[mode])
        elif self.state == "skipped":
            fill = palette.color(QtGui.QPalette.ColorRole.Mid)
        else:
            fill = palette.color(QtGui.QPalette.ColorRole.Base)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        pen = QtGui.QPen(palette.color(QtGui.QPalette.ColorRole.Mid), tokens.BORDER_WIDTH)
        painter.setPen(pen)
        painter.setBrush(fill)
        diameter = tokens.OPERATION_PROGRESS_MARKER_SIZE - tokens.SPACE_SM
        painter.drawEllipse(QtCore.QRectF(center_x - diameter / 2, marker_y - diameter / 2, diameter, diameter))
        if self.state in {"completed", "partial", "failed", "cancelled"}:
            ink = QtGui.QColor(colors.readable_on(fill.name()))
            painter.setPen(QtGui.QPen(ink, tokens.OPERATION_PROGRESS_MARKER_STROKE))
        if self.state == "completed":
            painter.drawLine(QtCore.QPointF(center_x - tokens.SPACE_XS, marker_y),
                             QtCore.QPointF(center_x, marker_y + tokens.SPACE_XS))
            painter.drawLine(QtCore.QPointF(center_x, marker_y + tokens.SPACE_XS),
                             QtCore.QPointF(center_x + tokens.SPACE_SM, marker_y - tokens.SPACE_XS))
        elif self.state == "failed":
            painter.drawLine(QtCore.QPointF(center_x - tokens.SPACE_XS, marker_y - tokens.SPACE_XS),
                             QtCore.QPointF(center_x + tokens.SPACE_XS, marker_y + tokens.SPACE_XS))
            painter.drawLine(QtCore.QPointF(center_x + tokens.SPACE_XS, marker_y - tokens.SPACE_XS),
                             QtCore.QPointF(center_x - tokens.SPACE_XS, marker_y + tokens.SPACE_XS))
        elif self.state == "cancelled":
            painter.drawLine(QtCore.QPointF(center_x - tokens.SPACE_SM, marker_y),
                             QtCore.QPointF(center_x + tokens.SPACE_SM, marker_y))
        elif self.state == "partial":
            painter.drawLine(QtCore.QPointF(center_x, marker_y - tokens.SPACE_SM),
                             QtCore.QPointF(center_x, marker_y + tokens.SPACE_SM))


class _ProgressStepRow(QtWidgets.QWidget):
    def __init__(self, step: ProgressStep, first: bool, last: bool, parent=None):
        super().__init__(parent)
        self.step = step
        self.marker = _StepMarker(step.state, first, last, self)
        self.title = _wrapped_label(self, step.title)
        self.detail = _wrapped_label(self)
        set_variant(self.detail, "muted")
        self.progress = QtWidgets.QProgressBar(self)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(tokens.BORDER_WIDTH + tokens.SPACE_SM)
        self.body = QtWidgets.QWidget(self)
        bottom = 0 if last else tokens.OPERATION_PROGRESS_GAP
        body_layout = apply_margins(QtWidgets.QVBoxLayout(self.body), (0, 0, 0, bottom), tokens.SPACE_XS)
        body_layout.addWidget(self.title)
        body_layout.addWidget(self.detail)
        body_layout.addWidget(self.progress)
        layout = apply_margins(QtWidgets.QHBoxLayout(self), None, tokens.SPACE_SM)
        layout.addWidget(self.marker, 0)
        layout.addWidget(self.body, 1)
        self.set_step(step)

    def set_step(self, step: ProgressStep, motion_enabled: bool = True) -> None:
        self.step = step
        self.marker.set_state(step.state)
        self.title.setText(step.title)
        self.detail.setText(step.detail)
        self.detail.setVisible(bool(step.detail))
        self.title.setProperty("variant", "heading" if step.state in {"current", "running"} else "")
        self.title.style().unpolish(self.title)
        self.title.style().polish(self.title)
        has_progress = step.total is not None and step.total > 0
        self.progress.setVisible(has_progress or step.state in {"running", "current"})
        if has_progress:
            self.progress.setRange(0, step.total)
            self.progress.setValue(step.completed or 0)
        elif not motion_enabled:
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
        elif step.state in {"running", "current"}:
            self.progress.setRange(0, 0)
        self.setAccessibleName(step.title)
        accessible = [step.title, step.detail]
        if has_progress:
            accessible.append(f"{step.completed or 0} / {step.total}")
        self.setAccessibleDescription("; ".join(part for part in accessible if part))


class OperationProgressDialog(QtWidgets.QDialog):
    collapseRequested = QtCore.Signal()
    cancelRequested = QtCore.Signal()
    dismissed = QtCore.Signal()

    def __init__(self, parent, title: str, *, cancel_text: str, hide_text: str, close_text: str,
                 background_color: Callable[[], QtGui.QColor] | None = None):
        super().__init__(parent)
        self._active = True
        self._cancel_available = False
        self._collapsing = False
        self._dismissed = False
        self._steps: tuple[ProgressStep, ...] = ()
        self._rows: list[_ProgressStepRow] = []
        self._motion_enabled = True
        self._background_color = background_color
        self._screen: QtGui.QScreen | None = None
        self._fit_timer = QtCore.QTimer(self, singleShot=True)
        self._fit_timer.timeout.connect(self._fit_to_content)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowType.WindowMinimizeButtonHint)
        self.setModal(False)
        self.setAccessibleName(title)
        layout = apply_margins(QtWidgets.QVBoxLayout(self), tokens.DETAIL_MARGIN, tokens.SPACE_MD)
        layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)
        self.scroll = QtWidgets.QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QtWidgets.QWidget(self.scroll)
        self.content.installEventFilter(self)
        self.content_layout = apply_margins(QtWidgets.QVBoxLayout(self.content), None, tokens.SPACE_MD)
        self.summary = _wrapped_label(self.content)
        set_variant(self.summary, "muted")
        self.content_layout.addWidget(self.summary)
        self.rows_host = QtWidgets.QWidget(self.content)
        self.rows_layout = apply_margins(QtWidgets.QVBoxLayout(self.rows_host), None, 0)
        self.rows_layout.addStretch(1)
        self.content_layout.addWidget(self.rows_host, 1)
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll, 1)
        self.actions = QtWidgets.QHBoxLayout()
        self.actions.setSpacing(tokens.SPACE_SM)
        self.actions.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.cancel_button = QtWidgets.QPushButton(cancel_text, self)
        self.hide_button = QtWidgets.QPushButton(hide_text, self)
        self.close_button = QtWidgets.QPushButton(close_text, self)
        self.cancel_button.clicked.connect(self.cancelRequested.emit)
        self.hide_button.clicked.connect(self.collapse)
        self.close_button.clicked.connect(self.close)
        self.actions.addWidget(self.cancel_button)
        self.actions.addWidget(self.hide_button)
        self.actions.addWidget(self.close_button)
        layout.addLayout(self.actions)
        self._background = WindowBackground(self, transparent_children=(self.scroll.viewport(), self.content))
        self.set_active(True)
        self.set_cancel_available(False)
        self.set_summary("")
        self.resize(tokens.OPERATION_PROGRESS_DIALOG_WIDTH, self.minimumSizeHint().height())

    @property
    def steps(self) -> tuple[ProgressStep, ...]:
        return self._steps

    def set_steps(self, steps: tuple[ProgressStep, ...]) -> None:
        self._steps = tuple(steps)
        if len(self._rows) == len(self._steps):
            for row, step in zip(self._rows, self._steps):
                row.set_step(step, self._motion_enabled)
        else:
            for row in self._rows:
                self.rows_layout.removeWidget(row)
                row.hide()
                row.deleteLater()
            self._rows = []
            for index, step in enumerate(self._steps):
                row = _ProgressStepRow(step, index == 0, index == len(self._steps) - 1, self.rows_host)
                row.set_step(step, self._motion_enabled)
                self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
                self._rows.append(row)
        self.rows_host.setVisible(bool(self._rows))
        self._schedule_fit()

    def set_summary(self, summary: str) -> None:
        self.summary.setText(summary)
        self.summary.setVisible(bool(summary))
        self.setAccessibleDescription(summary)
        self._schedule_fit()

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.hide_button.setVisible(self._active)
        self.close_button.setVisible(not self._active)
        self.cancel_button.setVisible(self._active and self._cancel_available)
        self._schedule_fit()

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)
        for row, step in zip(self._rows, self._steps):
            row.set_step(step, self._motion_enabled)
        self._schedule_fit()

    def set_cancel_available(self, available: bool) -> None:
        self._cancel_available = bool(available)
        self.cancel_button.setVisible(self._active and self._cancel_available)
        self._schedule_fit()

    def set_background_transparency(self, transparency: int) -> None:
        self._background.apply(transparency)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        if self._background.transparency:
            color = self._background_color() if self._background_color else self.palette().window().color()
            self._background.paint(event, color)
        super().paintEvent(event)

    def _schedule_fit(self) -> None:
        if self.isVisible():
            self._fit_timer.start()

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if watched is self.content and event.type() == QtCore.QEvent.Type.LayoutRequest:
            self._schedule_fit()
        return super().eventFilter(watched, event)

    def _watch_screen(self, screen: QtGui.QScreen) -> None:
        if self._screen is not screen:
            if self._screen is not None:
                self._screen.availableGeometryChanged.disconnect(self._schedule_fit)
            self._screen = screen
            screen.availableGeometryChanged.connect(self._schedule_fit)
        self._schedule_fit()

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        handle = self.windowHandle()
        if self._screen is None and handle is not None:
            handle.screenChanged.connect(self._watch_screen)
            self._watch_screen(handle.screen())
        self._fit_to_content()
        self._schedule_fit()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._schedule_fit()

    def _fit_to_content(self) -> None:
        if not self.isVisible():
            return
        available = self.screen().availableGeometry()
        frame = self.windowHandle().frameMargins()
        layout = self.layout()
        margins = layout.contentsMargins()
        max_width = available.width() - frame.left() - frame.right()
        max_height = available.height() - frame.top() - frame.bottom()
        horizontal_margin = margins.left() + margins.right()
        buttons = [button for button in (self.cancel_button, self.hide_button, self.close_button)
                   if not button.isHidden()]
        button_widths = [button.sizeHint().width() for button in buttons]
        width = min(max(self.width(), max(button_widths, default=0) + horizontal_margin), max_width)
        content_width = max(1, width - horizontal_margin)
        horizontal_actions = sum(button_widths) + (len(buttons) - 1) * self.actions.spacing() <= content_width
        self.actions.setDirection(QtWidgets.QBoxLayout.Direction.LeftToRight if horizontal_actions
                                  else QtWidgets.QBoxLayout.Direction.TopToBottom)
        has_content = bool(self._steps) or not self.summary.isHidden()
        self.scroll.setVisible(has_content)
        fixed_height = margins.top() + margins.bottom() + self.actions.sizeHint().height()
        content_height = 0
        if has_content:
            fixed_height += layout.spacing()
            content_height = self._content_height_for_width(content_width)
            requires_scrolling = fixed_height + content_height > max_height
            if requires_scrolling:
                scrollbar_width = self.scroll.verticalScrollBar().sizeHint().width()
                content_height = self._content_height_for_width(max(1, content_width - scrollbar_width))
            self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOn if requires_scrolling
                                                  else QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.content.setMinimumHeight(content_height)
        self.resize(width, min(fixed_height + content_height, max_height))
        frame_rect = self.frameGeometry()
        x = min(max(available.left(), frame_rect.left()), available.right() - frame_rect.width() + 1)
        y = min(max(available.top(), frame_rect.top()), available.bottom() - frame_rect.height() + 1)
        displacement = QtCore.QPoint(x, y) - frame_rect.topLeft()
        if not displacement.isNull():
            self.move(self.pos() + displacement)

    def _content_height_for_width(self, width: int) -> int:
        layout = self.content_layout
        return layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.sizeHint().height()

    def collapse(self) -> None:
        if self._dismissed:
            return
        self._collapsing = True
        self.collapseRequested.emit()
        self.hide()
        self._collapsing = False

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key.Key_Escape:
            if self._active:
                self.collapse()
            else:
                self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._active:
            if not self._collapsing:
                self.collapseRequested.emit()
            event.ignore()
            self.hide()
            return
        if not self._dismissed:
            self._dismissed = True
            self.dismissed.emit()
        event.accept()

    def changeEvent(self, event: QtCore.QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.StyleChange):
            self._schedule_fit()
        elif (event.type() == QtCore.QEvent.Type.WindowStateChange and not self._dismissed
                and self.windowState() & QtCore.Qt.WindowState.WindowMinimized):
            self.collapse()
