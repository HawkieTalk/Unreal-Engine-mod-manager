from __future__ import annotations

from collections import Counter
from threading import Event

from PySide6 import QtCore, QtGui

from ...i18n import t
from ...models import OperationItem, OperationResult
from ...preset_plan import PresetPlan
from ...progress import Progress
from ..dialogs.base import show_dialog
from ..theme import tokens
from ..widgets.operation_progress import OperationProgressDialog, OperationProgressStrip, ProgressStep


class PresetProgressController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.dialog: OperationProgressDialog | None = None
        self.strip = OperationProgressStrip(window.main_status)
        window.main_status.insertPermanentWidget(0, self.strip)
        self.strip.hide()
        self.strip.restoreRequested.connect(self.restore)
        self.strip.expandedHeightChanged.connect(self._fit_status_bar)
        window.runner.progressChanged.connect(self.update_progress)
        window.motion.enabledChanged.connect(self._set_motion_enabled)
        self.strip.set_motion_enabled(window.motion.enabled)
        self.active = False
        self._transparency = 0

    def start(self, plan: PresetPlan, stop: Event) -> None:
        self.dismiss()
        self.stop = stop
        self.planned = Counter(change.action for change in plan.changes)
        self.attempted: Counter[str] = Counter()
        self.outcomes: Counter[str] = Counter()
        self.preset = ""
        self.detail = ""
        self.active = True
        self.preparing = True
        self.refresh_started = False
        self.dialog = OperationProgressDialog(
            self.window, t("preset_progress_title"), cancel_text=t("cancel"),
            hide_text=t("operation_progress_hide"), close_text=t("operation_progress_close"),
            background_color=lambda: QtGui.QColor(self.window.theme.palette.bg),
        )
        self.dialog.collapseRequested.connect(self.collapse)
        self.dialog.cancelRequested.connect(self.cancel)
        self.dialog.dismissed.connect(self.dismiss)
        self.dialog.set_motion_enabled(self.window.motion.enabled)
        self.dialog.set_active(True)
        self.dialog.set_cancel_available(True)
        self._apply_dialog_background()
        self._render()
        self.restore()

    def set_background_transparency(self, transparency: int) -> None:
        if self._transparency != transparency:
            self._transparency = transparency
            self._apply_dialog_background()

    def _apply_dialog_background(self) -> None:
        if self.dialog is not None:
            if self._transparency:
                self.window.motion.stop(self.dialog, "dialog")
                if self.dialog.windowOpacity() < 1.0:
                    self.dialog.setWindowOpacity(1.0)
            self.dialog.set_background_transparency(self._transparency)

    def collapse(self) -> None:
        if self.dialog is not None:
            self.dialog.hide()
            self.strip.show()

    def restore(self) -> None:
        if self.dialog is not None:
            self.strip.hide()
            self.dialog.setWindowState(self.dialog.windowState() & ~QtCore.Qt.WindowState.WindowMinimized)
            show_dialog(self.dialog)

    @QtCore.Slot(int)
    def _fit_status_bar(self, expanded_height: int) -> None:
        self.window.main_status.setMinimumHeight(expanded_height + tokens.SPACE_MD if expanded_height else 0)

    def dismiss(self) -> None:
        dialog, self.dialog = self.dialog, None
        self.strip.hide()
        if dialog is not None:
            dialog.hide()
            dialog.deleteLater()

    @QtCore.Slot(bool)
    def _set_motion_enabled(self, enabled: bool) -> None:
        self.strip.set_motion_enabled(enabled)
        if self.dialog is not None:
            self.dialog.set_motion_enabled(enabled)

    def cancel(self) -> None:
        if self.active and not self.refresh_started:
            self.stop.set()
            self.dialog.set_cancel_available(False)
            self._render()

    @QtCore.Slot(object)
    def update_progress(self, progress: Progress) -> None:
        if not self.active:
            return
        if progress.preset_state == "started":
            self.preset = progress.preset_name
        elif progress.stage == "preset_execution_validated":
            self.preparing = False
        elif progress.stage == "preset_install_batch":
            self.detail = t("preset_progress_batch", count=progress.total, preset=self.preset)
        elif progress.item_state == "started":
            action = progress.item_action
            key = "preset_progress_current_install" if action == "install" else "preset_progress_current_remove"
            self.detail = t(key, preset=self.preset, name=progress.name,
                            position=self.attempted[action] + 1, total=self.planned[action])
        elif progress.item_state == "finished" and progress.item_result is not None:
            self.attempted[progress.item_action] += 1
            self._count_result(progress.item_result)
            self.detail = ""
        elif progress.stage == "preset_progress_refreshing":
            self.refresh_started = True
            self.dialog.set_cancel_available(False)
            self.detail = ""
        else:
            return
        self._render()

    def _count_result(self, item: OperationItem) -> None:
        self.outcomes[item.action if item.success else "failed"] += 1
        if item.success and item.failures:
            self.outcomes["warning"] += 1

    def finish(self, result: OperationResult | None = None, *, error: str = "", refresh_error: str = "") -> None:
        if self.dialog is None:
            return
        self.active = False
        if result is not None:
            self.outcomes.clear()
            self.attempted.clear()
            for item in result.items:
                self._count_result(item)
                if item.action in ("installed", "partial", "skipped"):
                    self.attempted["install"] += 1
                elif item.action == "uninstalled":
                    self.attempted["uninstall"] += 1
        state = self._outcome_state()
        if error:
            state = "failed"
        elif result is not None and result.cancelled:
            state = "cancelled"
        elif refresh_error and state == "completed":
            state = "partial"
        self.dialog.set_active(False)
        self.dialog.set_cancel_available(False)
        self.detail = ""
        self._render(state, error, refresh_error)
        self.collapse()

    def _outcome_state(self) -> str:
        if self.outcomes["partial"] or self.outcomes["skipped"] or self.outcomes["warning"]:
            return "partial"
        if self.outcomes["failed"]:
            return "partial" if self.outcomes["installed"] or self.outcomes["uninstalled"] else "failed"
        return "completed"

    def _counts(self) -> str:
        lines = []
        if self.planned["install"]:
            lines.append(t("preset_progress_install_counts", installed=self.outcomes["installed"],
                           remaining=max(0, self.planned["install"] - self.attempted["install"])))
        if self.planned["uninstall"]:
            lines.append(t("preset_progress_removed", count=self.outcomes["uninstalled"]))
        for action in ("partial", "skipped", "failed", "warning"):
            if self.outcomes[action]:
                lines.append(t(f"preset_progress_count_{action}", count=self.outcomes[action]))
        return " · ".join(lines)

    def _step(self, title: str, state: str, detail: str = "", **progress) -> ProgressStep:
        status = t(f"operation_progress_state_{state}")
        return ProgressStep(title, state, "\n".join(filter(None, (status, detail))), **progress)

    def _render(self, state: str = "", error: str = "", refresh_error: str = "") -> None:
        total = self.planned["install"] + self.planned["uninstall"]
        processed = min(total, sum(self.attempted.values()))
        work_state = "pending" if self.preparing else "running"
        prepare_state = "running" if self.preparing else "completed"
        refresh_state = "pending"
        summary = ""
        if state:
            work_state = self._outcome_state() if refresh_error and not error else state
            prepare_state = "failed" if self.preparing and error else "completed"
            if self.refresh_started or not self.preparing or not error:
                refresh_state = "failed" if refresh_error else "completed"
            summary = t(f"operation_progress_state_{state}")
        elif self.refresh_started:
            if self.preparing:
                prepare_state = "failed"
            else:
                work_state = self._outcome_state()
            refresh_state = "running"
        elif self.stop.is_set():
            summary = t("preset_progress_stopping")
        steps = [self._step(t("preset_progress_prepare"), prepare_state, error if self.preparing else "")]
        counts = self._counts()
        if total or self.planned["missing"] or (error and not self.preparing):
            detail = "\n".join(filter(None, (self.detail, counts, error if not self.preparing else "")))
            if state == "failed" and self.preparing:
                work_state = "pending"
            steps.append(self._step(t("preset_progress_apply"), work_state, detail,
                                    completed=processed if total else None, total=total or None))
        steps.append(self._step(t("preset_progress_refresh"), refresh_state, refresh_error))
        self.dialog.set_steps(tuple(steps))
        self.dialog.set_summary(summary)
        current = next((step.title for step in reversed(steps) if step.state == "running"), steps[0].title)
        current = self.detail or current
        strip_text = "\n".join(filter(None, (summary or current, counts)))
        if state and not total:
            total = 1
            processed = int(state in ("completed", "partial"))
        self.strip.set_progress(strip_text, processed if total else None, total or None,
                                accessible_name=t("preset_progress_restore", summary=strip_text.replace("\n", ". ")))

    def shutdown(self) -> None:
        self.window.runner.progressChanged.disconnect(self.update_progress)
        self.window.motion.enabledChanged.disconnect(self._set_motion_enabled)
        self.active = False
        self.dismiss()
