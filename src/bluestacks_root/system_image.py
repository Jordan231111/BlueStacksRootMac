"""Offline removal of BlueStacks' own su from a *copy* of a standalone QCOW2.

Only existing, exclusively allocated data clusters can change. No QCOW2
metadata, partition boundaries or other disk images are ever rewritten here.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import BinaryIO, Dict, Tuple

from .errors import ValidationError
from .state import file_sha256

VENDOR_SU = "/android/system/xbin/bstk/su"
COPIED = 1 << 63
HEADER = struct.Struct(">4sIQIIQIIQQIIQQQQII")


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValidationError(f"BlueStacks system image: {reason}")


def _read(handle: BinaryIO, offset: int, size: int) -> bytes:
    block = os.pread(handle.fileno(), size, offset)
    _require(len(block) == size, "truncated image")
    return block


@dataclass(frozen=True)
class Partition:
    cluster: int
    start: int
    length: int
    offsets: Dict[int, int]


def inspect_qcow(handle: BinaryIO) -> Partition:
    """Accept only the standalone, uncompressed QCOW2 layout used by the player."""
    total = os.fstat(handle.fileno()).st_size
    (magic, version, backing, backing_length, bits, capacity, encryption, l1_count,
     l1, ref_table, ref_count, snapshots, snapshot_offset, incompatible, compatible,
     autoclear, ref_order, header_length) = HEADER.unpack(_read(handle, 0, HEADER.size))
    _require(magic == b"QFI\xfb" and version == 3 and 12 <= bits <= 21, "unsupported QCOW2 header")
    cluster = 1 << bits
    _require(not any((backing, backing_length, encryption, snapshots, snapshot_offset,
                      incompatible, compatible, autoclear)) and ref_order == 4
             and HEADER.size <= header_length <= cluster, "unsupported features, snapshots or backing file")
    _require(0 < capacity <= 64 * 1024**3 and capacity % cluster == 0
             and total % cluster == 0 and total <= 2 * capacity, "invalid image size")
    entries = cluster // 8
    _require(l1_count == (capacity // cluster + entries - 1) // entries
             and 1 <= ref_count <= 32, "invalid table size")
    used = {0}

    def claim(pos: int) -> int:
        _require(0 < pos < total and pos % cluster == 0 and pos not in used,
                 "invalid or overlapping cluster")
        used.add(pos)
        return pos

    for n in range((l1_count * 8 + cluster - 1) // cluster):
        claim(l1 + n * cluster)
    for n in range(ref_count):
        claim(ref_table + n * cluster)
    refs = {}
    for n, (offset,) in enumerate(struct.iter_unpack(">Q", _read(handle, ref_table, ref_count * cluster))):
        if offset:
            refs[n] = _read(handle, claim(offset), cluster)
    mapping = {}
    for n, (entry,) in enumerate(struct.iter_unpack(">Q", _read(handle, l1, l1_count * 8))):
        if not entry:
            continue
        _require(bool(entry & COPIED), "shared L2 table")
        table = _read(handle, claim(entry ^ COPIED), cluster)
        for k, (address,) in enumerate(struct.iter_unpack(">Q", table)):
            if address in (0, 1):
                continue
            logical = (n * entries + k) * cluster
            _require(logical < capacity and address >> 62 == 2, "compressed or shared cluster")
            mapping[logical] = claim(address ^ COPIED)
    for pos in used:
        block, index = divmod(pos // cluster, cluster // 2)
        _require(block in refs and struct.unpack_from(">H", refs[block], index * 2)[0] == 1,
                 "cluster is not exclusively allocated")
    _require(0 in mapping, "missing partition table")
    mbr = _read(handle, mapping[0], 512)
    _require(mbr[510:] == b"\x55\xaa" and mbr[450] == 0x83
             and not any(mbr[462:510]), "expected exactly one Linux partition")
    start, length = (x * 512 for x in struct.unpack_from("<II", mbr, 454))
    _require(start >= cluster and start % cluster == 0 and length % cluster == 0
             and length > cluster and start + length <= capacity, "invalid partition bounds")
    _require(start in mapping and _read(handle, mapping[start] + 1080, 2) == b"\x53\xef",
             "expected an ext filesystem")
    return Partition(cluster, start, length, mapping)


def _extract(handle: BinaryIO, part: Partition, output: Path) -> None:
    with output.open("xb") as raw:
        raw.truncate(part.length)
        for pos, physical in part.offsets.items():
            if part.start <= pos < part.start + part.length:
                raw.seek(pos - part.start)
                raw.write(_read(handle, physical, part.cluster))


def _apply(original: BinaryIO, part: Partition, raw: Path, target: Path) -> None:
    """Repack changed bytes into a disposable copy, never allocating new clusters."""
    _require(raw.stat().st_size == part.length, "filesystem length changed")
    zero = bytes(part.cluster)
    changed = 0
    with raw.open("rb") as edited, target.open("r+b") as out:
        for offset in range(0, part.length, part.cluster):
            pos = part.offsets.get(part.start + offset)
            data = edited.read(part.cluster)
            if pos is None:
                _require(data == zero, "edit requires allocating a cluster")
            elif data != _read(original, pos, part.cluster):
                changed += 1
                _require(changed <= 64, "unexpected number of filesystem changes")
                out.seek(pos)
                out.write(data)
        out.flush()
        os.fsync(out.fileno())
        _require(changed > 0 and inspect_qcow(out) == part, "unexpected QCOW2 metadata change")


def _tool(name: str) -> Path:
    if getattr(sys, "frozen", False):
        path = Path(__file__).parent / "_bundled" / name
    else:
        path = Path(__file__).resolve().parents[2] / "build/fs-tools" / name
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValidationError("Missing packaged filesystem tools. Rebuild with make build.")
    return path


def _inspect(raw: Path, command: str, *, write: bool = False) -> str:
    args = [_tool("debugfs"), *(["-w"] if write else []), "-R", command, raw]
    result = subprocess.run(args, capture_output=True, timeout=60, env={"LC_ALL": "C"})
    _require(result.returncode == 0, "could not inspect the vendor file")
    return (result.stdout + result.stderr).decode("utf-8", "replace")


def _check(raw: Path) -> None:
    result = subprocess.run([_tool("e2fsck"), "-fn", raw], capture_output=True,
                            timeout=180, env={"LC_ALL": "C"})
    _require(result.returncode == 0, "filesystem integrity check failed")


def stage_cleanup(image: Path, directory: Path, vendor_hash: str) -> Tuple[Path, Path, str, str]:
    """Validate the on-device fingerprint and stage only an exact vendor-file deletion."""
    _require(image.name == "Root.qcow2" and image.resolve() == image and image.is_file(),
             "unexpected system disk")
    _require(bool(re.fullmatch(r"[0-9a-f]{64}", vendor_hash)), "invalid guest file digest")
    for name in ("debugfs", "e2fsck"):
        _tool(name)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _require(directory.resolve() == directory, "redirected staging directory")
    with image.open("rb") as source:
        part = inspect_qcow(source)
        _require(shutil.disk_usage(directory).free > image.stat().st_size * 3 + 512 * 1024**2,
                 "insufficient free disk space to back up and verify the system image")
        before = file_sha256(image)
        backup = directory / f"{before}.qcow2"
        if not backup.exists():
            with backup.open("xb") as dst:
                shutil.copyfileobj(source, dst, 2**20)
                dst.flush()
                os.fsync(dst.fileno())
        _require(not backup.is_symlink() and file_sha256(backup) == before, "invalid system backup")
        with tempfile.TemporaryDirectory(dir=directory) as work:
            raw = Path(work) / "system.ext4"
            _extract(source, part, raw)
            _check(raw)
            metadata = _inspect(raw, f"stat {VENDOR_SU}")
            _require(bool(re.search(r"Type:\s+regular\s+Mode:\s+0?6755\b", metadata))
                     and bool(re.search(r"User:\s+0\s+Group:\s+0\b", metadata))
                     and bool(re.search(r"Links:\s+1\b", metadata)), "unexpected vendor file attributes")
            vendor = Path(work) / "vendor"
            _inspect(raw, f'dump {VENDOR_SU} "{vendor}"')
            _require(vendor.is_file() and file_sha256(vendor) == vendor_hash,
                     "offline and live vendor files disagree")
            with vendor.open("rb") as f:
                header = f.read(20)
            _require(header.startswith(b"\x7fELF\x02\x01") and header[18:20] == b"\xb7\x00",
                     "expected an ARM64 vendor helper")
            _inspect(raw, f"rm {VENDOR_SU}", write=True)
            _require("File not found by ext2_lookup" in _inspect(raw, f"stat {VENDOR_SU}"),
                     "vendor file is still present")
            _check(raw)
            staged = Path(work) / "staged.qcow2"
            shutil.copyfile(backup, staged)
            _apply(source, part, raw, staged)
            _require(file_sha256(image) == before, "original changed while preparing the update")
            after = file_sha256(staged)
            output = directory / f"clean-{after}.qcow2"
            os.replace(staged, output)
            return output, backup, before, after
