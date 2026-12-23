"""Smart-home control through the user's own Apple Shortcuts.

Jarvis runs only shortcuts the user put in the "Jarvis" folder of the
Shortcuts app (for example "TV On", "TV Off", built from Home actions), with
`shortcuts run`, so nothing is clicked and no other shortcut can be run.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time

FOLDER = "Jarvis"
_cache: tuple[float, list[str]] = (0.0, [])


def jarvis_shortcuts(max_age: float = 30.0) -> list[str]:
    """Names of the shortcuts in the Jarvis folder ([] off macOS or if none)."""
    global _cache
    if sys.platform != "darwin" or not shutil.which("shortcuts"):
        return []
    now = time.monotonic()
    if _cache[1] and now - _cache[0] < max_age:
        return _cache[1]
    try:
        # A folder name that does not exist lists every shortcut, so check
        # the folder is there first.
        folders = subprocess.run(["shortcuts", "list", "--folders"], capture_output=True, text=True, timeout=5).stdout
        # Matched ignoring case ("jarvis" works), then listed by its exact
        # name: the folder filter itself is case-sensitive.
        real = next((f.strip() for f in folders.splitlines() if f.strip().casefold() == FOLDER.casefold()), None)
        if real is None:
            _cache = (now, [])
            return []
        out = subprocess.run(
            ["shortcuts", "list", "--folder-name", real], capture_output=True, text=True, timeout=5
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return _cache[1]
    names = [ln.strip() for ln in out.splitlines() if ln.strip()]
    _cache = (now, names)
    return names


def find(name: str, names: list[str] | None = None) -> str | None:
    """The Jarvis shortcut called `name` (case and spacing ignored), else None."""
    want = " ".join(name.split()).casefold()
    for n in jarvis_shortcuts() if names is None else names:
        if " ".join(n.split()).casefold() == want:
            return n
    return None


async def run(name: str, dry_run: bool = False) -> str | None:
    """Run a Jarvis shortcut; returns an error, or None when it ran."""
    real = find(name)
    if real is None:
        return f'no shortcut "{name}" in the Shortcuts app\'s {FOLDER} folder'
    if dry_run:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "shortcuts",
            "run",
            real,
            # With a pipe for stdin `shortcuts run` waits to read the
            # shortcut's input from it, so give it an empty one.
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        return f'shortcut "{real}" could not start'
    try:
        async with asyncio.timeout(30):
            _, err = await proc.communicate()
    except TimeoutError:
        proc.kill()
        return f'shortcut "{real}" did not finish in 30 seconds'
    if proc.returncode:
        return f'shortcut "{real}" failed: {err.decode(errors="replace").strip()[:200]}'
    return None


def prompt_line(names: list[str] | None = None) -> str:
    """The planner's line for `home`, or "" when the folder is empty."""
    names = jarvis_shortcuts() if names is None else names
    if not names:
        return ""
    listed = ", ".join(f'"{n}"' for n in names)
    return (
        f'home "NAME" runs one of the user\'s smart-home shortcuts (TV, lights, plugs) at once, '
        f"with no clicking: {listed}. For a request to switch a device on or off, change its volume "
        "or input, use home with the matching name instead of opening the Home app, then done.\n"
    )
