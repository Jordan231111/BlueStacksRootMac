"""Shared read-only inventory, confirmation identity and operation dispatch."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .config import BlueStacksConfig
from .discovery import discover_installations, discover_instances
from .errors import BlueStacksRootError, DiscoveryError, ValidationError
from .initrd import EARLY_HOOK, MAGISK_BOOT, inspect_initrd, is_patched, patch_initrd, sha256
from .models import BlueStacksLayout, Instance
from .payload import extract_magisk
from .pipeline import Pipeline
from .state import StateStore, file_sha256


@dataclass
class Target:
    layout: BlueStacksLayout
    instance: Instance
    store: StateStore
    report: Dict


def _fingerprint(layout: BlueStacksLayout, instances: List[Instance], image: str,
                 state: Dict, payload: str) -> str:
    # Ignore runtime timestamps/ports, which may legitimately change on startup.
    disks = []
    for instance in sorted(instances, key=lambda item: item.name):
        info = instance.data_image.stat()
        settings = BlueStacksConfig(layout.instance_conf(instance.name))
        disks.append([instance.name, instance.display_name, instance.abi_list,
                      info.st_dev, info.st_ino, settings.get(layout.adb_key(instance.name)),
                      settings.get(f"bst.instance.{instance.name}.enable_root_access")])
    machine = BlueStacksConfig(layout.conf)
    root = layout.initrd.parent / "Root.qcow2"
    system = None
    if root.exists():
        attr = root.lstat()
        system = (attr.st_dev, attr.st_ino, attr.st_size, attr.st_mtime_ns)
    snapshot = [layout.identity, layout.version, disks, image, system, state, payload,
                machine.get("bst.feature.rooting"), machine.get("bst.enable_adb_remote_access")]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def inspect_installation(layout: BlueStacksLayout, store: StateStore,
                         apk: Optional[Path]) -> List[Target]:
    instances = discover_instances(layout)
    state = store.load()
    contents = layout.initrd.read_bytes()
    managed = is_patched(contents)
    digest = sha256(contents)
    payload_hash = ""
    if apk:
        payload = extract_magisk(apk, layout.aapt)
        patch_initrd(contents, payload)  # Full structural dry run in memory.
        payload_hash = payload.apk_sha256
    snapshot = _fingerprint(layout, instances, digest, state, payload_hash)
    machine = BlueStacksConfig(layout.conf)
    recovery = bool(state.get("transaction"))
    baseline = state.get("initrd", {})
    staged = state.get("transaction", {}).get("initrd")
    if isinstance(staged, dict) and staged.get("patched_sha256") == digest:
        baseline = staged
    # A deliberate purge retains just the identity of a verified installation.
    # Missing or damaged backups without this explicit marker still fail closed.
    discarded = baseline.get("backup_discarded") is True and not baseline.get("backup")
    if managed and layout.product == "desktop" and (
        (not discarded and not baseline.get("backup")) or baseline.get("patched_sha256") != digest
        or baseline.get("path") != str(layout.initrd)
    ):
        raise ValidationError("This Desktop image has no matching recovery record. Check the backup folder.")
    if managed and baseline.get("patched_sha256") and baseline["patched_sha256"] != digest:
        raise ValidationError("Installed image differs from its recovery record. Review the installation.")
    if managed and baseline.get("backup"):
        original = Path(baseline["backup"])
        if (original.is_symlink() or not original.is_file()
                or original.parent != store.root / "backups"
                or file_sha256(original) != baseline.get("base_sha256")
                or is_patched(original.read_bytes())):
            raise ValidationError("The recorded factory backup is missing or damaged.")
    if layout.product == "desktop" and (
        machine.require("bst.feature.rooting") != "0"
        or machine.require("bst.enable_adb_remote_access") != "0"
    ):
        raise ValidationError("Disable built-in root and remote debugging in Desktop first.")
    different_payload = bool(
        managed and payload_hash and baseline.get("payload_sha256")
        and baseline["payload_sha256"] != payload_hash
        and any(item.get("rooted") for item in state["instances"].values())
    )
    needs_cleanup = False
    if managed:
        archive, _ = inspect_initrd(contents)
        early = archive.require("boot/bsr/early.sh").data
        normalized = re.sub(rb"/init\.[A-Za-z][A-Za-z0-9_-]*\.rc", b"/init.bst.rc", early)
        needs_cleanup = (normalized != EARLY_HOOK or
                         archive.require("boot/bsr/magisk_boot.sh").data != MAGISK_BOOT)
    targets = []
    for instance in instances:
        config = BlueStacksConfig(layout.instance_conf(instance.name))
        adb = config.require(layout.adb_key(instance.name))
        built_in = config.require(f"bst.instance.{instance.name}.enable_root_access")
        if adb not in {"0", "1"} or built_in not in {"0", "1"}:
            raise ValidationError(f"Unrecognized settings for {instance.name}")
        if instance.abi_list and instance.abi_list.split(",")[0].strip() not in {"arm64", "arm64-v8a"}:
            raise ValidationError(f"Unsupported architecture for {instance.name}: {instance.abi_list}")
        record = state["instances"].get(instance.name, {})
        recorded = record.get("rooted")
        if recorded is not None and not isinstance(recorded, bool):
            raise ValidationError("Unrecognized instance recovery status")
        action = "verify" if managed and recorded is True and not needs_cleanup else "root"
        if recovery or different_payload:
            action = "review"
        targets.append(Target(layout, instance, store, {
            "product": layout.product, "title": layout.title, "version": layout.version,
            "app": str(layout.app), "name": instance.name, "display": instance.display_name,
            "id": f"{layout.identity}/{instance.name}", "snapshot": snapshot,
            "image": str(layout.initrd), "imageHash": digest, "managed": managed,
            "payloadHash": payload_hash, "data": str(instance.data_image),
            "configuration": str(config.path), "state": str(store.root),
            "abi": instance.abi_list, "port": instance.runtime_adb_port or instance.adb_port,
            "adbEnabled": adb == "1", "builtInRoot": built_in == "1" or machine.get("bst.feature.rooting") == "1",
            "recorded": recorded, "lastVerified": record.get("verified_at") if recorded else None,
            "action": action, "recovery": recovery,
            "canRestore": (managed or recovery) and not discarded,
            "backupDiscarded": discarded, "differentPayload": different_payload,
            "canUnroot": managed and not recovery and recorded is not False,
        }))
    return targets


def inventory(*, product: Optional[str] = None, app: Optional[Path] = None,
              data_dir: Optional[Path] = None, state_dir: Optional[Path] = None,
              apk: Optional[Path] = None) -> tuple[List[Target], List[str]]:
    targets: List[Target] = []
    issues: List[str] = []
    for candidate in discover_installations(product=product, app=app, data_dir=data_dir):
        try:
            if not candidate.layout:
                raise DiscoveryError(candidate.error)
            store = StateStore(state_dir, layout=candidate.layout)
            targets.extend(inspect_installation(candidate.layout, store, apk))
        except (BlueStacksRootError, OSError, ValueError) as exc:
            issues.append(f"{candidate.app.name}: {exc}")
    return sorted(targets, key=lambda t: (t.layout.product, t.instance.name)), issues


def resolve_target(targets: List[Target], name: Optional[str], full: bool = False) -> Target:
    if not targets:
        raise DiscoveryError("No compatible installations were found.")
    if full:
        if len({t.layout.identity for t in targets}) != 1:
            raise DiscoveryError("Select a single installation with --product for full restore.")
        return targets[0]
    matches = [t for t in targets if not name or t.instance.name == name
               or t.instance.display_name.casefold() == name.casefold()]
    if len(matches) != 1:
        raise DiscoveryError("Choose one matching instance with --product and --instance.")
    return matches[0]


def execute(target: Target, command: str, apk: Path, *, timeout: int = 300,
            log: Callable = print, progress: Optional[Callable] = None,
            native: bool = False) -> Dict:
    layout = target.layout
    instance = target.instance

    def check_confirmation() -> None:
        fresh = inspect_installation(layout, target.store, apk)
        selected = next((t for t in fresh if t.instance.name == instance.name), None)
        if not selected or selected.report["snapshot"] != target.report["snapshot"]:
            raise ValidationError("The selected installation changed. Refresh and confirm again.")

    pipeline = Pipeline(layout, target.store, timeout=timeout, log=log,
                        native_authorization=native,
                        progress=progress, preflight=check_confirmation)
    result = None
    if command == "root":
        result = pipeline.root(instance.name, apk)
    elif command == "verify":
        result = pipeline.verify(instance.name)
    elif command == "unroot":
        pipeline.unroot(instance.name)
    elif command == "full-scrub":
        pipeline.full_scrub()
    else:
        raise ValidationError(f"Unknown action: {command}")
    return {"action": command, "id": target.report["id"], "verified": True,
            "magisk": result.magisk_version if result else None,
            "imageHash": file_sha256(layout.initrd)}
