from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_tag_release import copy_source, describe_workflow, git, run_stage


def test_release_snapshot_uses_tracked_working_tree_and_cached_backend(tmp_path: Path) -> None:
    project = tmp_path / "project"
    snapshot = project / "dist" / "release-check" / "run" / "source"
    backend = project / "assets" / "7zip"
    backend.mkdir(parents=True)
    subprocess.run(git(project, "init", "--quiet", "--template="), check=True)
    source = project / "file with spaces.py"
    source.write_text("staged", encoding="utf-8")
    (backend / "manifest.json").write_text("{}", encoding="utf-8")
    subprocess.run(git(project, "add", source.name, "assets/7zip/manifest.json"), check=True)
    source.write_text("working tree", encoding="utf-8")
    (backend / "7z.exe").write_bytes(b"cached executable")
    (backend / "7z.dll").write_bytes(b"cached library")
    (backend / "unexpected.exe").write_bytes(b"unrelated executable")
    (project / "config.json").write_text("local settings", encoding="utf-8")
    snapshot.parent.mkdir(parents=True)
    (snapshot.parent / "existing-output").write_bytes(b"older build")

    copy_source(project, snapshot)

    assert (snapshot / source.name).read_text(encoding="utf-8") == "working tree"
    assert sorted(path.relative_to(snapshot).as_posix() for path in snapshot.rglob("*") if path.is_file()) == [
        "assets/7zip/7z.dll",
        "assets/7zip/7z.exe",
        "assets/7zip/manifest.json",
        source.name,
    ]
    assert (snapshot / "assets" / "7zip" / "7z.exe").read_bytes() == b"cached executable"
    assert (snapshot.parent / "existing-output").read_bytes() == b"older build"


def test_release_stage_propagates_command_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(subprocess.CalledProcessError) as caught:
        run_stage(
            "Verify release asset", [sys.executable, "-m", "unavailable_release_check_module"], tmp_path, os.environ.copy(),
        )

    assert caught.value.returncode == 1
    assert "Verify release asset" in capsys.readouterr().out


def test_release_workflow_reports_branch_only_push_and_defers_other_triggers(capsys: pytest.CaptureFixture[str]) -> None:
    workflow = (
        "name: Build\n\non:\n  workflow_dispatch:\n  push:\n    branches:\n      - main\n"
        '    paths:\n      - "**.py"\n\npermissions:\n  contents: read\n'
    )

    describe_workflow(workflow)
    branch_only_output = capsys.readouterr().out
    assert "manual dispatch" in branch_only_output
    assert "Tag pushes do not trigger" in branch_only_output

    describe_workflow(workflow.replace("    branches:", "    tags:"))
    assert "Inspect .github" in capsys.readouterr().out
