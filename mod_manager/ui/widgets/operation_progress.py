from __future__ import annotations

from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

from ..theme import colors, tokens
from .style_utils import apply_margins, set_variant


_STEP_STATES = {"pending", "running", "current", "completed", "partial", "failed", "cancelled", "skipped"}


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
        self.title = QtWidgets.QLabel(step.title, self)
        self.title.setWordWrap(True)
        self.title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.detail = QtWidgets.QLabel(self)
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(QtCore.Qt.TextFormat.PlainText)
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

    def __init__(self, parent, title: str, *, cancel_text: str, hide_text: str, close_text: str):
        super().__init__(parent)
        self._active = True
        self._cancel_available = False
        self._collapsing = False
        self._dismissed = False
        self._steps: tuple[ProgressStep, ...] = ()
        self._rows: list[_ProgressStepRow] = []
        self._motion_enabled = True
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowType.WindowMinimizeButtonHint)
        self.resize(*tokens.OPERATION_PROGRESS_DIALOG_SIZE)
        self.setModal(False)
        self.setAccessibleName(title)
        layout = apply_margins(QtWidgets.QVBoxLayout(self), tokens.DETAIL_MARGIN, tokens.SPACE_MD)
        self.summary = QtWidgets.QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        set_variant(self.summary, "muted")
        layout.addWidget(self.summary)
        self.scroll = QtWidgets.QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.rows_host = QtWidgets.QWidget(self.scroll)
        self.rows_layout = apply_margins(QtWidgets.QVBoxLayout(self.rows_host), None, 0)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(self.rows_host)
        layout.addWidget(self.scroll, 1)
        self.actions = QtWidgets.QHBoxLayout()
        self.actions.setSpacing(tokens.SPACE_SM)
        self.actions.addStretch(1)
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
        self.set_active(True)
        self.set_cancel_available(False)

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
                row.deleteLater()
            self._rows = []
            for index, step in enumerate(self._steps):
                row = _ProgressStepRow(step, index == 0, index == len(self._steps) - 1, self.rows_host)
                row.set_step(step, self._motion_enabled)
                self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
                self._rows.append(row)
        self.rows_host.adjustSize()

    def set_summary(self, summary: str) -> None:
        self.summary.setText(summary)
        self.summary.setVisible(bool(summary))
        self.setAccessibleDescription(summary)

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.hide_button.setVisible(self._active)
        self.close_button.setVisible(not self._active)
        self.cancel_button.setVisible(self._active and self._cancel_available)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)
        for row, step in zip(self._rows, self._steps):
            row.set_step(step, self._motion_enabled)

    def set_cancel_available(self, available: bool) -> None:
        self._cancel_available = bool(available)
        self.cancel_button.setVisible(self._active and self._cancel_available)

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
        if (event.type() == QtCore.QEvent.Type.WindowStateChange and not self._dismissed
                and self.windowState() & QtCore.Qt.WindowState.WindowMinimized):
            self.collapse()


class OperationProgressStrip(QtWidgets.QPushButton):
    restoreRequested = QtCore.Signal()
    expandedHeightChanged = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._summary = ""
        self._total: int | None = None
        self._hovered = False
        self._motion_enabled = True
        self.setCheckable(False)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setMinimumWidth(tokens.OPERATION_PROGRESS_STRIP_WIDTH)
        self.setFixedHeight(tokens.OPERATION_PROGRESS_STRIP_HEIGHT)
        self.setAccessibleDescription("")
        layout = apply_margins(QtWidgets.QVBoxLayout(self), (tokens.SPACE_SM, tokens.SPACE_MD,
                                                               tokens.SPACE_SM, tokens.SPACE_MD), tokens.SPACE_XS)
        self.label = QtWidgets.QLabel(self)
        self.label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self.label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.label.setVisible(False)
        self.bar = QtWidgets.QProgressBar(self)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(tokens.BORDER_WIDTH + tokens.SPACE_SM)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        self.clicked.connect(self.restoreRequested.emit)

    def set_progress(self, summary: str, completed: int | None = None, total: int | None = None,
                     *, accessible_name: str = "") -> None:
        self._summary = summary
        self._total = total
        self._sync_details()
        self.setAccessibleName(accessible_name or summary.replace("\n", ". "))
        description = summary.replace("\n", ". ")
        if completed is not None and total is not None:
            description = f"{description}; {completed} / {total}"
        self.setAccessibleDescription(description)
        if total is not None and total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(max(0, min(completed or 0, total)))
        elif self._motion_enabled:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1)
            self.bar.setValue(0)

    def set_motion_enabled(self, enabled: bool) -> None:
        self._motion_enabled = bool(enabled)
        if self._total is None or self._total <= 0:
            self.bar.setRange(0, 0 if self._motion_enabled else 1)
            if not self._motion_enabled:
                self.bar.setValue(0)

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(tokens.OPERATION_PROGRESS_STRIP_WIDTH, self.minimumHeight())

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() in {QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter} and not event.isAutoRepeat():
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event: QtCore.QEvent) -> None:
        super().enterEvent(event)
        self._hovered = True
        self._sync_details()

    def leaveEvent(self, event: QtCore.QEvent) -> None:
        super().leaveEvent(event)
        self._hovered = False
        self._sync_details()

    def focusInEvent(self, event: QtGui.QFocusEvent) -> None:
        super().focusInEvent(event)
        self._sync_details()

    def focusOutEvent(self, event: QtGui.QFocusEvent) -> None:
        super().focusOutEvent(event)
        self._sync_details()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:
        super().hideEvent(event)
        self._hovered = False
        self._sync_details()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._sync_details()

    def _sync_details(self) -> None:
        expanded = self.isVisible() and bool(self._summary) and (self._hovered or self.hasFocus())
        height = tokens.OPERATION_PROGRESS_STRIP_HEIGHT
        if expanded:
            metrics = self.label.fontMetrics()
            margins = self.layout().contentsMargins()
            width = self.width() - margins.left() - margins.right()
            lines = [metrics.elidedText(line, QtCore.Qt.TextElideMode.ElideMiddle, width)
                     for line in self._summary.splitlines()]
            self.label.setText("\n".join(lines))
            height += self.label.sizeHint().height()
        self.label.setVisible(expanded)
        if self.minimumHeight() != height:
            self.setFixedHeight(height)
            self.updateGeometry()
            self.expandedHeightChanged.emit(height if expanded else 0)
