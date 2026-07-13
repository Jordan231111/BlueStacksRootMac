from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
from typing import Iterable, Mapping, Optional, Sequence

from .errors import CommandError


def display_command(args: Sequence[object]) -> str:
    return " ".join(shlex.quote(str(arg)) for arg in args)


def run(
    args: Sequence[object],
    *,
    check: bool = True,
    timeout: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
    text: bool = True,
    capture: bool = True,
) -> subprocess.CompletedProcess:
    cmd = [str(arg) for arg in args]
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    try:
        result = subprocess.run(
            cmd,
            check=False,
            timeout=timeout,
            env=merged_env,
            text=text,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT if capture else None,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CommandError(f"could not run {display_command(cmd)}: {exc}") from exc
    if check and result.returncode != 0:
        output = (result.stdout or "").strip() if capture else ""
        suffix = f": {output}" if output else ""
        raise CommandError(
            f"command failed ({result.returncode}): {display_command(cmd)}{suffix}"
        )
    return result


def which(name: str) -> Optional[Path]:
    from shutil import which as _which

    found = _which(name)
    return Path(found).resolve() if found else None
