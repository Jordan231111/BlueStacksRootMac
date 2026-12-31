"""Persistent backup/state store and narrowly scoped privileged replacement."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import tempfile
from typing import Dict, Iterator, Optional, Tuple

from .commands import run
from .models import BlueStacksLayout
from .errors import CommandError, ValidationError


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class StateStore:
    def __init__(self, root: Optional[Path] = None, *, layout: Optional[BlueStacksLayout] = None):
        self.root = (
            root.expanduser().resolve()
            if root
            else Path.home() / "Library" / "Application Support" / "BlueStacksRootMac"
        )
        self.base = self.root
        self.layout = layout
        # Keep the original Air state, lock and content-addressed backups in place.
        if layout and layout.product != "air":
            self.root = self.root / "installations" / layout.identity
        self.path = self.root / "state.json"
        self.lock_path = self.root / "operation.lock"

    def _prepare(self) -> None:
        if self.root.resolve() != self.root:
            raise ValidationError("Refusing a redirected state directory")
        dirs = [self.base] if self.base == self.root else [self.base, self.root.parent, self.root]
        for folder in dirs:
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            if folder.stat().st_uid != os.getuid():
                raise ValidationError("The recovery directory belongs to a different user")
            if stat.S_IMODE(folder.stat().st_mode) != 0o700:
                os.chmod(folder, 0o700)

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
        self._prepare()
        with self.lock_path.open("a+") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def load(self) -> Dict:
        if self.root.resolve() != self.root or self.path.is_symlink():
            raise ValidationError("Refusing redirected recovery records")
        if not self.path.exists():
            return {"schema": 1, "instances": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValidationError(f"state file is damaged: {self.path}") from exc
        if (not isinstance(data, dict) or data.get("schema") != 1
                or not isinstance(data.get("instances"), dict)
                or not all(isinstance(x, dict) for x in data["instances"].values())
                or not isinstance(data.get("initrd", {}), dict)
                or not isinstance(data.get("system", {}), dict)
                or not isinstance(data.get("transaction", {}), dict)
                or not isinstance(data.get("transaction", {}).get("system", {}), dict)):
            raise ValidationError(f"unsupported state file schema: {self.path}")
        if self.layout:
            location = data.get("initrd", {}).get("path")
            if ((location and location != str(self.layout.initrd))
                    or data.get("installation", self.layout.identity) != self.layout.identity):
                raise ValidationError("Recovery records belong to another installation. Check the app and data paths.")
        return data

    def save(self, data: Dict) -> None:
        self._prepare()
        if self.layout:
            data = dict(data, installation=self.layout.identity)
        self._atomic_bytes(self.path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode())

    def backup_bytes(self, contents: bytes, suffix: str = ".img") -> Path:
        if not re.fullmatch(r"\.[A-Za-z0-9]+", suffix):
            raise ValidationError("Invalid backup suffix")
        self._prepare()
        digest = hashlib.sha256(contents).hexdigest()
        directory = self.root / "backups"
        if directory.is_symlink():
            raise ValidationError("Refusing a redirected recovery folder")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        path = directory / f"{digest}{suffix}"
        if path.is_symlink():
            raise ValidationError("Refusing a redirected recovery file")
        if path.exists():
            if file_sha256(path) != digest:
                raise ValidationError(f"backup hash mismatch: {path}")
        else:
            self._atomic_bytes(path, contents)
        return path

    def stage_bytes(self, contents: bytes, name: str) -> Path:
        self._prepare()
        if not name or Path(name).name != name:
            raise ValidationError(f"unsafe staging file name: {name!r}")
        directory = self.root / "staging"
        if directory.is_symlink():
            raise ValidationError("Refusing a redirected recovery folder")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        path = directory / name
        self._atomic_bytes(path, contents)
        return path


def ensure_sudo(log=print) -> None:
    if run(["/usr/bin/sudo", "-n", "true"], check=False, timeout=5).returncode == 0:
        return
    log("[*] Administrator authorization is required only to replace verified BlueStacks images.")
    # In a normal .command/Terminal run this inherits the user's TTY and sudo displays its own prompt.
    result = run(["/usr/bin/sudo", "-v"], check=False, timeout=180, capture=False)
    if result.returncode != 0:
        raise CommandError("administrator authorization was not granted")


# Both front ends authorize the same short, fixed operation. All paths are
# positional parameters. Never execute a staged file, the engine, or the UI as root.
_REPLACE_SCRIPT = r"""
set -eu
hash() {
    result=$(/usr/bin/openssl dgst -sha256 -r < "$1") || exit 1
    printf '%s' "${result%% *}"
}
prepare() {
src=$1
dst=$2
backup=$3
test -f "$dst" && test ! -L "$dst" || exit 1
test "$(hash "$backup")" = "$4"
test "$(hash "$src")" = "$5"
test "$(/usr/bin/stat -f '%u:%g:%Lp:%i' "$dst")" = "$6:$7:$8:$9"
tmp=$(/usr/bin/mktemp "$dst.bsr.XXXXXXXX")
if [ -z "$first" ]; then first=$tmp; else second=$tmp; fi
/usr/bin/install -o "$6" -g "$7" -m "$8" "$src" "$tmp"
test "$(hash "$tmp")" = "$5"
test "$(hash "$dst")" = "$4"
test ! -L "$dst"
}
commit() {
test ! -L "$2"
test "$(/usr/bin/stat -f '%u:%g:%Lp:%i' "$2")" = "$6:$7:$8:$9"
/bin/mv -f "$ready" "$2"
test "$(hash "$2")" = "$5"
}
first=
second=
trap 'if [ -n "$first" ]; then /bin/rm -f "$first"; fi; if [ -n "$second" ]; then /bin/rm -f "$second"; fi' EXIT
test "$#" = 9 || test "$#" = 18 || exit 1
prepare "$@"
if [ "$#" = 18 ]; then
    prepare "${10}" "${11}" "${12}" "${13}" "${14}" "${15}" "${16}" "${17}" "${18}"
