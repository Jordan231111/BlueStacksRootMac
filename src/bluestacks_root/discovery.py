"""Discover complete installations. A launcher and a config are never ranked independently."""

from __future__ import annotations

import os
from pathlib import Path
import plistlib
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from .commands import run
from .config import BlueStacksConfig
from .errors import BlueStacksRootError, DiscoveryError, ValidationError
from .initrd import inspect_initrd
from .models import BlueStacksLayout, Instance


DESKTOP_ID = "gg.now.mac.polar"
SHARED_SUPPORT = Path("/Users/Shared/Library/Application Support")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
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
    recognized_id = bundle_id in BUNDLE_IDS or bundle_id == DESKTOP_ID
    if not recognized_id:
        raise ValidationError(f"bundle is not BlueStacks: {app} ({bundle_id})")
    if (Path(executable_name).name != executable_name or executable.is_symlink() or not executable.is_file()
            or not os.access(executable, os.X_OK)):
        raise ValidationError(f"BlueStacks executable is missing: {executable}")
    if bundle_id != DESKTOP_ID and not image_dir.is_dir():
        raise ValidationError(
            f"bundle is not the BlueStacks player (image directory missing): {app}"
        )
    return version, bundle_id, executable


def _app_candidates(explicit: Optional[Path]) -> List[Path]:
    configured = explicit or os.environ.get("BSR_APP")
    if configured:
        return [Path(configured).expanduser().resolve()]
    candidates = _running_app_candidates()
    for identifier in sorted(BUNDLE_IDS | {DESKTOP_ID}):
        candidates.extend(_mdfind(f"kMDItemCFBundleIdentifier == '{identifier}'"))
    for parent in (Path("/Applications"), Path.home() / "Applications"):
        candidates.extend([parent / "BlueStacks.app", parent / "BlueStacks Desktop.app"])
    return [path for path in _unique_paths(candidates) if path.is_dir()]


def discover_app(explicit: Optional[Path] = None) -> Tuple[Path, str, Path]:
    matches = []
    for app in _app_candidates(explicit):
        try:
            version, _, executable = _read_bundle(app)
        except ValidationError:
            if explicit or os.environ.get("BSR_APP"):
                raise
            continue
        matches.append((app, version, executable))
    if len(matches) != 1:
        raise DiscoveryError("Expected one BlueStacks player. Select an installation with --app.")
    return matches[0]


def _desktop_runtime(launcher: Path) -> Path:
    # Read the installer-generated literal. Never source or evaluate a launcher.
    if launcher.stat().st_size > 65536:
        raise DiscoveryError("Unrecognized Desktop launcher format")
    match = re.findall(r'(?m)^ROOT="(/[^"$\x60\\\r\n]+)"$', launcher.read_text(encoding="utf-8"))
    if len(match) != 1:
        raise DiscoveryError("Cannot determine the Desktop runtime from the launcher")
    runtime = Path(match[0])
    player = runtime / "bin" / "player"
    if (runtime.resolve() != runtime or not player.is_file() or player.is_symlink()
            or not os.access(player, os.X_OK) or not (runtime / "guest-image").is_file()):
        raise DiscoveryError("The Desktop runtime is missing or does not match the launcher")
    return runtime


def discover_initrd(runtime: Path, data_dir: Optional[Path] = None) -> Path:
    img_dir = runtime / "img"
    supported = []
    for candidate in sorted(img_dir.glob("initrd*.img")):
        if not candidate.is_file() or candidate.resolve() != candidate:
            continue
        try:
            inspect_initrd(candidate.read_bytes())
            supported.append(candidate)
        except ValidationError:
            continue
    if len(supported) > 1:
        processes = run(["/bin/ps", "-axo", "command="], check=False).stdout or ""
        evidence = "\n".join(line for line in processes.splitlines() if line.startswith(str(runtime) + "/"))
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


