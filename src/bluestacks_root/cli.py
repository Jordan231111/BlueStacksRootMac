from __future__ import annotations

import argparse
import hashlib
from importlib import resources
import os
from pathlib import Path
import sys
import tempfile
import json
from typing import Optional, Sequence

from . import __version__
from .engine import Target, execute, inventory, resolve_target
from .errors import BlueStacksRootError, DiscoveryError, ValidationError


REPO_ROOT = Path(__file__).resolve().parents[2]
APK_NAME = "MagiskMyStableBuild.apk"


def default_magisk_apk(*, bundled_only: bool = False) -> Path:
    """Resolve an adjacent override, source asset, or embedded one-file payload."""

    adjacent = sorted(Path(sys.argv[0]).expanduser().resolve().parent.glob("Magisk*.apk"))
    if bundled_only:
        adjacent = []
    if len(adjacent) > 1:
        raise ValidationError(
            "multiple adjacent Magisk APK overrides were found; keep one or pass --apk"
        )
    if adjacent:
        return adjacent[0]

    if getattr(sys, "frozen", False):
        asset = Path(__file__).parent / "_bundled" / APK_NAME
        if not asset.is_file():
            raise ValidationError("The embedded Magisk APK is missing")
        return asset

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
        description="Manage BlueStacks instances with verified rollback on macOS.",
    )
    result.add_argument("--version", action="version", version=__version__)
    result.add_argument("--product", choices=("air", "desktop"), help="select a BlueStacks product")
    result.add_argument("--events", action="store_true", help="stream versioned JSON events")
    result.add_argument("--native", action="store_true", help="ask macOS for administrator approval")
    result.add_argument("--snapshot", help="require this inventory snapshot before proceeding")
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
        command.add_argument("--yes", action="store_true")
    scrub = sub.add_parser("full-scrub", help="unroot every instance and restore host initramfs")
    scrub.add_argument("--yes", action="store_true")
    return result


def _confirm(prompt: str) -> bool:
    try:
        return input(prompt + " [y/N] ").strip().casefold() in {"y", "yes"}
    except EOFError:
        return False



class Output:
    def __init__(self, events: bool):
        self.events = events

    def emit(self, kind: str, **values) -> None:
        if self.events:
            print(json.dumps({"schema": 1, "event": kind, **values}), flush=True)

    def log(self, message: str) -> None:
        if self.events:
            self.emit("log", message=message)
        else:
            print(message, flush=True)

    def phase(self, name: str, message: str) -> None:
        if self.events:
            self.emit("progress", phase=name, message=message)
        else:
            self.log(f"==== {name.upper()} ({message}) ====")

    def report(self, targets: list[Target], issues: list[str], command: str) -> None:
        if self.events:
            self.emit("inventory", targets=[t.report for t in targets], issues=issues)
            return
        current = None
        for target in targets:
            item = target.report
            if current != target.layout.identity:
                current = target.layout.identity
                print(f"\n{item['title']} {item['version']}  [{item['product']}]")
                if command != "list":
                    for label, key in (("App", "app"), ("Image", "image"), ("State", "state")):
                        print(f"  {label:<9} {item[key]}")
                    print(f"  SHA-256   {item['imageHash']}")
                    print(f"  Hook      {'managed' if item['managed'] else 'factory'}")
                    if item["payloadHash"]:
                        print(f"  APK       {item['payloadHash']}")
                        print("  Structural checks passed")
                    if item["differentPayload"]:
                        print("  Unroot instances using the previous Magisk build before upgrading.")
                    if item["backupDiscarded"]:
                        print("  Factory backup deleted. Full restore is unavailable.")
                    if item["recovery"]:
                        print("  An operation was interrupted. Review recovery before continuing.")
            recorded = {True: "rooted", False: "clean", None: "unknown"}[item["recorded"]]
            print(f"  {item['name']}  {item['display']}  adb={item['port'] or 'dynamic'} "
                  f"abi={item['abi'] or 'unknown'}  recorded={recorded} "
                  f"built-in-root={int(item['builtInRoot'])}")
        for issue in issues:
            print(f"[!] {issue}", file=sys.stderr)


