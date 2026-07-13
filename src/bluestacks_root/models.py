from __future__ import annotations

from dataclasses import dataclass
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
