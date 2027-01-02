from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ..theme import tokens
from .style_utils import apply_margins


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
