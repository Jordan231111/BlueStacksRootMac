"""Launch one VM and restrict process control to that VM's runtime and disk."""

from __future__ import annotations

import os
from pathlib import Path
import re
import signal
import time
from typing import List, Optional, Tuple

from .commands import run
from .errors import CommandError
from .models import BlueStacksLayout, Instance


def processes(layout: BlueStacksLayout) -> List[Tuple[int, str]]:
    output = run(["/bin/ps", "-axww", "-o", "pid=,command="]).stdout or ""
    executables = [str(layout.executable)]
    if layout.product == "air":
        executables.append(str(layout.executable.parent / "qemu-system-aarch64"))
    result = []
    for line in output.splitlines():
        match = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if match and any(match[2] == p or match[2].startswith(p + " ") for p in executables):
            result.append((int(match[1]), match[2]))
    return result


def _owns_disk(pid: int, instance: Instance) -> bool:
    result = run(["/usr/sbin/lsof", "-nP", "-a", "-p", pid, "-Fp",
                  instance.data_image], check=False, timeout=10)
    return f"p{pid}" in (result.stdout or "").splitlines()


def _matches(layout: BlueStacksLayout, pid: int, command: str, instance: Instance) -> bool:
    flag = "--vm" if layout.product == "desktop" else "--instance"
    match = re.search(rf'(?:^|\s){flag}(?:\s+|=)"?([^"\s]+)"?(?=\s|$)', command)
    if match:
        return match[1] == instance.name
    return _owns_disk(pid, instance)


def instance_pids(layout: BlueStacksLayout, instance: Instance) -> List[int]:
    return [pid for pid, command in processes(layout)
            if _matches(layout, pid, command, instance) and _owns_disk(pid, instance)]


def instance_pid(layout: BlueStacksLayout, instance: Instance) -> Optional[int]:
    return next(iter(instance_pids(layout, instance)), None)


def stop(layout: BlueStacksLayout, instance: Optional[Instance] = None,
         timeout: float = 25.0, *, exclusive: bool = True) -> None:
    def selected() -> List[Tuple[int, str]]:
        players = processes(layout)
        if exclusive or instance is None:
            return players
        return [(pid, cmd) for pid, cmd in players if _matches(layout, pid, cmd, instance)]

    running = selected()
    if not running:
        return
    if not instance or any(not _matches(layout, pid, command, instance)
                           for pid, command in running):
        raise CommandError(f"Close the other {layout.title} windows and retry. No other VM was stopped.")
    # Ask the player to shut down its own VM. Never kill a manager, updater,
    # unrelated VM, or a process that reused the original PID.
    disk_owners = {pid for pid, _ in running if _owns_disk(pid, instance)}
    for pid, command in running:
        if command.startswith(str(layout.executable)) and (pid, command) in processes(layout):
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    start = time.monotonic()
    while time.monotonic() < start + timeout:
        remaining = selected()
        if not remaining:
            return
        # Desktop sometimes leaves an inert renderer after its VM has shut
        # down. Only reap our original player after it released every disk.
        if layout.product == "desktop" and time.monotonic() - start > 8:
            for pid, command in remaining:
                if pid not in disk_owners or (pid, command) not in running:
                    continue
                files = run(["/usr/sbin/lsof", "-nP", "-p", pid, "-Fn"], check=False, timeout=5)
                if (files.returncode == 0 and f"p{pid}" in files.stdout.splitlines()
                        and ".qcow2" not in files.stdout and (pid, command) in processes(layout)):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        time.sleep(0.3)
    # Some Air players hang during shutdown. Preserve Air's last resort only
    # for a confirmed original player that still owns this exact instance disk.
    if layout.product == "air":
        for pid, command in selected():
            if (pid in disk_owners and (pid, command) in running
                    and _owns_disk(pid, instance) and (pid, command) in processes(layout)):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        for _ in range(20):
            if not selected():
                return
            time.sleep(0.25)
    raise CommandError(f"Close {layout.title} normally before continuing.")


def launch(layout: BlueStacksLayout, instance: str) -> None:
    if layout.product == "desktop":
        # Use Hub's per-user player directory even when the bundled engine has
        # a private extraction directory and no inherited TMPDIR.
        temp = run(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], timeout=5).stdout.strip()
        runtime = Path(temp) / "bst-run"
        if (not runtime.is_absolute() or runtime.is_symlink() or
                (runtime.exists() and (not runtime.is_dir() or runtime.stat().st_uid != os.getuid()))):
            raise CommandError("Cannot identify the current user's Desktop runtime directory.")
        args = ["--player", "--guest", f"--runtime-dir={runtime}", "--present=embed", f"--vm={instance}"]
    else:
        args = ["--instance", instance]
    result = run(["/usr/bin/open", "-na", layout.app, "--args", *args],
                 check=False, timeout=30)
    if result.returncode != 0:
        raise CommandError(f"Could not launch {layout.title} instance {instance}: {result.stdout}")
