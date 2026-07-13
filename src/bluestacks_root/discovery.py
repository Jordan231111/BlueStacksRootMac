"""Discover BlueStacks Air from bundle metadata and live/on-disk structure."""

from __future__ import annotations

import os
from pathlib import Path
import plistlib
import re
import subprocess
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .commands import run
from .config import BlueStacksConfig
from .errors import DiscoveryError, ValidationError
from .initrd import inspect_initrd
from .models import BlueStacksLayout, Instance


BUNDLE_IDS = {"com.now.gg.BlueStacks", "com.bluestacks.BlueStacks"}


def _unique_paths(paths: Iterable[Path]) -> List[Path]:
    seen = set()
    result = []
    for path in paths:
        try:
            normalized = path.expanduser().resolve()
        except OSError:
            continue
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def _mdfind(query: str) -> List[Path]:
    try:
        output = run(["/usr/bin/mdfind", query], check=False, timeout=10).stdout or ""
    except Exception:
        return []
    return [Path(line) for line in output.splitlines() if line.strip()]


def _running_app_candidates() -> List[Path]:
    result: List[Path] = []
    output = run(["/bin/ps", "-axo", "command="], check=False).stdout or ""
    for line in output.splitlines():
        match = re.match(r"^(.+?\.app)/Contents/MacOS/[^ ]+", line.strip())
        if match and "bluestacks" in match.group(1).lower():
            candidate = Path(match.group(1))
            lowered = candidate.name.casefold()
            if "manager" not in lowered and "multi-instance" not in lowered:
                result.append(candidate)
    return result


def _read_bundle(app: Path) -> Tuple[str, str, Path]:
    info_path = app / "Contents" / "Info.plist"
    try:
        with info_path.open("rb") as handle:
            info = plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException) as exc:
        raise ValidationError(f"invalid BlueStacks app bundle: {app}") from exc
    bundle_id = str(info.get("CFBundleIdentifier", ""))
    executable_name = str(info.get("CFBundleExecutable", ""))
    version = str(
        info.get("CFBundleVersion") or info.get("CFBundleShortVersionString") or "unknown"
    )
    executable = app / "Contents" / "MacOS" / executable_name
    image_dir = app / "Contents" / "img"
    recognized_id = bundle_id in BUNDLE_IDS or bundle_id.startswith("com.bluestacks.")
    if not recognized_id:
        raise ValidationError(f"bundle is not BlueStacks: {app} ({bundle_id})")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValidationError(f"BlueStacks executable is missing: {executable}")
    if not image_dir.is_dir():
        raise ValidationError(
            f"bundle is not the BlueStacks player (image directory missing): {app}"
        )
    return version, bundle_id, executable


def discover_app(explicit: Optional[Path] = None) -> Tuple[Path, str, Path]:
    if explicit:
        candidate = explicit.expanduser().resolve()
        if not candidate.is_dir():
            raise DiscoveryError(f"BlueStacks app not found: {candidate}")
        version, _, executable = _read_bundle(candidate)
        return candidate, version, executable

    configured = os.environ.get("BSR_APP")
    if configured:
        candidate = Path(configured).expanduser().resolve()
        if not candidate.is_dir():
            raise DiscoveryError(f"BSR_APP does not exist: {candidate}")
        version, _, executable = _read_bundle(candidate)
        return candidate, version, executable

    candidates: List[Path] = []
    candidates.extend(_running_app_candidates())
    candidates.extend(_mdfind("kMDItemCFBundleIdentifier == 'com.now.gg.BlueStacks'"))
    candidates.extend(
        [
            Path("/Applications/BlueStacks.app"),
            Path.home() / "Applications" / "BlueStacks.app",
        ]
    )

    valid = []
    for candidate in _unique_paths(candidates):
        if not candidate.is_dir():
            continue
        try:
            version, _, executable = _read_bundle(candidate)
            valid.append((candidate, version, executable))
        except ValidationError:
            continue
    if not valid:
        raise DiscoveryError("BlueStacks Air was not found; launch it once or pass --app")
    # If several bundles are installed, prefer the most recently updated one.
    return max(valid, key=lambda item: item[0].stat().st_mtime)


