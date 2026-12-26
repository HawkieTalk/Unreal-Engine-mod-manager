from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
WORKFLOW = Path(".github/workflows/build.yml")
REPOSITORY = "get-it-simple/mod-manager-local"
ARCHIVE_BACKEND = Path("assets/7zip")
CACHED_BACKEND_FILES = ("7z.exe", "7z.dll")


def git(project: Path, *arguments: str) -> list[str]:
    return ["git", "--no-optional-locks", "-C", str(project), *arguments]


def describe_local_tag(project: Path, tag: str) -> None:
    head = subprocess.check_output(git(project, "rev-parse", "--verify", "HEAD"), encoding="utf-8").strip()
    print(f"Candidate tag {tag} (current HEAD {head})", flush=True)
    ref = f"refs/tags/{tag}"
    result = subprocess.run(git(project, "show-ref", "--verify", "--quiet", ref))
    if result.returncode == 1:
        print(f"Local tag {tag} is available.", flush=True)
        return
    result.check_returncode()
    target = subprocess.check_output(git(project, "rev-parse", "--verify", f"{ref}^{{commit}}"), encoding="utf-8")
    if target.strip() != head:
        raise ValueError(f"Local tag {tag} already targets {target.strip()}. Use a new APP_VERSION for this commit.")
    print(f"Local tag {tag} already targets HEAD. The tag identifies committed files.", flush=True)


def describe_workflow(workflow: str) -> None:
    branch_only_triggers = (
        r"^on:\n"
        r"  workflow_dispatch:\n"
        r"  push:\n"
        r"    branches:\n"
        r"      - main\n"
        r"    paths:\n"
        r"(?:      - [^\n]+\n)+"
        r"(?=\n\w)"
    )
    if re.search(branch_only_triggers, workflow, re.MULTILINE):
        print("GitHub Actions Build runs on matching pushes to main and supports manual dispatch. "
              "Tag pushes do not trigger this workflow.", flush=True)
        return
    print(f"Inspect {WORKFLOW} to confirm tag-push and manual dispatch triggers.", flush=True)


def copy_source(project: Path, snapshot: Path) -> None:
    tracked = subprocess.check_output(git(project, "ls-files", "--cached", "--deduplicate", "-z"), encoding="utf-8")
    for filename in tracked.split("\0"):
        if not filename:
            continue
        relative = Path(filename)
        source = project / relative
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"Snapshot requires a regular working-tree file at {relative}.")
        target = snapshot / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for filename in CACHED_BACKEND_FILES:
        relative = ARCHIVE_BACKEND / filename
        source = project / relative
        if source.is_file() and source.resolve() == source:
            shutil.copyfile(source, snapshot / relative)


def run_stage(label: str, command: list[str], snapshot: Path, environment: dict[str, str]) -> None:
    print(f"\n{label}", flush=True)
    subprocess.run(command, cwd=snapshot, env=environment, stdin=subprocess.DEVNULL, check=True)


def release_wix(snapshot: Path, workflow: str, environment: dict[str, str]) -> str:
    match = re.search(r"^\s*run: dotnet tool install wix --tool-path build/tools --version ([\d.]+)\s*$", workflow, re.MULTILINE)
    if match is None:
        raise ValueError(f"Cannot find the pinned WiX tool version in {WORKFLOW}.")
    version = match[1]
    path_wix = shutil.which("wix.exe")
    candidates = [PROJECT / "build" / "tools" / "wix.exe"]
    if path_wix:
        candidates.append(Path(path_wix))
    for executable in candidates:
        if executable.is_file():
            result = subprocess.run(
                [str(executable), "--version"], cwd=snapshot, env=environment, capture_output=True, encoding="utf-8",
            )
            if result.returncode == 0 and result.stdout.strip().partition("+")[0] == version:
                print(f"Using WiX {version} at {executable}", flush=True)
                return str(executable)
    destination = snapshot / "build" / "tools"
    run_stage(
        f"Prepare WiX {version} for this run",
        ["dotnet", "tool", "install", "wix", "--tool-path", str(destination), "--version", version],
        snapshot,
        environment,
    )
    return str(destination / "wix.exe")


