"""Extract and validate the Magisk files used by the initramfs hook."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import struct
from typing import Dict
import zipfile

from .errors import ValidationError
from .commands import run


APK_MAP = {
    "lib/arm64-v8a/libbusybox.so": "busybox",
    "lib/arm64-v8a/libmagiskboot.so": "magiskboot",
    "lib/arm64-v8a/libmagiskinit.so": "magiskinit",
    "lib/arm64-v8a/libmagiskpolicy.so": "magiskpolicy",
    "assets/stub.apk": "stub.apk",
    "assets/util_functions.sh": "util_functions.sh",
    "assets/boot_patch.sh": "boot_patch.sh",
    "assets/addon.d.sh": "addon.d.sh",
    "assets/uninstaller.sh": "uninstaller.sh",
}

REQUIRED = {
    "busybox",
    "magiskboot",
    "magiskinit",
    "magiskpolicy",
    "stub.apk",
    "util_functions.sh",
    "boot_patch.sh",
    "addon.d.sh",
}
PACKAGE_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+"
)


@dataclass(frozen=True)
class MagiskPayload:
    apk_path: Path
    apk_sha256: str
    package_name: str
    files: Dict[str, bytes]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_package_name(package_name: str) -> str:
    if not isinstance(package_name, str) or not PACKAGE_RE.fullmatch(package_name):
        raise ValidationError(f"unsafe Android package name: {package_name!r}")
    return package_name


def _validate_arm64_elf(name: str, data: bytes) -> None:
    if len(data) < 20 or data[:4] != b"\x7fELF":
        raise ValidationError(f"Magisk member {name} is not an ELF binary")
    machine = struct.unpack_from("<H", data, 18)[0]
    if machine != 183:  # EM_AARCH64
        raise ValidationError(f"Magisk member {name} is not ARM64 (e_machine={machine})")


def extract_magisk(apk_path: Path, aapt: Path) -> MagiskPayload:
    apk_path = apk_path.expanduser().resolve()
    if not apk_path.is_file():
        raise ValidationError(f"Magisk APK not found: {apk_path}")
    apk_bytes = apk_path.read_bytes()
    if len(apk_bytes) < 1024 or not zipfile.is_zipfile(apk_path):
        raise ValidationError(f"Magisk APK is not a valid ZIP/APK: {apk_path}")

    files: Dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(apk_path) as archive:
            bad = archive.testzip()
            if bad:
                raise ValidationError(f"Magisk APK has a corrupt member: {bad}")
            names = set(archive.namelist())
            # Kitsune Next uses the same filename in each ABI directory.
            cores = [name for name in ("magisk64", "magisk")
                     if f"lib/arm64-v8a/lib{name}.so" in names]
            if len(cores) != 1:
                raise ValidationError("Expected exactly one ARM64 Magisk executable")
            core = cores[0]
            core32 = "magisk32" if core == "magisk64" else "magisk"
            members = dict(APK_MAP)
            members[f"lib/arm64-v8a/lib{core}.so"] = core
            members[f"lib/armeabi-v7a/lib{core32}.so"] = "magisk32"
            for source, target in members.items():
                if source in names:
                    files[target] = archive.read(source)
    except zipfile.BadZipFile as exc:
        raise ValidationError(f"Magisk APK is damaged: {apk_path}") from exc

    missing = sorted(REQUIRED - files.keys())
    if missing:
        raise ValidationError("Magisk APK is missing ARM64 members: " + ", ".join(missing))
    empty = sorted(name for name, contents in files.items() if not contents)
    if empty:
        raise ValidationError("Magisk APK contains empty members: " + ", ".join(empty))
    for name in ("busybox", core, "magiskboot", "magiskinit", "magiskpolicy"):
        _validate_arm64_elf(name, files[name])
    if not zipfile.is_zipfile(_BytesPath(files["stub.apk"])):
        raise ValidationError("Magisk stub.apk is damaged")
    badging = run([aapt, "dump", "badging", apk_path], check=False, timeout=30).stdout or ""
    match = re.search(r"(?m)^package:\s+name='([^']+)'", badging)
    if not match:
        raise ValidationError(f"could not derive the Magisk package name with {aapt}")
    package_name = validate_package_name(match.group(1))
    return MagiskPayload(apk_path, sha256_bytes(apk_bytes), package_name, files)


class _BytesPath:
    """Minimal seekable file object accepted by :func:`zipfile.is_zipfile`."""

    def __init__(self, data: bytes):
        from io import BytesIO

        self._stream = BytesIO(data)

    def seek(self, *args):
        return self._stream.seek(*args)

    def tell(self):
        return self._stream.tell()

    def read(self, *args):
        return self._stream.read(*args)