def discover_initrd(app: Path, data_dir: Optional[Path] = None) -> Path:
    img_dir = app / "Contents" / "img"
    supported = []
    for candidate in sorted(img_dir.glob("initrd*.img")):
        if not candidate.is_file():
            continue
        try:
            inspect_initrd(candidate.read_bytes())
            supported.append(candidate)
        except ValidationError:
            continue
    if len(supported) > 1:
        evidence = run(["/bin/ps", "-axo", "command="], check=False).stdout or ""
        if data_dir:
            logs = sorted(
                (data_dir / "Engine").glob("*/qvirt.log"),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for log in logs[:8]:
                try:
                    with log.open("rb") as handle:
                        handle.seek(max(0, log.stat().st_size - 2 * 1024 * 1024))
                        evidence += "\n" + handle.read().decode("utf-8", "replace")
                except OSError:
                    continue
        referenced = [
            candidate
            for candidate in supported
            if re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(candidate.name)}(?![A-Za-z0-9_])",
                evidence,
            )
            or str(candidate) in evidence
        ]
        if len(referenced) == 1:
            return referenced[0]
    if len(supported) != 1:
        raise DiscoveryError(
            f"expected one structurally supported BlueStacks initramfs in {img_dir}; "
            f"found {len(supported)} and runtime evidence did not identify exactly one"
        )
    return supported[0]


def discover_adb(app: Path) -> Path:
    macos = app / "Contents" / "MacOS"
    candidates = sorted(
        (path for path in macos.iterdir() if path.is_file() and "adb" in path.name.lower()),
        key=lambda path: (path.name.lower() not in {"hd-adb", "hd-adb.exe"}, path.name),
    )
    for candidate in candidates:
        if not os.access(candidate, os.X_OK):
            continue
        result = run([candidate, "version"], check=False, timeout=5)
        if "Android Debug Bridge" in (result.stdout or ""):
            return candidate
    raise DiscoveryError(f"BlueStacks' bundled ADB executable was not found in {macos}")


def discover_aapt(app: Path) -> Path:
    macos = app / "Contents" / "MacOS"
    candidates = sorted(
        path
        for path in macos.iterdir()
        if path.is_file() and "aapt" in path.name.casefold() and os.access(path, os.X_OK)
    )
    for candidate in candidates:
        result = run([candidate, "version"], check=False, timeout=5)
        if "Android Asset Packaging Tool" in (result.stdout or "") or result.returncode == 0:
            return candidate
        # Some vendor aapt builds return nonzero for `version`; prove the operation we need exists.
        help_result = run([candidate, "dump", "badging"], check=False, timeout=5)
        if "dump" in (help_result.stdout or "").casefold() or "badging" in (
            help_result.stdout or ""
        ).casefold():
            return candidate
    raise DiscoveryError(f"BlueStacks' bundled aapt executable was not found in {macos}")


