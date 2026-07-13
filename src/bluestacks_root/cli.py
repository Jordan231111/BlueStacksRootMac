from __future__ import annotations

import argparse
import hashlib
from importlib import resources
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Optional, Sequence

from . import __version__
from .config import BlueStacksConfig
from .discovery import discover_instances, discover_layout
from .errors import BlueStacksRootError, DiscoveryError, ValidationError
from .initrd import is_patched, sha256
from .payload import extract_magisk
from .pipeline import Pipeline
from .state import StateStore


REPO_ROOT = Path(__file__).resolve().parents[2]
APK_NAME = "MagiskMyStableBuild.apk"


def default_magisk_apk() -> Path:
    """Resolve an adjacent override, source asset, or embedded one-file payload."""

    adjacent = sorted(Path(sys.argv[0]).expanduser().resolve().parent.glob("Magisk*.apk"))
    if len(adjacent) > 1:
        raise ValidationError(
            "multiple adjacent Magisk APK overrides were found; keep one or pass --apk"
        )
    if adjacent:
        return adjacent[0]

    source_asset = REPO_ROOT / "assets" / APK_NAME
    if source_asset.is_file():
        return source_asset

    try:
        payload = resources.files("bluestacks_root._bundled").joinpath(APK_NAME).read_bytes()
    except (AttributeError, FileNotFoundError, ModuleNotFoundError):
        try:
            payload = resources.read_binary("bluestacks_root._bundled", APK_NAME)
        except (FileNotFoundError, ModuleNotFoundError) as exc:
            raise ValidationError(
                "the bundled Magisk APK is unavailable; pass an explicit --apk path"
            ) from exc

    digest = hashlib.sha256(payload).hexdigest()
    cache = Path.home() / "Library" / "Caches" / "BlueStacksRootMac"
    cache.mkdir(parents=True, exist_ok=True)
    os.chmod(cache, 0o700)
    target = cache / f"Magisk-{digest}.apk"
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return target

    fd, name = tempfile.mkstemp(prefix=".payload-", suffix=".apk", dir=cache)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise ValidationError("materialized Magisk APK failed its SHA-256 check")
    return target


def _path(value: str) -> Path:
    return Path(value).expanduser()


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="blueStackRoot.command",
        description="Root BlueStacks Air with per-instance Magisk and verified rollback.",
    )
    result.add_argument("--version", action="version", version=__version__)
    result.add_argument("--app", type=_path, help="explicit BlueStacks.app path")
    result.add_argument("--data-dir", type=_path, help="folder containing bluestacks.conf")
    result.add_argument("--state-dir", type=_path, help="backup/state folder")
    result.add_argument("--timeout", type=int, default=300, help="boot timeout in seconds")
    sub = result.add_subparsers(dest="command")

    doctor = sub.add_parser("doctor", help="validate discovery and compatibility without changes")
    doctor.add_argument("--apk", type=_path)
    sub.add_parser("list", help="list initialized instances")
    sub.add_parser("status", help="show host/instance root state")
    for name in ("root", "unroot", "verify"):
        command = sub.add_parser(name)
        command.add_argument("--instance", help="internal or display instance name")
        if name == "root":
            command.add_argument("--apk", type=_path)
        if name != "verify":
            command.add_argument("--yes", action="store_true")
    scrub = sub.add_parser("full-scrub", help="unroot every instance and restore host initramfs")
    scrub.add_argument("--yes", action="store_true")
    return result


def _confirm(prompt: str) -> bool:
    try:
        return input(prompt + " [y/N] ").strip().casefold() in {"y", "yes"}
    except EOFError:
        return False


def _print_layout(layout) -> None:
    print(f"BlueStacks : {layout.app}")
    print(f"Version    : {layout.version}")
    print(f"Data       : {layout.data_dir}")
    print(f"Initramfs  : {layout.initrd}")
    print(f"ADB        : {layout.adb}")


def _list(layout) -> None:
    instances = discover_instances(layout)
    now = time.time()
    print("Instances:")
    for item in instances:
        age = max(0, int(now - item.last_used))
        port = item.runtime_adb_port or item.adb_port or "dynamic"
        print(
            f"  {item.name:<24} {item.display_name:<28} "
            f"adb={port} abi={item.abi_list or 'unknown'} last-used={age}s ago"
        )