def check_release() -> None:
    from app_paths import APP_VERSION
    from tools.release import PORTABLE_EXE, RELEASE_DIR, archive_name, installer_name, msi_version, release_download_url

    msi_version(APP_VERSION)
    tag = f"v{APP_VERSION}"
    describe_local_tag(PROJECT, tag)
    print("The snapshot uses current Git-tracked working-tree files, including uncommitted edits.", flush=True)

    release_checks = PROJECT / "dist" / "release-check" / APP_VERSION
    if release_checks.resolve() != release_checks:
        raise ValueError(f"Expected a regular release-check directory under {PROJECT}.")
    release_checks.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=release_checks))
    print(f"Local release artifacts and working files: {run}", flush=True)
    snapshot = run / "source"
    copy_source(PROJECT, snapshot)
    workflow = (snapshot / WORKFLOW).read_text(encoding="utf-8")
    describe_workflow(workflow)

    temporary = run / "temp"
    temporary.mkdir()
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTEST_ADDOPTS", None)
    environment.update({
        "TEMP": str(temporary),
        "TMP": str(temporary),
        "PYINSTALLER_CONFIG_DIR": str(run / "pyinstaller"),
        "DOTNET_CLI_HOME": str(run / "dotnet"),
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_GENERATE_ASPNET_CERTIFICATE": "false",
        "DOTNET_NOLOGO": "1",
        "NUGET_PACKAGES": str(run / "nuget" / "packages"),
        "NUGET_HTTP_CACHE_PATH": str(run / "nuget" / "http-cache"),
    })
    python = [sys.executable, "-u"]
    build = [*python, "build-gui-exe.py"]
    release = [*python, "-m", "tools.release"]
    run_stage("Prepare and verify the pinned archive backend", [*build, "--prepare-only"], snapshot, environment)
    test_report = run / "pytest.xml"
    run_stage(
        f"Run the complete configured pytest suite (report: {test_report})",
        [*python, "-m", "pytest", "--junitxml", str(test_report)],
        snapshot,
        environment,
    )
    run_stage("Build the onedir executable", [*build, "--exe", "--onedir"], snapshot, environment)
    run_stage(
        "Build the onefile executable", [*build, "--exe", "--onefile", "--no-clean-before"], snapshot, environment,
    )
    run_stage(
        "Smoke-test both portable executables",
        ["pwsh", "-NoProfile", "-NonInteractive", "-File", "tools/smoke_release.ps1", "-Version", APP_VERSION],
        snapshot,
        environment,
    )

    wix = release_wix(snapshot, workflow, environment)
    build_msi = [*release, "build-msi", "--wix", wix]
    run_stage("Build and verify the release MSI", build_msi, snapshot, environment)
    fixture = snapshot / "build" / "upgrade-fixture"
    run_stage(
        "Build and verify the older MSI upgrade fixture",
        [*build_msi, "--upgrade-fixture", "--output", str(fixture)],
        snapshot,
        environment,
    )

    release_dir = snapshot / RELEASE_DIR.relative_to(PROJECT)
    portable = snapshot / PORTABLE_EXE.relative_to(PROJECT)
    shutil.copyfile(portable, release_dir / f"{portable.stem}-{tag}{portable.suffix}")
    installer = release_dir / installer_name(APP_VERSION)
    url = release_download_url(REPOSITORY, tag, installer.name)
    manifests = snapshot / "dist" / "winget"
    run_stage(
        "Generate and validate the WinGet submission bundle",
        [*release, "winget", "--msi", str(installer), "--installer-url", url, "--output", str(manifests), "--validate"],
        snapshot,
        environment,
    )
    print(f"\nLocal release checks passed for {tag}.", flush=True)
    print(f"Release binaries: {release_dir}\nUpgrade fixture: {fixture}\nWinGet: {manifests / archive_name(APP_VERSION)}")
    print(f"Prospective download URL: {url}")


def main() -> int:
    if sys.argv[1:] or os.name != "nt" or Path.cwd().resolve() != PROJECT:
        print("Run scripts/check_tag_release.py from the project root on Windows with the project venv and no arguments.")
        return 2
    try:
        check_release()
    except subprocess.CalledProcessError as exc:
        print(f"Release check stopped with exit code {exc.returncode}: {exc.cmd}", file=sys.stderr)
        return exc.returncode
    except (OSError, ValueError) as exc:
        print(f"Release check stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(PROJECT))
    raise SystemExit(main())