def _scan(args, apk: Optional[Path]):
    return inventory(product=args.product, app=args.app, data_dir=args.data_dir,
                     state_dir=args.state_dir, apk=apk)


def _perform(args, out: Output, target: Target, action: str, apk: Path) -> int:
    r = target.report
    if args.snapshot and args.snapshot != r["snapshot"]:
        raise ValidationError("The installation changed. Refresh before starting.")
    if args.events and (not args.yes or not args.snapshot):
        raise ValidationError("Event-mode operations require --yes and a confirmed --snapshot")
    label = f"{target.layout.title} / {target.instance.display_name} ({target.instance.name})"
    if action == "full-scrub":
        prompt = f"Remove Magisk and its modules from ALL {target.layout.title} instances and restore the original shared images?"
    else:
        prompt = f"{action.capitalize()} {label}? This restarts the selected instance."
        if action == "root":
            prompt += " The vendor su, if present, will be removed from the shared system image for all instances."
    direct_verify = action == "verify" and args.command == "verify"
    if not args.yes and not direct_verify and not _confirm(prompt):
        return 0
    result = execute(target, action, apk, timeout=args.timeout, log=out.log, progress=out.phase,
                     native=args.native)
    out.emit("result", **result)
    return 0


def interactive(args) -> int:
    out = Output(False)
    args.yes = False
    while True:
        apk = default_magisk_apk()
        targets, issues = _scan(args, apk)
        print("\nBlueStacks Root")
        if not targets:
            raise DiscoveryError(" ".join(issues))
        choices = [(t, t.report["action"]) for t in targets]
        more = []
        seen = set()
        for t in targets:
            if t.report["canUnroot"]:
                more.extend([(t, "unroot"), (t, "root")])
            if t.report["canRestore"] and t.layout.identity not in seen:
                more.append((t, "full-scrub"))
                seen.add(t.layout.identity)
        for index, (t, action) in enumerate(choices + more, 1):
            label = t.layout.title
            if action != "full-scrub":
                label += f" / {t.instance.display_name} ({t.instance.name})"
            print(f"  {index}. {action.capitalize()} {label}")
        print("  D. Diagnostics    Q. Quit")
        try:
            choice = input("Select > ").strip().lower()
        except EOFError:
            return 0
        if choice in {"0", "q", ""}:
            return 0
        if choice == "d":
            out.report(targets, issues, "doctor")
            continue
        if not choice.isdecimal() or not 1 <= int(choice) <= len(choices + more):
            print("Invalid selection.")
            continue
        target, action = (choices + more)[int(choice) - 1]
        if action == "review":
            out.report([target], issues, "doctor")
        else:
            _perform(args, out, target, action, apk)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parser().parse_args(argv)
    out = Output(args.events)
    try:
        if not args.command:
            if args.events:
                raise ValidationError("Choose a command for event output.")
            return interactive(args)
        command = args.command
        apk = None
        if command not in {"list", "status"}:
            apk = getattr(args, "apk", None) or default_magisk_apk(bundled_only=args.events)
        targets, issues = _scan(args, apk)
        if command in {"doctor", "list", "status"}:
            out.report(targets, issues, command)
            return int(not targets or bool(issues))
        if issues and not targets:
            raise DiscoveryError(" ".join(issues))
        if issues and not (args.product or args.app):
            raise DiscoveryError("Another installation is unresolved. Specify --product or --app.")
        target = resolve_target(targets, getattr(args, "instance", None), command == "full-scrub")
        return _perform(args, out, target, command, apk)
    except (KeyboardInterrupt, BlueStacksRootError, OSError, ValueError) as exc:
        message = str(exc) or "Operation interrupted. Check recovery status."
        if isinstance(exc, BlockingIOError):
            message = "Another operation is running for this installation."
        if args.events:
            out.emit("error", message=message)
        else:
            print(f"[!] {message}", file=sys.stderr)
        return 130 if isinstance(exc, KeyboardInterrupt) else 1


if __name__ == "__main__":
    raise SystemExit(main())