def _choose_instance(instances, action: str):
    if len(instances) == 1:
        return instances[0]
    print(f"\nChoose an instance to {action} (Enter = cancel):")
    for index, item in enumerate(instances, 1):
        print(f"  {index}. {item.display_name} ({item.name})")
    try:
        value = input("Instance > ").strip()
    except EOFError:
        return None
    if not value:
        return None
    try:
        index = int(value)
    except ValueError:
        index = 0
    if not 1 <= index <= len(instances):
        print("Invalid instance selection.")
        return None
    return instances[index - 1]


def _status(layout, state: StateStore) -> None:
    _print_layout(layout)
    patched = is_patched(layout.initrd.read_bytes())
    print(f"Host hook   : {'installed' if patched else 'factory'}")
    print(f"Initrd SHA  : {sha256(layout.initrd.read_bytes())}")
    saved = state.load().get("instances", {})
    conf = BlueStacksConfig(layout.conf)
    for item in discover_instances(layout):
        recorded = saved.get(item.name, {}).get("rooted")
        recorded_text = "rooted" if recorded is True else "clean" if recorded is False else "unknown"
        built_in = conf.get(f"bst.instance.{item.name}.enable_root_access", "missing")
        print(
            f"  {item.name}: recorded={recorded_text}; "
            f"BlueStacks-root={built_in}"
        )


def interactive(args) -> int:
    while True:
        layout = discover_layout(app=args.app, data_dir=args.data_dir)
        instances = discover_instances(layout)
        selected = instances[0]
        print("\nblueStackRoot for macOS")
        print(f"BlueStacks {layout.version} | latest instance: {selected.display_name} ({selected.name})")
        print("  1. Root an instance with Magisk")
        print("  2. Unroot an instance")
        print("  3. Verify an instance")
        print("  4. Full host scrub (all instances)")
        print("  5. List/status")
        print("  0. Exit")
        try:
            choice = input("Enter option > ").strip()
        except EOFError:
            return 0
        pipeline = Pipeline(layout, StateStore(args.state_dir), timeout=args.timeout)
        if choice == "0":
            return 0
        if choice == "1":
            target = _choose_instance(instances, "root")
            if target and _confirm(f"Root {target.name}?"):
                pipeline.root(target.name, default_magisk_apk())
        elif choice == "2":
            target = _choose_instance(instances, "unroot")
            if target and _confirm(f"Unroot {target.name}?"):
                pipeline.unroot(target.name)
        elif choice == "3":
            target = _choose_instance(instances, "verify")
            if target:
                pipeline.verify(target.name)
        elif choice == "4" and _confirm("Unroot every instance and restore the host initramfs?"):
            pipeline.full_scrub()
        elif choice == "5":
            _status(layout, StateStore(args.state_dir))
            _list(layout)
        else:
            print("No action taken.")


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parser().parse_args(argv)
    try:
        if not args.command:
            return interactive(args)
        layout = discover_layout(app=args.app, data_dir=args.data_dir)
        state = StateStore(args.state_dir)
        pipeline = Pipeline(layout, state, timeout=args.timeout)
        if args.command == "doctor":
            _print_layout(layout)
            _list(layout)
            # Parsing the installed image is the compatibility gate.
            patched = is_patched(layout.initrd.read_bytes())
            payload = extract_magisk(args.apk or default_magisk_apk(), layout.aapt)
            print(f"Payload     : {payload.package_name} ({payload.apk_sha256})")
            print(f"Compatibility: PASS ({'managed hook installed' if patched else 'factory initramfs'})")
        elif args.command == "list":
            _list(layout)
        elif args.command == "status":
            _status(layout, state)
        elif args.command == "root":
            if not args.yes and not _confirm("Proceed with backed-up BlueStacks initramfs patch + root?"):
                return 0
            pipeline.root(args.instance, args.apk or default_magisk_apk())
        elif args.command == "unroot":
            if not args.yes and not _confirm("Remove Magisk from the selected instance?"):
                return 0
            pipeline.unroot(args.instance)
        elif args.command == "verify":
            pipeline.verify(args.instance)
        elif args.command == "full-scrub":
            if not args.yes and not _confirm("Unroot every instance and restore the host initramfs?"):
                return 0
            pipeline.full_scrub()
        return 0
    except KeyboardInterrupt:
        print("\n[!] Interrupted; no further changes were made.", file=sys.stderr)
        return 130
    except (BlueStacksRootError, BlockingIOError) as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
