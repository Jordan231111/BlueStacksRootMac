#!/usr/bin/env python3
"""Build a self-contained native release or an interpreter-backed ZIP app."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"
ENTRYPOINT = ROOT / "tools" / "onefile_entry.py"
APK_NAME = "MagiskMyStableBuild.apk"
APK = ROOT / "assets" / APK_NAME
DEFAULT_OUTPUT = ROOT / "dist" / "blueStackRoot.command"
EPOCH = (2020, 1, 1, 0, 0, 0)
MACHO_MAGICS = {
    b"\xca\xfe\xba\xbe",  # universal, big endian
    b"\xbe\xba\xfe\xca",  # universal, little endian
    b"\xce\xfa\xed\xfe",  # 32-bit Mach-O, little endian
    b"\xcf\xfa\xed\xfe",  # 64-bit Mach-O, little endian
    b"\xfe\xed\xfa\xce",  # 32-bit Mach-O, big endian
    b"\xfe\xed\xfa\xcf",  # 64-bit Mach-O, big endian
}


def _validate_inputs() -> None:
    if not APK.is_file() or not zipfile.is_zipfile(APK):
        raise SystemExit(f"valid Magisk APK not found: {APK}")
    if not ENTRYPOINT.is_file():
        raise SystemExit(f"one-file entry point not found: {ENTRYPOINT}")
    if not any((SOURCE / "bluestacks_root").rglob("*.py")):
        raise SystemExit(f"Python package not found below {SOURCE}")


def _report(output: Path, kind: str) -> str:
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"built  {output}")
    print(f"format {kind}")
    print(f"sha256 {digest}")
    print(f"bytes  {output.stat().st_size}")
    return digest


def build_native(output: Path, identity: str = "") -> str:
    """Build a Mach-O executable that does not require an installed Python."""

    _validate_inputs()
    from build_fs_tools import OUT, SOURCE as FS_SOURCE, build_tools

    fs_tools = build_tools()
    bundled = "bluestacks_root/_bundled"
    extras = []
    for binary in fs_tools.values():
        extras.extend(["--add-binary", f"{binary}:{bundled}"])
    for path in (OUT / FS_SOURCE, OUT / "NOTICE", ROOT / "tools/build_fs_tools.py"):
        extras.extend(["--add-data", f"{path}:{bundled}/e2fsprogs"])
    environment = os.environ.copy()
    # A stale user-site backport (notably `typing`) can poison an otherwise
    # healthy PyInstaller installation. Release builds use only the selected
    # interpreter's managed site-packages.
    environment["PYTHONNOUSERSITE"] = "1"
    environment.setdefault("PYTHONHASHSEED", "0")
    probe = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        env=environment,
    )
    if probe.returncode != 0:
        raise SystemExit(
            "PyInstaller is unavailable to the selected Python. Run "
            "`python3 -m pip install -e '.[build]'`, or build `--format zipapp`. "
            f"Probe output: {probe.stdout.strip()}"
        )

    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    build_root = ROOT / "build"
    build_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="onefile-", dir=build_root) as temporary:
        work = Path(temporary)
        dist = work / "dist"
        spec = work / "spec"
        spec.mkdir()
        command = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            *(["--codesign-identity", identity] if identity else []),
            "--name",
            output.name,
            "--paths",
            str(SOURCE),
            "--add-data",
            f"{APK}:bluestacks_root/_bundled",
            *extras,
            "--distpath",
            str(dist),
            "--workpath",
            str(work / "work"),
            "--specpath",
            str(spec),
            str(ENTRYPOINT),
        ]
        subprocess.run(command, cwd=ROOT, env=environment, check=True)
        candidate = dist / output.name
        if not candidate.is_file() or candidate.read_bytes()[:4] not in MACHO_MAGICS:
            raise SystemExit("PyInstaller did not produce a valid Mach-O executable")
        staged = output.with_name(f".{output.name}.new")
        try:
            shutil.copyfile(candidate, staged)
            os.chmod(staged, 0o755)
            os.replace(staged, output)
        finally:
            staged.unlink(missing_ok=True)
    return _report(output, "native Mach-O one-file")


def _entry(name: str, data: bytes, mode: int = 0o644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, EPOCH)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def build_zipapp(output: Path) -> str:
    """Build a deterministic executable ZIP that needs `/usr/bin/python3`."""

    _validate_inputs()
    package = SOURCE / "bluestacks_root"
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.new")
    main = b"from bluestacks_root.cli import main\nraise SystemExit(main())\n"
    try:
        with temporary.open("wb") as raw:
            raw.write(b"#!/usr/bin/python3\n")
            with zipfile.ZipFile(raw, "w", allowZip64=True) as archive:
                archive.writestr(_entry("__main__.py", main), main)
                for source in sorted(package.rglob("*.py")):
                    relative = source.relative_to(SOURCE).as_posix()
                    data = source.read_bytes()
                    archive.writestr(_entry(relative, data), data)
                apk_data = APK.read_bytes()
                apk_info = _entry(
                    f"bluestacks_root/_bundled/{APK_NAME}", apk_data, 0o600
                )
                apk_info.compress_type = zipfile.ZIP_STORED
                archive.writestr(apk_info, apk_data)
        os.chmod(temporary, 0o755)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)

    if not zipfile.is_zipfile(output):
        raise SystemExit("standalone output is not a valid executable ZIP")
    return _report(output, "Python ZIP app")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--format", choices=("native", "zipapp"), default="native")
    args = parser.parse_args()
    if args.format == "native":
        build_native(args.output, os.environ.get("BSR_SIGN_IDENTITY", ""))
    else:
        build_zipapp(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
