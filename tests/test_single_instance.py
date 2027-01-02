from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

import pytest

from tests.qt_support import qt_app, qt_available


pytestmark = pytest.mark.skipif(not qt_available(), reason="PySide6 is unavailable")
_ROOT = Path(__file__).resolve().parents[1]


def _wait_for(path: Path, timeout: float = 12) -> None:
    deadline = monotonic() + timeout
    while not path.exists():
        if monotonic() >= deadline:
            raise AssertionError(f"Timed out waiting for {path.name}")
        sleep(0.01)


def _launch(stack: ExitStack, application_id: str, directory: Path, name: str, mode: str) -> subprocess.Popen:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    env.pop("QT_SCALE_FACTOR", None)
    process = subprocess.Popen(
        [sys.executable, "-m", "tests.test_single_instance", application_id, str(directory), name, mode],
        cwd=_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )

    def reap() -> None:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    stack.callback(reap)
    return process


def _probe(application_id: str, directory: Path, name: str, mode: str) -> int:
    from PySide6 import QtCore, QtWidgets

    from mod_manager import storage, ui
    from mod_manager.ui import app, single_instance

    def load_configuration():
        assert QtWidgets.QApplication.instance() is None
        directory.joinpath(f"{name}.config").touch()
        _wait_for(directory / "startup")
        return {"ui_scale_percent": 150}

    class ProbeWindow(QtWidgets.QWidget):
        def __init__(self):
            super().__init__()
            self.trash = self
            self.modal = QtWidgets.QWidget(self, QtCore.Qt.WindowType.Dialog)

        def cleanup(self):
            assert os.environ.get("QT_SCALE_FACTOR") == "1.5"
            if mode != "normal":
                self.showMaximized()
            self.showMinimized()
            if mode == "modal":
                self.modal.show()
                patch_modal = patch.object(QtWidgets.QApplication, "activeModalWidget", return_value=self.modal)
                patch_modal.start()
                QtWidgets.QApplication.instance().aboutToQuit.connect(patch_modal.stop)
                self.modal.activateWindow = lambda: record("modal", self)
            timer = QtCore.QTimer(self)
            timer.timeout.connect(self._check_stop)
            timer.start(20)
            directory.joinpath(f"{name}.ready").touch()

        def _check_stop(self):
            if directory.joinpath(f"{name}.stop").exists():
                QtWidgets.QApplication.quit()

        def activateWindow(self):
            record("main", self)
            super().activateWindow()

    def record(target: str, window):
        state = "minimized" if window.isMinimized() else "maximized" if window.isMaximized() else "normal"
        directory.joinpath(f"{name}.activation").write_text(f"{target}:{state}", encoding="utf-8")

    directory.joinpath(f"{name}.launched").touch()
    _wait_for(directory / "launch")
    with (
        patch.object(single_instance, "SingleInstance", lambda: instance_type(application_id)),
        patch.object(app, "ModManagerGui", ProbeWindow),
        patch.object(storage, "load_config", load_configuration),
        patch.object(app.prompts, "show_error", side_effect=AssertionError("unexpected startup error")),
    ):
        return ui.run_gui()


@pytest.mark.parametrize(("mode", "expected"), [("normal", "main:normal"), ("modal", "modal:maximized")])
def test_simultaneous_gui_launch_activates_one_window_and_preserves_cli(tmp_path, mode, expected):
    application_id = f"mod-manager-test-{uuid4().hex}"
    with ExitStack() as stack:
        processes = {name: _launch(stack, application_id, tmp_path, name, mode) for name in ("first", "second")}
        for name in processes:
            _wait_for(tmp_path / f"{name}.launched")
        (tmp_path / "launch").touch()
        deadline = monotonic() + 5
        configs = []
        while not configs and monotonic() < deadline:
            configs = list(tmp_path.glob("*.config"))
            sleep(0.01)
        assert len(configs) == 1
        (tmp_path / "startup").touch()
        primary, = (path.stem for path in configs)
        secondary, = (name for name in processes if name != primary)
        stdout, stderr = processes[secondary].communicate(timeout=10)
        assert processes[secondary].returncode == 0, (stdout, stderr)
        assert list(tmp_path.glob("*.config")) == configs
        _wait_for(tmp_path / f"{primary}.activation")
        assert (tmp_path / f"{primary}.activation").read_text(encoding="utf-8") == expected
        assert processes[primary].poll() is None
        cli = subprocess.run(
            [sys.executable, str(_ROOT / "mod-manager.py"), "--help"],
            cwd=tmp_path, capture_output=True, text=True, timeout=10, check=True,
        )
        assert "usage:" in cli.stdout
        if mode == "normal":
            (tmp_path / f"{primary}.stop").touch()
            stdout, stderr = processes[primary].communicate(timeout=5)
            assert processes[primary].returncode == 0, (stdout, stderr)
        else:
            processes[primary].kill()
            processes[primary].communicate(timeout=5)
        restarted = _launch(stack, application_id, tmp_path, "restarted", "normal")
        _wait_for(tmp_path / "restarted.ready")
        (tmp_path / "restarted.stop").touch()
        stdout, stderr = restarted.communicate(timeout=5)
        assert restarted.returncode == 0, (stdout, stderr)


def test_startup_failure_shows_error_before_reading_settings(monkeypatch):
    from mod_manager import storage, ui
    from mod_manager.ui import single_instance
    from mod_manager.ui.dialogs import prompts

    app = qt_app()
    messages = []

    def blocked_instance():
        raise PermissionError("Application lock is inaccessible")

    def unexpected_config():
        raise AssertionError("settings requested without the application lock")

    monkeypatch.setattr(single_instance, "SingleInstance", blocked_instance)
    monkeypatch.setattr(storage, "load_config", unexpected_config)
    monkeypatch.setattr(prompts, "show_error", lambda _parent, title, message: messages.append((title, message)))
    assert ui.run_gui() == 1
    assert messages == [("Mod Manager could not start", "Mod Manager could not open a window. Application lock is inaccessible")]
    assert app is not None


if __name__ == "__main__":
    from mod_manager.ui.single_instance import SingleInstance as instance_type

    identity, work_directory, launch_name, window_mode = sys.argv[1:]
    raise SystemExit(_probe(identity, Path(work_directory), launch_name, window_mode))
