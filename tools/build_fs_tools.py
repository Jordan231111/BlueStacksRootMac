"""Build standalone e2fsprogs utilities and retain the matching source and notices."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Dict

BUILD = Path(__file__).resolve().parents[1] / "build"
OUT = BUILD / "fs-tools"
VERSION = "1.47.4"
SOURCE = f"e2fsprogs-{VERSION}.tar.gz"
URL = f"https://downloads.sourceforge.net/project/e2fsprogs/e2fsprogs/v{VERSION}/{SOURCE}"
DIGEST = "2cec05f39c20ee621f14926195664e66e6017190ac8e4bbdb16d86082e43c5da"
PROGRAMS = ("debugfs", "e2fsck")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_tools() -> Dict[str, Path]:
    OUT.mkdir(parents=True, exist_ok=True)
    source = OUT / SOURCE
    if not source.is_file():
        with tempfile.TemporaryDirectory(dir=BUILD) as work:
            download = Path(work) / SOURCE
            subprocess.run(["/usr/bin/curl", "--proto", "=https", "--proto-redir", "=https",
                            "--retry", "2", "-fsSL", URL, "-o", download], check=True)
            if _sha(download) != DIGEST:
                raise SystemExit("Unexpected e2fsprogs source checksum")
            os.replace(download, source)
    if _sha(source) != DIGEST:
        raise SystemExit("Cached e2fsprogs source checksum failed")
    tools = {name: OUT / name for name in PROGRAMS}
    receipt = OUT / "build.sha256"
    if (receipt.exists() and (OUT / "NOTICE").is_file() and all(t.is_file() for t in tools.values())
            and receipt.read_text().splitlines() == [_sha(Path(__file__)), *map(_sha, tools.values())]):
        return tools
    env = dict(os.environ, PATH="/usr/bin:/bin:/usr/sbin:/sbin", MACOSX_DEPLOYMENT_TARGET="13.0")
    with tempfile.TemporaryDirectory(dir=BUILD) as work:
        subprocess.run(["/usr/bin/tar", "-xzf", source], cwd=work, check=True)
        root = Path(work) / f"e2fsprogs-{VERSION}"
        with (OUT / "compile.log").open("w") as log:
            def run(*args: str) -> None:
                subprocess.run(args, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                               check=True)

            run("./configure", "--disable-nls", "--disable-elf-shlibs", "--disable-bsd-shlibs",
                "--disable-e2initrd-helper", "--disable-fuse2fs", "--disable-uuidd",
                "--without-crond-dir", "MKDIR_P=mkdir -p")
            run("/usr/bin/make", "-j4", "libs")
            for name, path in tools.items():
                run("/usr/bin/make", "-j4", "-C", name, name)
                shutil.copy2(root / name / name, path)
                deps = subprocess.check_output(["/usr/bin/otool", "-L", path], text=True)
                if not all(line.strip().startswith("/usr/lib/") for line in deps.splitlines()[1:]):
                    raise SystemExit(f"Unexpected external runtime dependency in {name}")
        shutil.copyfile(root / "NOTICE", OUT / "NOTICE")
    receipt.write_text("\n".join([_sha(Path(__file__)), *map(_sha, tools.values())]) + "\n")
    return tools


if __name__ == "__main__":
    build_tools()
