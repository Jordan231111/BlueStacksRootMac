"""Scoped BlueStacks process control.

Only executables inside a BlueStacks app bundle (and its adjacent multi-instance
manager bundle) are ever signalled.  This mirrors the CMD's complete shutdown
without broad process-name kills.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import signal
import time
from typing import List, Optional, Tuple

from .commands import run
from .errors import CommandError
from .models import BlueStacksLayout


def processes(layout: BlueStacksLayout) -> List[Tuple[int, str]]:
    output = run(["/bin/ps", "-axo", "pid=,command="], check=False).stdout or ""
    result = []
    app_prefix = str(layout.app / "Contents") + "/"
    app_parent = layout.app.parent.resolve()
    for line in output.splitlines():
        match = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if not match:
            continue
        pid = int(match.group(1))
        command = match.group(2)
        executable = command.split(" --", 1)[0]
        bundle_match = re.match(r"^(.+?\.app)/Contents/MacOS/", executable)
        manager_bundle = Path(bundle_match.group(1)) if bundle_match else None
        related_manager = bool(
            manager_bundle
            and manager_bundle.parent.resolve() == app_parent
            and "bluestacks" in manager_bundle.name.casefold()
            and "manager" in manager_bundle.name.casefold()
        )
        if executable.startswith(app_prefix) or related_manager:
            result.append((pid, command))
    return result


def instance_pid(layout: BlueStacksLayout, instance: str) -> Optional[int]:
    escaped = re.escape(instance)
    pattern = re.compile(rf"(?:^|\s)--instance(?:\s+|=)\"?{escaped}\"?(?=\s|$)")
    for pid, command in processes(layout):
        if command.startswith(str(layout.executable)) and pattern.search(command):
            return pid
    return None


def stop(layout: BlueStacksLayout, timeout: float = 20.0) -> None:
    targets = processes(layout)
    for pid, _ in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        remaining = processes(layout)
        if not remaining:
            return
        time.sleep(0.25)
    for pid, _ in processes(layout):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if not processes(layout):
            return
        time.sleep(0.2)
    names = ", ".join(str(pid) for pid, _ in processes(layout))
    raise CommandError(f"BlueStacks processes would not stop: {names}")


def launch(layout: BlueStacksLayout, instance: str) -> None:
    result = run(
        ["/usr/bin/open", "-na", layout.app, "--args", "--instance", instance],
        check=False,
    )
    if result.returncode != 0:
        raise CommandError(f"could not launch BlueStacks instance {instance}: {result.stdout}")