def discover_adb(runtime: Path) -> Path:
    macos = runtime / "MacOS"
    candidates = sorted(
        (path for path in macos.iterdir() if path.is_file() and "adb" in path.name.lower()),
        key=lambda path: (path.name.lower() not in {"hd-adb", "hd-adb.exe"}, path.name),
    )
    for candidate in candidates:
        if candidate.is_symlink() or not os.access(candidate, os.X_OK):
            continue
        result = run([candidate, "version"], check=False, timeout=5)
        if "Android Debug Bridge" in (result.stdout or ""):
            return candidate
    raise DiscoveryError(f"BlueStacks' bundled ADB executable was not found in {macos}")


def discover_aapt(runtime: Path) -> Path:
    macos = runtime / "MacOS"
    candidates = sorted(
        path
        for path in macos.iterdir()
        if path.is_file() and not path.is_symlink() and "aapt" in path.name.casefold() and os.access(path, os.X_OK)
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


def _air_data(conf: Path) -> Path:
    config = BlueStacksConfig(conf)
    engine = conf.parent / "Engine"
    if not engine.is_dir() or engine.is_symlink():
        raise DiscoveryError(f"Missing Air Engine beside {conf}")
    if any(k.startswith("bst.instance.") and k.endswith(".enable_adb_access")
           for k in config.values) and "bst.enable_adb_access" not in config.values:
        raise DiscoveryError("This is a Desktop machine template, not an Air data folder")
    if ("bst.enable_adb_access" not in config.values
            and not any(k.startswith("bst.instance.") and k.endswith(".adb_port")
                        and (engine / k.split(".")[2] / "data.qcow2").is_file()
                        for k in config.values)):
        raise DiscoveryError(f"Expected an Air configuration and Engine: {conf}")
    return conf.parent.resolve()


def discover_data_dir(explicit: Optional[Path] = None) -> Path:
    configured = explicit or os.environ.get("BSR_DATA_DIR")
    if configured:
        path = Path(configured).expanduser()
        return _air_data(path if path.name == "bluestacks.conf" else path / "bluestacks.conf")
    valid = []
    for conf in _conf_candidates():
        try:
            valid.append(_air_data(conf))
        except (OSError, ValueError, ValidationError, DiscoveryError):
            continue
    valid = _unique_paths(valid)
    if not valid:
        raise DiscoveryError("BlueStacks Air data was not found. Launch Air once.")
    if len(valid) != 1:
        raise DiscoveryError("Multiple Air data folders found. Specify --data-dir.")
    return valid[0]


@dataclass(frozen=True)
class Installation:
    app: Path
    product: str
    layout: Optional[BlueStacksLayout] = None
    error: str = ""


def _pair(app: Path, version: str, launcher: Path, product: str,
          data_dir: Optional[Path]) -> BlueStacksLayout:
    instances = None
    if product == "desktop":
        runtime = _desktop_runtime(launcher)
        executable = runtime / "bin" / "player"
        root = SHARED_SUPPORT / runtime.name
        if data_dir:
            supplied = data_dir.parent if data_dir.name == "bluestacks.conf" else data_dir
            if supplied.expanduser().resolve() != root.resolve():
                raise DiscoveryError("Desktop data folder does not match its runtime")
        conf = BlueStacksConfig(root / "bluestacks.conf")
        image = (runtime / "guest-image").read_text(encoding="utf-8").strip()
        if (not NAME_RE.fullmatch(image) or "bst.enable_adb_access" in conf.values
                or not any(k.startswith(f"bst.instance.{image}.") for k in conf.values)):
            raise DiscoveryError("Desktop guest image and machine configuration disagree")
        instances = Path.home() / "Library" / "Application Support" / runtime.name / "instances"
        logs = Path.home() / "Library" / "Logs" / runtime.name
    else:
        runtime = app / "Contents"
        executable = launcher
        root = discover_data_dir(data_dir)
        logs = root / "Logs"
    if root.is_symlink() or (root / "bluestacks.conf").is_symlink():
        raise DiscoveryError("Refusing a redirected configuration")
    return BlueStacksLayout(
        app=app, version=version, executable=executable, adb=discover_adb(runtime),
        aapt=discover_aapt(runtime), initrd=discover_initrd(runtime, root),
        data_dir=root, conf=root / "bluestacks.conf", player_log=logs / "Player.log",
        product=product, instances_dir=instances,
    )


def discover_installations(
    *, app: Optional[Path] = None, data_dir: Optional[Path] = None,
    product: Optional[str] = None,
) -> List[Installation]:
    supplied = data_dir or os.environ.get("BSR_DATA_DIR")
    if supplied:
        data_dir = Path(supplied).expanduser()
    candidates = []
    for path in _app_candidates(app):
        try:
            version, identifier, launcher = _read_bundle(path)
        except (ValidationError, OSError) as exc:
            if app or os.environ.get("BSR_APP"):
                raise DiscoveryError(str(exc)) from exc
            continue
        kind = "desktop" if identifier == DESKTOP_ID else "air"
        if not product or product == kind:
            candidates.append((path, version, launcher, kind))
    if not candidates:
        raise DiscoveryError("No matching BlueStacks player found. Install and launch it once.")
    results = []
    for path, version, launcher, kind in candidates:
        try:
            if sum(c[3] == kind for c in candidates) > 1:
                raise DiscoveryError(f"Multiple {kind} players found. Specify --app.")
            layout = _pair(path, version, launcher, kind, data_dir)
            results.append(Installation(path, kind, layout))
        except (OSError, ValueError, BlueStacksRootError) as exc:
            results.append(Installation(path, kind, error=str(exc)))
    return results


def discover_layout(
    *, app: Optional[Path] = None, data_dir: Optional[Path] = None,
    product: Optional[str] = None,
) -> BlueStacksLayout:
    found = discover_installations(app=app, data_dir=data_dir, product=product)
    if len(found) != 1:
        raise DiscoveryError("Select one installation with --product air or --product desktop.")
    if not found[0].layout:
        raise DiscoveryError(found[0].error)
    return found[0].layout


def _int_or_none(value: Optional[str]) -> Optional[int]:
    try:
        result = int(value or "")
        return result if 1 <= result <= 65535 else None
    except ValueError:
        return None


def discover_instances(layout: BlueStacksLayout) -> List[Instance]:
    root = layout.instance_root
    if not root.is_dir() or root.is_symlink():
        raise DiscoveryError(f"Launch {layout.title} once to initialize its instance folder.")
    instances = []
    for directory in sorted(root.iterdir()):
        image = directory / "data.qcow2"
        if not image.is_file():
            continue
        name = directory.name
        path = layout.instance_conf(name)
        if (not NAME_RE.fullmatch(name) or image.is_symlink() or directory.is_symlink() or path.is_symlink()
                or not path.is_file()):
            raise DiscoveryError(f"Unsafe or unpaired instance disk: {directory}")
        config = BlueStacksConfig(path)
        prefix = f"bst.instance.{name}."
        if not any(key.startswith(prefix) for key in config.values):
            raise DiscoveryError(f"Missing configuration for {name} next to its data disk")
        if layout.product == "desktop" and any(
            k.startswith("bst.instance.") and not k.startswith(prefix) for k in config.values
        ):
            raise DiscoveryError(f"Conflicting instance settings in {path}")
        log = directory / "qvirt.log"
        instances.append(Instance(
            name=name,
            display_name=config.get(prefix + "display_name", name) or name,
            adb_port=_int_or_none(config.get(prefix + "adb_port")),
            runtime_adb_port=_int_or_none(config.get(prefix + "status.adb_port")),
            data_image=image,
            last_used=max(image.stat().st_mtime, log.stat().st_mtime if log.is_file() else 0),
            abi_list=config.get(prefix + "abi_list", "") or "",
        ))
    if not instances:
        raise DiscoveryError(f"No initialized {layout.title} instances. Launch one once.")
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
    if len(instances) != 1:
        raise DiscoveryError("Multiple instances found. Specify --instance.")
    return instances[0]