def _conf_candidates() -> List[Path]:
    candidates: List[Path] = []
    if os.environ.get("BSR_DATA_DIR"):
        supplied = Path(os.environ["BSR_DATA_DIR"]).expanduser()
        candidates.append(
            supplied
            if supplied.name == "bluestacks.conf"
            else supplied / "bluestacks.conf"
        )
    candidates.extend(_mdfind("kMDItemFSName == 'bluestacks.conf'"))
    roots = [
        Path("/Users/Shared/Library/Application Support"),
        Path("/Library/Application Support"),
        Path.home() / "Library" / "Application Support",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            candidates.extend(root.glob("*/bluestacks.conf"))
            candidates.extend(root.glob("*/*/bluestacks.conf"))
        except OSError:
            pass
    return _unique_paths(candidates)


def discover_data_dir(explicit: Optional[Path] = None) -> Path:
    if explicit:
        conf = explicit if explicit.name == "bluestacks.conf" else explicit / "bluestacks.conf"
        try:
            BlueStacksConfig(conf)
        except (OSError, ValidationError) as exc:
            raise DiscoveryError(str(exc)) from exc
        if not (conf.parent / "Engine").is_dir():
            raise DiscoveryError(f"BlueStacks Engine directory is missing beside {conf}")
        return conf.parent.resolve()

    configured = os.environ.get("BSR_DATA_DIR")
    if configured:
        return discover_data_dir(Path(configured))

    candidates = []
    candidates.extend(_conf_candidates())
    valid = []
    for conf in _unique_paths(candidates):
        try:
            BlueStacksConfig(conf)
            if not (conf.parent / "Engine").is_dir():
                raise ValidationError(f"BlueStacks Engine directory is missing beside {conf}")
            valid.append(conf.parent)
        except (OSError, ValidationError):
            continue
    if not valid:
        raise DiscoveryError("BlueStacks data directory was not found; launch an instance once")
    return max(valid, key=lambda path: (path / "bluestacks.conf").stat().st_mtime)


def discover_layout(
    *, app: Optional[Path] = None, data_dir: Optional[Path] = None
) -> BlueStacksLayout:
    app_path, version, executable = discover_app(app)
    root = discover_data_dir(data_dir)
    return BlueStacksLayout(
        app=app_path,
        version=version,
        executable=executable,
        adb=discover_adb(app_path),
        aapt=discover_aapt(app_path),
        initrd=discover_initrd(app_path, root),
        data_dir=root,
        conf=root / "bluestacks.conf",
        player_log=root / "Logs" / "Player.log",
    )


def _int_or_none(value: Optional[str]) -> Optional[int]:
    try:
        result = int(value or "")
        return result if 1 <= result <= 65535 else None
    except ValueError:
        return None


def discover_instances(layout: BlueStacksLayout) -> List[Instance]:
    config = BlueStacksConfig(layout.conf)
    names = set()
    suffix = ".adb_port"
    for key in config.values:
        if key.startswith("bst.instance.") and key.endswith(suffix) and ".status." not in key:
            names.add(key[len("bst.instance.") : -len(suffix)])
    engine = layout.data_dir / "Engine"
    for child in engine.iterdir():
        if child.is_dir() and (child / "data.qcow2").is_file():
            names.add(child.name)

    instances = []
    for name in sorted(names):
        data_image = engine / name / "data.qcow2"
        if not data_image.is_file():
            continue
        prefix = f"bst.instance.{name}."
        display = config.get(prefix + "display_name", name) or name
        port = _int_or_none(config.get(prefix + "adb_port"))
        runtime_port = _int_or_none(config.get(prefix + "status.adb_port"))
        last_used = max(
            data_image.stat().st_mtime,
            (engine / name / "qvirt.log").stat().st_mtime
            if (engine / name / "qvirt.log").exists()
            else 0,
        )
        instances.append(
            Instance(
                name=name,
                display_name=display,
                adb_port=port,
                runtime_adb_port=runtime_port,
                data_image=data_image,
                last_used=last_used,
                abi_list=config.get(prefix + "abi_list", "") or "",
            )
        )
    if not instances:
        raise DiscoveryError("no initialized BlueStacks instances were found; launch one once")
    return sorted(instances, key=lambda item: item.last_used, reverse=True)


def select_instance(layout: BlueStacksLayout, requested: Optional[str]) -> Instance:
    instances = discover_instances(layout)
    if requested:
        matches = [
            item
            for item in instances
            if item.name == requested or item.display_name.casefold() == requested.casefold()
        ]
        if len(matches) != 1:
            available = ", ".join(item.name for item in instances)
            raise DiscoveryError(f"instance {requested!r} was not found; available: {available}")
        return matches[0]
    return instances[0]
