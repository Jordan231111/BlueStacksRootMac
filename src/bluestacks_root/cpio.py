"""Small, strict ``newc`` CPIO reader/writer used for BlueStacks' initramfs.

Working in memory preserves ownership and mode metadata without extracting as the
interactive macOS user.  The parser intentionally rejects unfamiliar layouts;
rooting code must fail closed instead of producing a boot-looping initramfs.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import stat
from typing import Iterable, List, Optional

from .errors import ValidationError


NEWC = b"070701"
CRC_NEWC = b"070702"
HEADER_LEN = 110
TRAILER = "TRAILER!!!"


def _align4(value: int) -> int:
    return (value + 3) & ~3


@dataclass(frozen=True)
class Entry:
    name: str
    data: bytes = b""
    ino: int = 0
    mode: int = stat.S_IFREG | 0o644
    uid: int = 0
    gid: int = 0
    nlink: int = 1
    mtime: int = 0
    devmajor: int = 0
    devminor: int = 0
    rdevmajor: int = 0
    rdevminor: int = 0
    magic: bytes = NEWC

    @property
    def is_dir(self) -> bool:
        return stat.S_ISDIR(self.mode)


class Archive:
    def __init__(self, entries: Iterable[Entry], block_size: int = 512):
        self.entries: List[Entry] = list(entries)
        self.block_size = block_size

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Archive":
        if not raw.startswith((NEWC, CRC_NEWC)):
            raise ValidationError("initramfs is not a newc CPIO archive")

        entries: List[Entry] = []
        pos = 0
        saw_trailer = False
        while pos + HEADER_LEN <= len(raw):
            magic = raw[pos : pos + 6]
            if magic not in (NEWC, CRC_NEWC):
                raise ValidationError(f"invalid CPIO header at byte {pos}")
            header = raw[pos + 6 : pos + HEADER_LEN]
            try:
                fields = [int(header[i : i + 8], 16) for i in range(0, 104, 8)]
            except ValueError as exc:
                raise ValidationError(f"invalid CPIO metadata at byte {pos}") from exc

            (
                ino,
                mode,
                uid,
                gid,
                nlink,
                mtime,
                size,
                devmajor,
                devminor,
                rdevmajor,
                rdevminor,
                namesize,
                checksum,
            ) = fields
            if namesize < 1 or namesize > 65536:
                raise ValidationError(f"invalid CPIO name length at byte {pos}")
            name_start = pos + HEADER_LEN
            name_end = name_start + namesize
            if name_end > len(raw) or raw[name_end - 1] != 0:
                raise ValidationError(f"unterminated CPIO name at byte {pos}")
            name = raw[name_start : name_end - 1].decode("utf-8", "surrogateescape")
            data_start = _align4(name_end)
            data_end = data_start + size
            if data_end > len(raw):
                raise ValidationError(f"truncated CPIO entry {name!r}")
            data = raw[data_start:data_end]
            if magic == CRC_NEWC and (sum(data) & 0xFFFFFFFF) != checksum:
                raise ValidationError(f"CRC mismatch in CPIO entry {name!r}")
            pos = _align4(data_end)

            if name == TRAILER:
                saw_trailer = True
                break
            if (
                not name
                or name.startswith("/")
                or "\x00" in name
                or ".." in name.split("/")
            ):
                raise ValidationError(f"unsafe CPIO path {name!r}")
            entries.append(
                Entry(
                    name=name,
                    data=data,
                    ino=ino,
                    mode=mode,
                    uid=uid,
                    gid=gid,
                    nlink=nlink,
                    mtime=mtime,
                    devmajor=devmajor,
                    devminor=devminor,
                    rdevmajor=rdevmajor,
                    rdevminor=rdevminor,
                    magic=magic,
                )
            )

        if not saw_trailer:
            raise ValidationError("CPIO trailer is missing")
        if any(raw[pos:]):
            raise ValidationError("unsupported data follows the CPIO trailer")
        names = [entry.name for entry in entries]
        if len(names) != len(set(names)):
            raise ValidationError("CPIO contains duplicate paths")
        return cls(entries)

    def get(self, name: str) -> Optional[Entry]:
        return next((entry for entry in self.entries if entry.name == name), None)

    def require(self, name: str) -> Entry:
        entry = self.get(name)
        if entry is None:
            raise ValidationError(f"required initramfs entry is missing: {name}")
        return entry

    def remove(self, name: str) -> None:
        self.entries = [entry for entry in self.entries if entry.name != name]

    def remove_tree(self, prefix: str) -> None:
        prefix = prefix.rstrip("/")
        self.entries = [
            entry
            for entry in self.entries
            if entry.name != prefix and not entry.name.startswith(prefix + "/")
        ]

    def _next_ino(self) -> int:
        return max((entry.ino for entry in self.entries), default=0) + 1

    def upsert_file(self, name: str, data: bytes, mode: int = 0o700) -> None:
        current = self.get(name)
        if current:
            replacement = replace(
                current,
                data=data,
                mode=stat.S_IFREG | mode,
                uid=0,
                gid=0,
                nlink=1,
                mtime=0,
            )
            self.entries[self.entries.index(current)] = replacement
            return
        self.entries.append(
            Entry(name=name, data=data, ino=self._next_ino(), mode=stat.S_IFREG | mode)
        )

    def replace_data(self, name: str, data: bytes) -> None:
        """Replace file bytes while preserving every original metadata field."""

        current = self.require(name)
        if not stat.S_ISREG(current.mode):
            raise ValidationError(f"CPIO path is not a regular file: {name}")
        self.entries[self.entries.index(current)] = replace(current, data=data)

    def ensure_dir(self, name: str, mode: int = 0o755) -> None:
        current = self.get(name)
        if current:
            if not current.is_dir:
                raise ValidationError(f"initramfs path is not a directory: {name}")
            return
        self.entries.append(
            Entry(
                name=name,
                ino=self._next_ino(),
                mode=stat.S_IFDIR | mode,
                nlink=2,
            )
        )

    @staticmethod
    def _encode(entry: Entry) -> bytes:
        name = entry.name.encode("utf-8", "surrogateescape") + b"\0"
        checksum = sum(entry.data) & 0xFFFFFFFF if entry.magic == CRC_NEWC else 0
        values = (
            entry.ino,
            entry.mode,
            entry.uid,
            entry.gid,
            entry.nlink,
            entry.mtime,
            len(entry.data),
            entry.devmajor,
            entry.devminor,
            entry.rdevmajor,
            entry.rdevminor,
            len(name),
            checksum,
        )
        header = entry.magic + b"".join(f"{value:08X}".encode("ascii") for value in values)
        if len(header) != HEADER_LEN:
            raise AssertionError("newc header length changed")
        out = bytearray(header)
        out.extend(name)
        out.extend(b"\0" * (_align4(len(out)) - len(out)))
        out.extend(entry.data)
        out.extend(b"\0" * (_align4(len(out)) - len(out)))
        return bytes(out)

    def to_bytes(self) -> bytes:
        out = bytearray()
        for entry in self.entries:
            out.extend(self._encode(entry))
        out.extend(
            self._encode(
                Entry(
                    name=TRAILER,
                    ino=0,
                    mode=0,
                    uid=0,
                    gid=0,
                    nlink=1,
                    mtime=0,
                )
            )
        )
        remainder = len(out) % self.block_size
        if remainder:
            out.extend(b"\0" * (self.block_size - remainder))
        return bytes(out)