fi
ready=$first
commit "$@"
if [ "$#" = 18 ]; then
    shift 9
    ready=$second
    commit "$@"
fi
"""

_AUTHORIZE = """on run argv
    set explanation to item 1 of argv
    set commandText to ""
    repeat with part in (rest of argv)
        set commandText to commandText & " " & quoted form of (contents of part)
    end repeat
    do shell script commandText with prompt explanation with administrator privileges
end run"""


SystemChange = Tuple[Path, Path, str, str]  # staged file, backup, old and new SHA-256


def _replacement_args(source: Path, destination: Path, expected_sha256: str,
                      before_sha256: str, backup: Path) -> list:
    if (not re.fullmatch(r"(?:initrd[A-Za-z0-9_.-]*\.img|Root\.qcow2)", destination.name)
            or destination.parent.name != "img" or destination.resolve() != destination
            or source.resolve() != source or backup.resolve() != backup):
        raise ValidationError("Refusing an unexpected or redirected image path")
    before = destination.stat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_uid != 0
            or before.st_mode & 0o7022 or destination.parent.stat().st_uid != 0
            or destination.parent.stat().st_mode & 0o022):
        raise ValidationError("The boot image or its directory has unsafe ownership or permissions")
    for path, digest in ((source, expected_sha256), (backup, before_sha256),
                         (destination, before_sha256)):
        if not path.is_file() or file_sha256(path) != digest:
            raise ValidationError(f"Image changed or failed its SHA-256 check: {path}")
    if before_sha256 == expected_sha256:
        return []
    return [source, destination, backup, before_sha256, expected_sha256,
            before.st_uid, before.st_gid, f"{stat.S_IMODE(before.st_mode):o}", before.st_ino]


def privileged_replace(
    source: Path, destination: Path, expected_sha256: str, log=print, *,
    before_sha256: str, backup: Path, native: bool = False, product: str = "air",
    operation: str = "install", system: Optional[SystemChange] = None,
) -> None:
    if not re.fullmatch(r"initrd[A-Za-z0-9_.-]*\.img", destination.name):
        raise ValidationError("Unexpected boot image filename")
    params = _replacement_args(source, destination, expected_sha256, before_sha256, backup)
    if system:
        staged, prior, old, new = system
        params.extend(_replacement_args(staged, destination.parent / "Root.qcow2", new, old, prior))
    if not params:
        return
    if product not in {"air", "desktop"} or operation not in {"install", "restore", "rollback"}:
        raise ValidationError("Unexpected image operation")
    args = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "/bin/sh", "-c",
            _REPLACE_SCRIPT, "BlueStacksRoot", *params]
    if native:
        log("[*] Waiting for macOS authorization to replace the backed-up images")
        name = "BlueStacks Desktop" if product == "desktop" else "BlueStacks Air"
        change = "update" if operation == "install" else "restore"
        explanation = f"BlueStacks Root needs approval to {change} the {name} boot image. The current image is backed up."
        if system:
            explanation = (f"BlueStacks Root needs approval to {change} the shared {name} images "
                           "for all instances, including the vendor su file. Backups verified.")
        result = run(["/usr/bin/osascript", "-e", _AUTHORIZE, explanation, *args], check=False)
    else:
        ensure_sudo(log)
        result = run(["/usr/bin/sudo", "-n", *args], check=False)
    if result.returncode != 0:
        if "-128" in (result.stdout or ""):
            raise CommandError("Administrator approval was cancelled.")
        raise CommandError("macOS denied the request or the boot image changed. Check recovery before retrying.")
    if file_sha256(destination) != expected_sha256 or (
            system and file_sha256(destination.parent / "Root.qcow2") != system[3]):
        raise ValidationError("Installed BlueStacks image failed its SHA-256 check")
