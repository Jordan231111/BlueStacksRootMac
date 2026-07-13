"""Persistent backup/state store and narrowly scoped privileged replacement."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Dict, Iterator, Optional

from .commands import run
from .errors import CommandError, ValidationError


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class StateStore:
    def __init__(self, root: Optional[Path] = None):
        self.root = (
            root.expanduser().resolve()
            if root
            else Path.home() / "Library" / "Application Support" / "BlueStacksRootMac"
        )
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.path = self.root / "state.json"
        self.lock_path = self.root / "operation.lock"

    @staticmethod
    def _atomic_bytes(path: Path, contents: bytes, mode: int = 0o600) -> None:
        fd, name = tempfile.mkstemp(prefix=f".{path.name}-", dir=str(path.parent))
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(contents)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @contextmanager
    def lock(self) -> Iterator[None]:
        with self.lock_path.open("a+") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def load(self) -> Dict:
        if not self.path.exists():
            return {"schema": 1, "instances": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(f"state file is damaged: {self.path}") from exc
        if data.get("schema") != 1 or not isinstance(data.get("instances"), dict):
            raise ValidationError(f"unsupported state file schema: {self.path}")
        return data

    def save(self, data: Dict) -> None:
        fd, name = tempfile.mkstemp(prefix=".state-", dir=str(self.root))
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def backup_bytes(self, contents: bytes, suffix: str = ".img") -> Path:
        digest = hashlib.sha256(contents).hexdigest()
        directory = self.root / "backups"
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        path = directory / f"{digest}{suffix}"
        if path.exists():
            if file_sha256(path) != digest:
                raise ValidationError(f"backup hash mismatch: {path}")
        else:
            self._atomic_bytes(path, contents)
        return path

    def stage_bytes(self, contents: bytes, name: str) -> Path:
        if not name or Path(name).name != name:
            raise ValidationError(f"unsafe staging file name: {name!r}")
        directory = self.root / "staging"
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        path = directory / name
        self._atomic_bytes(path, contents)
        return path


def ensure_sudo(log=print) -> None:
    if run(["/usr/bin/sudo", "-n", "true"], check=False, timeout=5).returncode == 0:
        return
    log("[*] Administrator authorization is required only to replace BlueStacks' initramfs.")
    # In a normal .command/Terminal run this inherits the user's TTY and sudo displays its own prompt.
    result = run(["/usr/bin/sudo", "-v"], check=False, timeout=180, capture=False)
    if result.returncode != 0:
        raise CommandError("administrator authorization was not granted")


def privileged_replace(source: Path, destination: Path, expected_sha256: str, log=print) -> None:
    source = source.resolve()
    destination = destination.resolve()
    if not source.is_file() or file_sha256(source) != expected_sha256:
        raise ValidationError(f"staged replacement failed its SHA-256 check: {source}")
    before = destination.stat()
    ensure_sudo(log)
    temporary = destination.with_name(f".{destination.name}.bsr-new")
    try:
        run(
            [
                "/usr/bin/sudo",
                "-n",
                "/usr/bin/install",
                "-m",
                f"{before.st_mode & 0o7777:04o}",
                "-o",
                str(before.st_uid),
                "-g",
                str(before.st_gid),
                source,
                temporary,
            ]
        )
        run(["/usr/bin/sudo", "-n", "/bin/mv", "-f", temporary, destination])
    finally:
        run(["/usr/bin/sudo", "-n", "/bin/rm", "-f", temporary], check=False)
    actual = file_sha256(destination)
    if actual != expected_sha256:
        raise ValidationError(
            f"privileged replacement verification failed: expected {expected_sha256}, got {actual}"
        )
