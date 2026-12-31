from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Instance:
    name: str
    display_name: str
    adb_port: Optional[int]
    runtime_adb_port: Optional[int]
    data_image: Path
    last_used: float
    abi_list: str = ""


@dataclass(frozen=True)
class BlueStacksLayout:
    app: Path
    version: str
    executable: Path
    adb: Path
    aapt: Path
    initrd: Path
    data_dir: Path
    conf: Path
    player_log: Path
    product: str = "air"
    instances_dir: Optional[Path] = None

    @property
    def title(self) -> str:
        return "BlueStacks Desktop" if self.product == "desktop" else "BlueStacks Air"

    @property
    def identity(self) -> str:
        locations = (self.product, self.app, self.data_dir, self.instance_root, self.initrd)
        return hashlib.sha256("\0".join(map(str, locations)).encode()).hexdigest()

    @property
    def instance_root(self) -> Path:
        return self.instances_dir or self.data_dir / "Engine"

    def instance_conf(self, name: str) -> Path:
        if self.product == "desktop":
            return self.instance_root / f"{name}.conf"
        return self.conf

    def adb_key(self, name: str) -> str:
        if self.product == "desktop":
            return f"bst.instance.{name}.enable_adb_access"
        return "bst.enable_adb_access"
