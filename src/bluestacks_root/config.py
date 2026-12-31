"""Lossless BlueStacks ``bluestacks.conf`` parsing and atomic edits."""

from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Dict, Iterable, Mapping, Optional

from .errors import ValidationError


LINE_RE = re.compile(r'^(?P<key>[^#=\s]+)\s*=\s*"(?P<value>.*)"\s*$')


class BlueStacksConfig:
    def __init__(self, path: Path):
        self.path = path.resolve()
        if not self.path.is_file():
            raise ValidationError(f"BlueStacks configuration not found: {self.path}")
        self.raw = self.path.read_bytes().decode("utf-8")
        self.values = self._parse(self.raw)
        if not any(key.startswith("bst.instance.") for key in self.values):
            raise ValidationError(f"file is not a BlueStacks instance configuration: {self.path}")

    @staticmethod
    def _parse(raw: str) -> Dict[str, str]:
        values: Dict[str, str] = {}
        for line in raw.splitlines():
            match = LINE_RE.match(line)
            if match:
                key = match.group("key")
                if key in values:
                    raise ValidationError(f"duplicate BlueStacks config key: {key}")
                values[key] = match.group("value")
        return values

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        return self.values.get(key, default)

    def require(self, key: str) -> str:
        if key not in self.values:
            raise ValidationError(f"required BlueStacks config key is missing: {key}")
        return self.values[key]

    def set_many(self, updates: Mapping[str, str], *, require_existing: bool = True) -> None:
        raw = self.path.read_bytes().decode("utf-8")
        for key, value in updates.items():
            if "\n" in value or "\r" in value or '"' in value:
                raise ValidationError(f"unsafe BlueStacks config value for {key}")
            pattern = re.compile(
                rf'(?m)^({re.escape(key)}[ \t]*=[ \t]*")[^\r\n]*("[ \t]*)(?=\r?$)'
            )
            replacement = f'{key}="{value}"'
            raw, count = pattern.subn(lambda m: m[1] + value + m[2], raw)
            if count == 0:
                if require_existing:
                    raise ValidationError(f"BlueStacks config key is missing: {key}")
                if raw and not raw.endswith("\n"):
                    raw += "\n"
                raw += replacement + "\n"
            elif count != 1:
                raise ValidationError(f"BlueStacks config key is duplicated: {key}")
        self._parse(raw)
        if self.path.read_bytes().decode("utf-8") != self.raw:
            raise ValidationError("Configuration changed while applying settings")
        if raw == self.raw:
            return
        self._atomic_write(raw)
        self.raw = raw
        self.values = self._parse(raw)

    def _atomic_write(self, raw: str) -> None:
        before = self.path.stat()
        fd, temporary = tempfile.mkstemp(prefix=".bsr-conf-", dir=str(self.path.parent))
        temp_path = Path(temporary)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp_path, stat.S_IMODE(before.st_mode))
            try:
                os.chown(temp_path, before.st_uid, before.st_gid)
            except PermissionError:
                pass
            os.replace(temp_path, self.path)
        finally:
            temp_path.unlink(missing_ok=True)

    def root_updates(self, instance: str, enabled: bool) -> Dict[str, str]:
        value = "1" if enabled else "0"
        key = f"bst.instance.{instance}.enable_root_access"
        updates = {key: value}
        if "bst.feature.rooting" in self.values:
            updates["bst.feature.rooting"] = value
        return updates

    def snapshot(self, keys: Iterable[str]) -> Dict[str, str]:
        return {key: self.require(key) for key in keys}
