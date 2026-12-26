from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
from typing import List, Tuple

from .i18n import t
from .platform_utils import is_junction


def supports_batch_link_path(path: Path) -> bool:
    value = os.path.abspath(path)
    utf16_length = len(value.encode("utf-16-le", errors="surrogatepass")) // 2
    return (
        utf16_length <= 240
        and not value.startswith("\\\\")
        and not any(ord(character) < 32 for character in value)
    )


def _batch_script(items: List[Tuple[Path, Path, bool]]) -> tuple[str, dict[str, str]]:
    lines = ["@echo off"]
    environment = {}
    for index, (source, destination, is_dir) in enumerate(items):
        source_name = f"MM_SRC_{index}"
        destination_name = f"MM_DST_{index}"
        environment[source_name] = os.path.abspath(source)
        environment[destination_name] = os.path.abspath(destination)
        option = " /J" if is_dir else ""
        lines.extend((
            f'echo MM_BEGIN_{index}',
            f'mklink{option} "!{destination_name}!" "!{source_name}!" 2>&1',
            f'if errorlevel 1 (echo MM_STATUS_{index}=1) else (echo MM_STATUS_{index}=0)',
        ))
    return "\r\n".join(lines) + "\r\n", environment


def mklink_batch(items: List[Tuple[Path, Path, bool]]) -> List[Tuple[bool, str]]:
    if not items:
        return []
    script, link_environment = _batch_script(items)
    try:
        with tempfile.TemporaryDirectory(prefix="mm-link-") as temporary_directory:
            batch_path = Path(temporary_directory) / "link.bat"
            batch_path.write_text(script, encoding="ascii", newline="")
            environment = {key: value for key, value in os.environ.items() if key.casefold() != "errorlevel"}
            environment.update(link_environment)
            command = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
            process = subprocess.run(
                [str(command), "/d", "/q", "/v:on", "/c", "link.bat"],
                cwd=temporary_directory,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
    except (OSError, KeyError) as error:
        message = str(error)
        return [(False, message) for _item in items]

    statuses = {}
    diagnostics = {}
    active = None
    for line in process.stdout.splitlines():
        if line.startswith("MM_BEGIN_"):
            try:
                active = int(line.removeprefix("MM_BEGIN_"))
                diagnostics[active] = []
            except ValueError:
                active = None
            continue
        name, separator, value = line.partition("=")
        if separator and name.startswith("MM_STATUS_"):
            try:
                status_index = int(name.removeprefix("MM_STATUS_"))
                statuses[status_index] = int(value)
                active = None
            except ValueError:
                continue
        elif active is not None:
            diagnostics[active].append(line)
    results = []
    for batch_index, (source, destination, _is_dir) in enumerate(items):
        status = statuses.get(batch_index)
        try:
            actual_target = destination.resolve(strict=True)
            expected_target = source.resolve(strict=True)
            expected_kind = is_junction(destination) if _is_dir else destination.is_symlink()
            valid = status == 0 and expected_kind and actual_target == expected_target
        except OSError:
            valid = False
        message = "\n".join(diagnostics.get(batch_index, [])) or process.stderr.strip() or t("mklink_error")
        results.append((valid, "OK" if valid else message))
    return results
