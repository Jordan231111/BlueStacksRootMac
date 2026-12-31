"""Faithful Prep -> Data -> Clean -> Finalize -> Verify orchestration."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
import os
import re
import shutil
import time
from typing import Dict, Iterator, List, Optional, Tuple

from .adb import AdbSession
from .config import BlueStacksConfig
from .discovery import discover_instances, select_instance
from .errors import BlueStacksRootError, CommandError, ValidationError
from .initrd import desktop_init_import, is_patched, patch_initrd, sha256, unpatch_initrd
from .lifecycle import stop, processes
from .models import BlueStacksLayout, Instance
from .payload import MagiskPayload, extract_magisk, validate_package_name
from .state import StateStore, SystemChange, file_sha256, privileged_replace
from .system_image import inspect_qcow, stage_cleanup


ROOT_REQUEST = "/data/local/tmp/.bsr_root_request"
UNROOT_REQUEST = "/data/local/tmp/.bsr_unroot_request"
UNROOT_DONE = "/data/local/tmp/.bsr_unroot_done"
ROOT_FLAG = "/data/adb/.bsr_root"
DEFAULT_MAGISK_PACKAGE = "io.github.jordan231111.magisk"


@dataclass(frozen=True)
class VerifyResult:
    serial: str
    magisk_version: str
    su_id: str
    su_inventory: str
    package_path: str


class Pipeline:
    def __init__(
        self,
        layout: BlueStacksLayout,
        state: StateStore,
        *,
        timeout: int = 300,
        log=print,
        native_authorization: bool = False,
        preflight=None,
        progress=None,
    ):
        self.layout = layout
        self.state = state
        self.timeout = timeout
        self.log = log
        self.native_authorization = native_authorization
        self.preflight = preflight
        self.progress = progress
        self.init_import = "/init.bst.rc"
        self.vendor_hash: Optional[str] = None
        self._manager_touched = False

    def _phase(self, name: str, detail: str) -> None:
        if self.progress:
            self.progress(name, detail)
        else:
            self.log(f"==== {name.upper()} ({detail}) ====")

    @contextmanager
    def _operation(self, *, recovery: bool = False) -> Iterator[None]:
        with self.state.lock():
            if self.preflight:
                self.preflight()
            if self.state.load().get("transaction") and not recovery:
                raise ValidationError("An operation was interrupted. Review recovery before continuing.")
            yield

    def _config_for_operation(self, instance: Instance) -> Tuple[BlueStacksConfig, Dict[str, str]]:
        config = BlueStacksConfig(self.layout.instance_conf(instance.name))
        if self.layout.product == "desktop":
            machine = BlueStacksConfig(self.layout.conf)
            if machine.get("bst.feature.rooting") != "0" or machine.get("bst.enable_adb_remote_access") != "0":
                raise ValidationError("Disable built-in root and remote debugging in Desktop first.")
        updates = config.root_updates(instance.name, False)
        updates[self.layout.adb_key(instance.name)] = "1"
        snapshot = config.snapshot(updates)
        config.set_many(updates)
        return config, snapshot

    def _restore_adb(self, instance: Instance, snapshot: Dict[str, str]) -> None:
        key = self.layout.adb_key(instance.name)
        if snapshot[key] != "1":
            stop(self.layout, instance)
            BlueStacksConfig(self.layout.instance_conf(instance.name)).set_many({key: snapshot[key]})
            self.log("[+] Restored the prior ADB setting")

    @contextmanager
    def _connection(self, instance: Instance) -> Iterator[None]:
        stop(self.layout, instance)
        _, snapshot = self._config_for_operation(instance)
        try:
            yield
        finally:
            self._restore_adb(instance, snapshot)

    def _replace(self, path: Path, digest: str, before: str, backup: Path,
                 operation: str = "install", system: Optional[SystemChange] = None) -> None:
        if processes(self.layout):
            raise ValidationError("The selected installation restarted. The boot image was not replaced.")
        privileged_replace(path, self.layout.initrd, digest, self.log,
                           before_sha256=before, backup=backup, native=self.native_authorization,
                           product=self.layout.product, operation=operation, system=system)

    def _baseline_for_patch(
        self, current: bytes, was_patched: bool, state_data: Dict
    ) -> Tuple[bytes, Path]:
        """Return the immutable factory baseline for the current app version.

        Re-patching a managed image changes CPIO ordering/compression.  Semantically
        unpatching that image is therefore not byte-identical to the first factory
        file.  Preserve the first content-addressed backup across hook upgrades.
        """

        prior = state_data.get("initrd", {})
        same_install = (
            was_patched
            and prior.get("path") == str(self.layout.initrd)
            and prior.get("app_version") == self.layout.version
            and prior.get("base_sha256")
            and prior.get("backup")
        )
        if same_install:
            backup = Path(prior["backup"])
            expected = prior["base_sha256"]
            if not backup.is_file() or file_sha256(backup) != expected:
                raise ValidationError(
                    "the original BlueStacks initramfs backup is missing or damaged; "
                    "refusing to replace its rollback baseline"
                )
            baseline = backup.read_bytes()
            if is_patched(baseline):
                raise ValidationError("the recorded factory initramfs backup contains a hook")
            return baseline, backup

        if was_patched and self.layout.product == "desktop":
            raise ValidationError("Missing the original Desktop backup for this installation")
        baseline = unpatch_initrd(current) if was_patched else current
        return baseline, self.state.backup_bytes(baseline)

    def _restore_system(self, info: Dict) -> Optional[SystemChange]:
        disk = self.layout.initrd.parent / "Root.qcow2"
        if not info:
            return None
        if (not all(isinstance(info.get(k), str) for k in ("backup", "base_sha256", "clean_sha256"))
                or info.get("path") != str(disk) or disk.is_symlink()):
            raise ValidationError("Recovery record does not match this system disk")
        current = file_sha256(disk)
        if current == info["base_sha256"]:
            return None
        if current != info["clean_sha256"]:
            raise ValidationError("The system image changed independently. Restore stopped.")
        original = Path(info["backup"])
        if (original != self.state.root / "system" / f"{info['base_sha256']}.qcow2"
                or original.resolve() != original or file_sha256(original) != info["base_sha256"]):
            raise ValidationError("The original system image backup failed verification")
        saved = self.state.root / "system" / f"{current}.qcow2"
        if not saved.exists():
            with disk.open("rb") as src, saved.open("xb") as dst:
                shutil.copyfileobj(src, dst, 2**20)
                dst.flush()
                os.fsync(dst.fileno())
        if saved.is_symlink() or file_sha256(saved) != current:
            raise ValidationError("Could not preserve the current system image for rollback")
        return original, saved, current, info["base_sha256"]

    def _host_patch(self, payload: MagiskPayload, state_data: Dict) -> Dict:
        current = self.layout.initrd.read_bytes()
        was_patched = is_patched(current)
        patched = patch_initrd(current, payload, init_import=self.init_import)
        patched_sha = sha256(patched)
        if was_patched and current == patched and not self.vendor_hash:
            self.log("[+] Reusing the verified boot image without a host write")
            return {"reused": True, "patched_sha256": patched_sha}
        pristine, backup = self._baseline_for_patch(current, was_patched, state_data)
        previous_backup = self.state.backup_bytes(current)
        staged = self.state.stage_bytes(patched, f"initrd-{patched_sha}.img")
        change = None
        if self.vendor_hash:
            self._phase("system", "Checking and removing the BlueStacks vendor su")
            disk = self.layout.initrd.parent / "Root.qcow2"
            change = stage_cleanup(disk, self.state.root / "system", self.vendor_hash)
            state_data["transaction"]["system"] = {
                "path": str(disk), "backup": str(change[1]),
                "base_sha256": change[2], "clean_sha256": change[3],
            }
        info = {
            "app_version": self.layout.version,
            "path": str(self.layout.initrd),
            "base_sha256": sha256(pristine),
            "backup": str(backup),
            "patched_sha256": patched_sha,
            "payload_sha256": payload.apk_sha256,
            "was_patched": was_patched,
            "previous_sha256": sha256(current),
            "previous_backup": str(previous_backup),
        }
        state_data["transaction"] = {**state_data.get("transaction", {}),
                                     "phase": "installing-host-patch", "initrd": info}
        self.state.save(state_data)
        try:
            if sha256(current) != patched_sha or change:
                self._replace(staged, patched_sha, sha256(current), previous_backup, system=change)
            if change:
                state_data["system"] = state_data["transaction"]["system"]
        finally:
            if change:
                change[0].unlink(missing_ok=True)
        if not is_patched(self.layout.initrd.read_bytes()):
            raise ValidationError("installed initramfs does not contain the managed hook")
        state_data["initrd"] = {
            key: value
            for key, value in info.items()
            if key not in {"previous_sha256", "previous_backup"}
        }
        state_data["transaction"]["phase"] = "host-patched"
        self.state.save(state_data)
        return info

    def _rollback_host_transaction(self, info: Dict, system: Optional[Dict] = None) -> None:
        if info.get("reused"):
            return
        disk_change = self._restore_system(system or {})
        backup = Path(info["previous_backup"])
        expected = info["previous_sha256"]
        if not backup.is_file() or file_sha256(backup) != expected:
            raise ValidationError(
                "cannot roll back: pre-transaction initramfs backup is missing or damaged"
            )
        current = self.layout.initrd.read_bytes()
        if sha256(current) != expected or disk_change:
            if sha256(current) not in {expected, info["patched_sha256"]}:
                raise ValidationError("The installation changed. Refusing to overwrite a different image.")
            self._replace(backup, expected, sha256(current), self.state.backup_bytes(current),
                          "rollback", disk_change)
        restored_patched = is_patched(self.layout.initrd.read_bytes())
        if restored_patched != bool(info["was_patched"]):
            raise ValidationError(
                "rollback verification failed: pre-transaction hook state was not restored"
            )

    @staticmethod
    def _vendor_identity(adb: AdbSession) -> Optional[str]:
        # Match the exact vendor file, not the Magisk link in /system/xbin.
        probe = adb.shell(
            "f=/system/xbin/bstk/su; if [ -L \"$f\" ]; then echo unknown; "
            "elif [ -f \"$f\" ]; then sha256sum \"$f\"; "
            "elif [ ! -e \"$f\" ]; then echo absent; else echo unknown; fi"
        ).strip()
        if probe == "absent":
            return None
        match = re.fullmatch(r"([0-9a-f]{64})\s+/system/xbin/bstk/su", probe)
        if not match:
            raise ValidationError("Could not safely identify the vendor su file")
        return match[1]

    def _online_stage_request(
        self, adb: AdbSession, instance: Instance, payload: MagiskPayload
    ) -> None:
        adb.wait_for_instance(instance, timeout=self.timeout)
        abi = adb.shell("getprop ro.product.cpu.abi").strip()
        release = adb.shell("getprop ro.build.version.release").strip()
        if abi not in {"arm64-v8a", "arm64"}:
            raise ValidationError(
                f"unsupported BlueStacks guest ABI {abi!r}; this payload is ARM64"
            )
        self.log(f"[+] target guest: Android {release}, {abi}")
        if self.layout.product == "desktop":
            image = (self.layout.initrd.parent.parent / "guest-image").read_text().strip()
            imports = adb.shell("grep '^import ' /system/etc/init/hw/init.rc")
            self.init_import = desktop_init_import(imports, image)
            if adb.shell(f"test -f {self.init_import} && echo PRESENT").strip() != "PRESENT":
                raise ValidationError("The imported Desktop startup file is missing")
            patch_initrd(self.layout.initrd.read_bytes(), payload, init_import=self.init_import)
            self.log(f"[+] Confirmed Desktop startup import {self.init_import}")
        self.vendor_hash = self._vendor_identity(adb)
        if self.vendor_hash:
            disk = self.layout.initrd.parent / "Root.qcow2"
            if disk.is_symlink() or not disk.is_file():
                raise ValidationError("Cannot identify the shared BlueStacks system disk")
            with disk.open("rb") as source:
                inspect_qcow(source)
        self.log("[*] installing Magisk manager APK")
        self._manager_touched = True
        self.log(f"    {adb.install(payload.apk_path)}")
        package_path = ""
        for _ in range(20):
            package_path = adb.shell(
                f"pm path {payload.package_name} 2>&1", check=False
            ).strip()
            if package_path.startswith("package:"):
                break
            time.sleep(1)
        if not package_path.startswith("package:"):
            raise CommandError(
                f"Magisk install returned success but package {payload.package_name} did not persist"
            )
        adb.shell("sync", check=False)
        time.sleep(3)
        self.log(f"[+] manager package persisted: {payload.package_name}")
        marker = adb.shell(
            f"rm -f {UNROOT_REQUEST} {UNROOT_DONE}; "
            f"touch {ROOT_REQUEST}; chmod 600 {ROOT_REQUEST}; "
            f"sync; test -f {ROOT_REQUEST} && echo BSR_REQUEST_OK",
            check=False,
        )
        if "BSR_REQUEST_OK" not in marker:
            raise CommandError("could not write the per-instance root request marker")
        # BlueStacks shutdown is process-based; give the guest filesystem an explicit
        # durability barrier before the VM can exit.
        time.sleep(2)
        self.log("[+] per-instance root request staged")

    def _wait_for_magisk(self, adb: AdbSession, timeout: int = 150) -> Tuple[str, str]:
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            su_id = adb.shell("su -c id 2>&1", check=False, timeout=20).strip()
            version = adb.shell("su -c 'magisk -c' 2>&1", check=False, timeout=20).strip()
            processes = adb.shell("pidof magiskd 2>/dev/null", check=False).strip()
            policy = adb.shell(
                "su -c 'test -f /data/adb/.bsr_policy_set && echo POLICY_OK' 2>&1",
                check=False,
                timeout=20,
            )
            last = f"id=[{su_id}] version=[{version}] magiskd=[{processes}] policy=[{policy}]"
            if (
                "uid=0" in su_id
                and version
                and "not found" not in version.lower()
                and processes
                and "POLICY_OK" in policy
            ):
                return su_id, version
            time.sleep(3)
        raise CommandError(f"Magisk did not initialize within {timeout}s ({last})")

    def _clean_online(self, adb: AdbSession) -> None:
        adb.shell(
            f"rm -f {ROOT_REQUEST} {UNROOT_REQUEST} {UNROOT_DONE} "
            "/data/local/tmp/bsr_*.sh",
            check=False,
        )
        traces = adb.shell(
            "su -c 'find /system /data/adb /data/local/tmp -type f -name bsr_su 2>/dev/null'",
            check=False,
        ).strip()
        if traces:
            raise ValidationError(f"temporary bootstrap su trace found: {traces}")
        self.log("[+] CLEAN complete: no bootstrap su exists and no request scripts remain")

    def _discard_staged_online(
        self, instance: Instance, package_name: str, *, uninstall: bool
    ) -> None:
        """Remove an unconsumed request after restoring the prior host image."""

        package_name = validate_package_name(package_name)
        stop(self.layout, instance)
        self._config_for_operation(instance)
        try:
            with AdbSession(self.layout, self.log) as adb:
                adb.wait_for_instance(instance, timeout=self.timeout)
                cleaned = adb.shell(
                    f"rm -f {ROOT_REQUEST} {UNROOT_REQUEST} {UNROOT_DONE}; sync; "
                    f"test ! -e {ROOT_REQUEST} -a ! -e {UNROOT_REQUEST} "
                    f"-a ! -e {UNROOT_DONE} && echo REQUESTS_CLEAN",
                    check=False,
                )
                if "REQUESTS_CLEAN" not in cleaned:
                    raise ValidationError("could not remove the staged request markers")
                if uninstall:
                    adb.command(["uninstall", package_name], check=False, timeout=120)
                    remains = adb.shell(
                        f"pm path {package_name} 2>&1", check=False
                    ).strip()
                    if remains.startswith("package:"):
                        raise ValidationError(
                            f"staged manager uninstall did not persist: {remains}"
                        )
        finally:
            stop(self.layout, instance)

    @staticmethod
    def _transaction_initrd(state_data: Dict) -> Optional[Dict]:
        transaction = state_data.get("transaction")
        if not isinstance(transaction, dict):
            return None
        info = transaction.get("initrd")
        return info if isinstance(info, dict) else None

    def root(self, instance_name: Optional[str], apk_path: Path) -> VerifyResult:
        instance = select_instance(self.layout, instance_name)
        payload = extract_magisk(apk_path, self.layout.aapt)
        self.log(f"[*] {self.layout.title} {self.layout.version}: {self.layout.app}")
        self.log(f"[*] selected instance: {instance.display_name} ({instance.name})")
        self.log(f"[*] Magisk APK SHA-256: {payload.apk_sha256}")

        with self._operation():
            state_data = self.state.load()
            prior_state = copy.deepcopy(state_data)
            current = self.layout.initrd.read_bytes()
            host_was_patched = is_patched(current)
            recorded_rooted = sorted(
                name
                for name, value in state_data.get("instances", {}).items()
                if value.get("rooted") is True
            )
            if recorded_rooted:
                recorded_initrd = state_data.get("initrd", {})
                app_update_replaced_hook = (
                    not host_was_patched
                    and recorded_initrd.get("path") == str(self.layout.initrd)
                    and bool(recorded_initrd.get("app_version"))
                    and recorded_initrd.get("app_version") != self.layout.version
                )
                if not host_was_patched and not app_update_replaced_hook:
                    raise ValidationError(
                        "recorded rooted instances exist but the managed host hook is absent: "
                        + ", ".join(recorded_rooted)
                    )
                recorded_payload = recorded_initrd.get("payload_sha256")
                if recorded_payload != payload.apk_sha256:
                    raise ValidationError(
                        "refusing to replace the shared Magisk payload while rooted "
                        "instances depend on it; unroot or full-scrub first"
                    )
                if app_update_replaced_hook:
                    self.log(
                        "[~] BlueStacks app version changed from "
                        f"{recorded_initrd['app_version']} to {self.layout.version}; "
                        "capturing the structurally validated replacement initramfs "
                        "as the new rollback baseline"
                    )
            # Prove the complete structural transformation before installing an
            # app or request marker in the guest.
            patch_initrd(current, payload)
            stop(self.layout, instance)
            if sha256(self.layout.initrd.read_bytes()) != sha256(current):
                raise ValidationError("The boot image changed during preflight. Retry after updates finish.")
            _, config_snapshot = self._config_for_operation(instance)
            host_info: Optional[Dict] = None
            self._manager_touched = False
            request_staged = False
            target_was_rooted = (
                state_data.get("instances", {})
                .get(instance.name, {})
                .get("rooted")
                is True
            )
            success = False
            try:
                self._phase("stage", "online preflight; no host patch yet")
                state_data["transaction"] = {"phase": "staging", "instance": instance.name,
                                             "settings": config_snapshot}
                self.state.save(state_data)
                with AdbSession(self.layout, self.log) as adb:
                    self._online_stage_request(adb, instance, payload)
                    request_staged = True
                stop(self.layout, instance)

                self._phase("prep", "offline, backed up + validated initramfs")
                if file_sha256(self.layout.initrd) != sha256(current):
                    raise ValidationError("The boot image changed after preflight.")
                host_info = self._host_patch(payload, state_data)
                self.log(f"[+] PREP complete: {host_info['patched_sha256']}")

                self._phase("data", "per-instance early-boot Magisk bootstrap")
                state_data["transaction"]["phase"] = "bootstrapping-instance"
                self.state.save(state_data)
                with AdbSession(self.layout, self.log) as adb:
                    adb.wait_for_instance(instance, timeout=self.timeout)
                    su_id, version = self._wait_for_magisk(adb)
                    self.log(f"[+] Magisk initialized: {version}; {su_id}")
                    self._phase("clean", "remove all temporary bootstrap state")
                    self._clean_online(adb)
                stop(self.layout, instance)

                self._phase("finalize", "BlueStacks built-in root OFF")
                self._config_for_operation(instance)
                self.log("[+] FINALIZE complete")

                self._phase("verify", "cold boot")
                with AdbSession(self.layout, self.log) as adb:
                    result = self._verify_with_adb(
                        adb,
                        instance,
                        launch_first=True,
                        package_name=payload.package_name,
                    )
                self._restore_adb(instance, config_snapshot)
                state_data.setdefault("instances", {})[instance.name] = {
                    "rooted": True,
                    "display_name": instance.display_name,
                    "payload_sha256": payload.apk_sha256,
                    "package_name": payload.package_name,
                    "verified_at": int(time.time()),
                    "magisk_version": result.magisk_version,
                }
                state_data.pop("transaction", None)
                self.state.save(state_data)
                success = True
                return result
            except (Exception, KeyboardInterrupt) as original:
                stop(self.layout, instance)
                request_staged = request_staged or self._manager_touched
                self._phase("rollback", "Restoring the previous settings and boot image")
                rollback_info = host_info or self._transaction_initrd(state_data)
                rollback_failures: List[str] = []

                # A clean target may have consumed the request before the failure.
                # While the managed hook is available, use its privileged unroot
                # attestation before restoring the previous host bytes.
                if request_staged and not target_was_rooted:
                    try:
                        if is_patched(self.layout.initrd.read_bytes()):
                            self.log("[~] root failed; attesting guest cleanup")
                            self._unroot_online(
                                instance, package_name=payload.package_name
                            )
                        else:
                            self._discard_staged_online(
                                instance, payload.package_name, uninstall=True
                            )
                    except Exception as exc:
                        rollback_failures.append(f"guest cleanup: {exc}")

                if rollback_info:
                    try:
                        self.log("[~] restoring the exact pre-transaction initramfs")
                        self._rollback_host_transaction(
                            rollback_info, state_data.get("transaction", {}).get("system")
                        )
                    except Exception as exc:
                        rollback_failures.append(f"host rollback: {exc}")

                # For an already-rooted target, preserve its existing manager and
                # gate; only discard the new request after the old host is back.
                if request_staged and target_was_rooted:
                    try:
                        self._discard_staged_online(
                            instance, payload.package_name, uninstall=False
                        )
                    except Exception as exc:
                        rollback_failures.append(f"request cleanup: {exc}")

                try:
                    BlueStacksConfig(self.layout.instance_conf(instance.name)).set_many(config_snapshot)
                except Exception as exc:
                    rollback_failures.append(f"config rollback: {exc}")

                if rollback_failures:
                    state_data["transaction"] = {
                        **state_data.get("transaction", {}),
                        "phase": "rollback-incomplete",
                        "instance": instance.name,
                        "settings": config_snapshot,
                        "errors": rollback_failures,
                    }
                    self.state.save(state_data)
                    raise ValidationError(
                        f"{original}; automatic rollback incomplete: "
                        + "; ".join(rollback_failures)
                    ) from original

                self.state.save(prior_state)
                raise
            finally:
                if not success:
                    stop(self.layout, instance)

    @staticmethod
    def _classify_su_inventory(inventory: str) -> List[str]:
        stray = []
        for line in inventory.splitlines():
            parts = line.strip().split("|", 2)
            if len(parts) < 2:
                continue
            path, kind = parts[:2]
            target = parts[2] if len(parts) == 3 else ""
            if kind != "link" or target not in {
                "magisk", "./magisk", "/system/bin/magisk", "/system/xbin/magisk",
                "/debug_ramdisk/magisk", "/sbin/magisk", "/vendor/bin/magisk",
                "/product/bin/magisk", "/system_ext/bin/magisk",
            }:
                stray.append(path)
        return stray

    @staticmethod
    def _manager_environment_failures(
        magisk_version: str, databin_report: str, package_report: str
    ) -> List[str]:
        failures: List[str] = []
        bad = [
            line.strip()
            for line in databin_report.splitlines()
            if line.strip().startswith(("BAD:", "NOT_EXECUTABLE:"))
        ]
        if bad:
            failures.append("incomplete Magisk databin: " + ", ".join(bad))

        util_name_match = re.search(
            r"(?m)^MAGISK_VER='([^']+)'$", databin_report
        )
        util_code_match = re.search(r"(?m)^MAGISK_VER_CODE=(\d+)$", databin_report)
        manager_code = re.search(r"(?m)^KITSUNE_APP_VERSION_CODE=(\d+)$", databin_report)
        app_name_match = re.search(r"(?m)^\s*versionName=(\S+)\s*$", package_report)
        app_code_match = re.search(r"(?m)^\s*versionCode=(\d+)\b", package_report)
        daemon_match = re.fullmatch(
            r"(.+):MAGISK:[A-Z] \((\d+)\)", magisk_version.strip()
        )
        if not all(
            (
                util_name_match,
                util_code_match,
                app_name_match,
                app_code_match,
                daemon_match,
            )
        ):
            failures.append("could not prove manager/databin/daemon version alignment")
            return failures

        versions = {
            util_name_match.group(1),
            app_name_match.group(1),
            daemon_match.group(1),
        }
        # Next publishes a separate app version code and Magisk compatibility code.
        if (len(versions) != 1 or util_code_match.group(1) != daemon_match.group(2)
                or (manager_code or util_code_match).group(1) != app_code_match.group(1)):
            failures.append(
                "manager environment version mismatch "
                f"(databin={util_name_match.group(1)}/{util_code_match.group(1)}, "
                f"app={app_name_match.group(1)}/{app_code_match.group(1)}, "
                f"daemon={daemon_match.group(1)}/{daemon_match.group(2)})"
            )
        return failures

    def _verify_with_adb(
        self,
        adb: AdbSession,
        instance: Instance,
        *,
        launch_first: bool,
        package_name: Optional[str] = None,
    ) -> VerifyResult:
        serial = adb.wait_for_instance(
            instance, timeout=self.timeout, launch_first=launch_first
        )
        su_id, version = self._wait_for_magisk(adb, timeout=120)
        if not package_name:
            package_name = (
                self.state.load()
                .get("instances", {})
                .get(instance.name, {})
                .get("package_name", DEFAULT_MAGISK_PACKAGE)
            )
        package_name = validate_package_name(package_name)
        package = adb.shell(f"pm path {package_name} 2>&1", check=False).strip()
        databin_report = adb.shell(
            r'''su -c 'test -s /boot/bsr/payload/.bsr_manifest || echo BAD:manifest
for f in $(cat /boot/bsr/payload/.bsr_manifest 2>/dev/null); do
  test -s /data/adb/magisk/$f || echo BAD:$f
done
for f in busybox magiskboot magiskinit magiskpolicy; do
  test -x /data/adb/magisk/$f || echo NOT_EXECUTABLE:$f
done
grep -E "^(MAGISK_VER(_CODE)?|KITSUNE_APP_VERSION_CODE)=" /data/adb/magisk/util_functions.sh 2>/dev/null' ''',
            check=False,
        ).strip()
        package_report = adb.shell(
            f"dumpsys package {package_name} 2>/dev/null | "
            "grep -E 'versionCode=|versionName=' | head -n 2",
            check=False,
        ).strip()
        inventory_command = r"""su -c '
BB=/boot/bsr/payload/busybox
core=/boot/bsr/payload/magisk
[ -f "$core" ] || core=/boot/bsr/payload/magisk64
test -x "$core" || exit 1
check_su() {
  f=$1
  if [ -L "$f" ]; then
    dest=$("$BB" readlink "$f") || exit 1
    if "$BB" cmp -s "$core" "$f"; then echo "$f|link|$dest"; else echo "$f|foreign|$dest"; fi
  elif [ -e "$f" ]; then echo "$f|file|"; fi
}
for f in /system/xbin/bstk/su /boot/android/android/system/xbin/bstk/su /boot/bin/su; do
  if [ -e "$f" ] || [ -L "$f" ]; then echo "$f|vendor|"; fi
done
for dir in /system /system_ext /product /odm /vendor /vendor_dlkm /apex /sbin /debug_ramdisk /boot /data/adb /data/local/bin /data/local/tmp; do
  [ -d "$dir" ] || continue
  found=$("$BB" find "$dir" \( -name su -o -name .su -o -name daemonsu -o -name bsr_su \)) || exit 1
  while IFS= read -r f; do
    [ -z "$f" ] || check_su "$f"
  done <<END_PATHS
$found
END_PATHS
done
for exe in /proc/[0-9]*/exe; do
  dest=$("$BB" readlink "$exe" 2>/dev/null) || continue
  case "$dest" in */bstk/su|*/bstk/su\ \(deleted\)|*/bsr_su|*/daemonsu) echo "$dest|process|" ;; esac
done
echo INVENTORY_OK' """
        inventory = adb.shell(inventory_command, timeout=60).strip()
        if not inventory.endswith("INVENTORY_OK") or "|link|" not in inventory:
            raise ValidationError("Could not verify the complete su inventory")
        inventory = inventory[:-len("INVENTORY_OK")].strip()
        stray = self._classify_su_inventory(inventory)
        if self._vendor_identity(adb):
            stray.append("/system/xbin/bstk/su")
        # Check the ordinary shell's resolution, independently of root's PATH.
        shell_su = adb.shell("command -v su").strip()
        if not any(line.startswith(shell_su + "|link|") for line in inventory.splitlines()):
            stray.append(f"unverified shell provider {shell_su}")
        if "KITSUNE_APP_VERSION_CODE=" in databin_report:
            running = adb.shell("magisk -v; magisk -V").strip().splitlines()
            if len(running) != 2 or f"{running[0]} ({running[1]})" != version:
                raise ValidationError("The running Magisk daemon does not match the installed binary")
        markers = adb.shell(
            "su -c 'test -f /data/adb/.bsr_root && echo FLAG_OK; "
            "test -f /data/adb/.bsr_policy_set && echo POLICY_OK; "
            "find /system /data/adb /data/local/tmp -type f -name bsr_su 2>/dev/null'",
            check=False,
        )
        requests = adb.shell(
            f"test ! -e {ROOT_REQUEST} -a ! -e {UNROOT_REQUEST} "
            f"-a ! -e {UNROOT_DONE} && echo REQUESTS_CLEAN",
            check=False,
        )
        config = BlueStacksConfig(self.layout.instance_conf(instance.name))
        root_value = config.get(f"bst.instance.{instance.name}.enable_root_access")
        global_root = BlueStacksConfig(self.layout.conf).get("bst.feature.rooting", "0")
        failures = []
        if "uid=0" not in su_id:
            failures.append(f"su did not return uid 0: {su_id}")
        if not version or "not found" in version.lower():
            failures.append(f"Magisk version unavailable: {version}")
        if not package.startswith("package:"):
            failures.append(f"Magisk manager package missing: {package}")
        failures.extend(
            self._manager_environment_failures(version, databin_report, package_report)
        )
        if stray:
            failures.append("competing su paths: " + ", ".join(stray))
        if "FLAG_OK" not in markers or "POLICY_OK" not in markers:
            failures.append(f"per-instance flag/policy missing: {markers}")
        trace_lines = [line for line in markers.splitlines() if "bsr_su" in line]
        if trace_lines:
            failures.append("bootstrap su traces: " + ", ".join(trace_lines))
        if "REQUESTS_CLEAN" not in requests:
            failures.append("temporary request marker remains")
        if root_value != "0" or global_root != "0":
            failures.append(
                f"BlueStacks built-in root is not off (instance={root_value}, global={global_root})"
            )
        if not is_patched(self.layout.initrd.read_bytes()):
            failures.append("managed host initramfs hook is missing")
        if failures:
            raise ValidationError("VERIFY FAIL: " + "; ".join(failures))
        self.log(f"  su -c id       : {su_id}")
        self.log(f"  magisk -c      : {version}")
        self.log(f"  manager package: {package}")
        self.log("  manager environment: complete; app/databin/daemon versions aligned")
        self.log("  su providers   : " + ", ".join(inventory.splitlines()))
        self.log("  competing su   : none")
        self.log("  bootstrap trace: none")
        self.log("[+] VERIFY PASS: only Magisk su found in checked paths; built-in root is off")
        return VerifyResult(serial, version, su_id, inventory, package)

    def verify(self, instance_name: Optional[str]) -> VerifyResult:
        instance = select_instance(self.layout, instance_name)
        with self._operation(), self._connection(instance):
            self._phase("verify", "cold boot")
            with AdbSession(self.layout, self.log) as adb:
                return self._verify_with_adb(adb, instance, launch_first=True)

    def _unroot_online(
        self, instance: Instance, *, package_name: Optional[str] = None
    ) -> None:
        if package_name is None:
            package_name = (
                self.state.load()
                .get("instances", {})
                .get(instance.name, {})
                .get("package_name", DEFAULT_MAGISK_PACKAGE)
            )
        package_name = validate_package_name(package_name)
        stop(self.layout, instance)
        self._config_for_operation(instance)
        hook_available = is_patched(self.layout.initrd.read_bytes())
        try:
            if hook_available:
                with AdbSession(self.layout, self.log) as adb:
                    adb.wait_for_instance(instance, timeout=self.timeout)
                    staged = adb.shell(
                        f"rm -f {ROOT_REQUEST} {UNROOT_DONE}; "
                        f"touch {UNROOT_REQUEST}; chmod 600 {UNROOT_REQUEST}; "
                        f"sync; test -f {UNROOT_REQUEST} && echo UNROOT_REQUEST_OK",
                        check=False,
                    )
                    if "UNROOT_REQUEST_OK" not in staged:
                        raise CommandError("could not stage the per-instance unroot request")
                    time.sleep(2)
                stop(self.layout, instance)

            with AdbSession(self.layout, self.log) as adb:
                adb.wait_for_instance(instance, timeout=self.timeout)
                su_id = adb.shell("su -c id 2>&1", check=False)
                if "uid=0" in su_id:
                    raise ValidationError(f"per-instance unroot failed; su still works: {su_id}")
                if hook_available:
                    attestation = adb.shell(f"cat {UNROOT_DONE} 2>&1", check=False).strip()
                    if attestation != "BSR_UNROOT_OK":
                        raise ValidationError(
                            "per-instance unroot did not produce a complete privileged cleanup "
                            f"attestation: {attestation}"
                        )
                adb.command(["uninstall", package_name], check=False, timeout=120)
                package_remains = adb.shell(
                    f"pm path {package_name} 2>&1", check=False
                ).strip()
                if package_remains.startswith("package:"):
                    raise ValidationError(
                        f"Magisk manager uninstall did not persist: {package_remains}"
                    )
                adb.shell(f"rm -f {UNROOT_DONE}; sync", check=False)
                remains = adb.shell(
                    f"test ! -e {ROOT_REQUEST} -a ! -e {UNROOT_REQUEST} "
                    f"-a ! -e {UNROOT_DONE} && echo CLEAN",
                    check=False,
                )
                if "CLEAN" not in remains:
                    raise ValidationError("unroot request marker was not consumed")
        finally:
            stop(self.layout, instance)
        if hook_available:
            self.log(f"[+] {instance.name} unrooted; Magisk data and manager removed")
        else:
            self.log(
                f"[+] {instance.name} has no active su; manager removed "
                "(host initramfs was already factory)"
            )

    def unroot(self, instance_name: Optional[str]) -> None:
        instance = select_instance(self.layout, instance_name)
        with self._operation():
            state_data = self.state.load()
            recorded = (
                state_data.get("instances", {})
                .get(instance.name, {})
                .get("rooted")
            )
            if recorded is True and not is_patched(self.layout.initrd.read_bytes()):
                raise ValidationError(
                    "this instance is recorded as rooted but the managed host hook "
                    "is absent; privileged cleanup cannot be proved"
                )
            self._phase("unroot", "Removing Magisk and verifying cleanup")
            with self._connection(instance):
                self._unroot_online(instance)
            state_data.setdefault("instances", {}).setdefault(instance.name, {})["rooted"] = False
            self.state.save(state_data)

    def full_scrub(self) -> None:
        with self._operation(recovery=True):
            state_data = self.state.load()
            if state_data.get("initrd", {}).get("backup_discarded"):
                raise ValidationError("Factory backups were deleted. Per-instance unroot remains available.")
            current = self.layout.initrd.read_bytes()
            patched = is_patched(current)
            if not patched:
                recorded = [
                    name
                    for name, value in state_data.get("instances", {}).items()
                    if value.get("rooted") is True
                ]
                if recorded:
                    raise ValidationError(
                        "the managed host hook is absent, so privileged cleanup cannot be "
                        "proved for recorded rooted instance(s): " + ", ".join(recorded)
                    )
            instances = discover_instances(self.layout)
            if processes(self.layout):
                raise ValidationError(f"Close all {self.layout.title} instances before full restore.")
            known = {i.name for i in instances}
            if any(v.get("rooted") and k not in known for k, v in state_data["instances"].items()):
                raise ValidationError("A recorded rooted instance is missing. Restore its disk first.")
            if patched:
                staged = self._transaction_initrd(state_data)
                if staged and staged.get("patched_sha256") == sha256(current):
                    state_data["initrd"] = staged
                info = state_data.get("initrd", {})
                if info.get("patched_sha256") and info["patched_sha256"] != sha256(current):
                    raise ValidationError("The installed image has changed. Check recovery before restoring.")
                if info.get("backup"):
                    self._baseline_for_patch(current, True, state_data)
                elif self.layout.product == "desktop":
                    raise ValidationError("The Desktop recovery image is missing.")
            interrupted = state_data.get("transaction", {})
            system = interrupted.get("system") or state_data.get("system")
            disk_restore = self._restore_system(system or {})
            if system:
                state_data["system"] = system
            for item in instances:
                if interrupted.get("instance") == item.name:
                    key = self.layout.adb_key(item.name)
                    prior = interrupted.get("settings", {}).get(key)
                    if prior in {"0", "1"}:
                        BlueStacksConfig(self.layout.instance_conf(item.name)).set_many({key: prior})
            start_digest = sha256(current)
            state_data["transaction"] = {"phase": "scrubbing-instances"}
            self.state.save(state_data)
            # Clean each initialized data disk while the gate is still available.
            # With a factory host, this still proves su is inactive and removes the app.
            for instance in instances:
                if not patched and state_data["instances"].get(instance.name, {}).get("rooted") is False:
                    continue
                self._phase("unroot", f"Cleaning {instance.display_name}")
                with self._connection(instance):
                    self._unroot_online(instance)
                value = state_data.setdefault("instances", {}).setdefault(
                    instance.name, {}
                )
                value["rooted"] = False
                value["display_name"] = instance.display_name
                self.state.save(state_data)
            if patched:
                self._phase("restore", "Restoring the original boot image")
                state_data["transaction"]["phase"] = "restoring-host"
                self.state.save(state_data)
                stop(self.layout)
                current = self.layout.initrd.read_bytes()
                if sha256(current) != start_digest:
                    raise ValidationError("The boot image changed during cleanup.")
                info = state_data.get("initrd", {})
                expected_patched = info.get("patched_sha256")
                backup = Path(info["backup"]) if info.get("backup") else None
                if (
                    expected_patched == sha256(current)
                    and backup
                    and backup.is_file()
                    and file_sha256(backup) == info.get("base_sha256")
                ):
                    clean = backup.read_bytes()
                    self.log("[*] restoring byte-exact pristine initramfs backup")
                elif info.get("backup") or self.layout.product == "desktop":
                    raise ValidationError("Factory backup changed during cleanup. Restore was stopped.")
                else:
                    clean = unpatch_initrd(current)
                    self.log("[*] applying semantic managed-hook removal (backup not applicable)")
                clean_sha = sha256(clean)
                staged = self.state.stage_bytes(clean, f"initrd-clean-{clean_sha}.img")
                self._replace(staged, clean_sha, start_digest, self.state.backup_bytes(current),
                              "restore", disk_restore)
            elif disk_restore:
                current_copy = self.state.backup_bytes(current)
                self._replace(current_copy, start_digest, start_digest, current_copy,
                              "restore", disk_restore)
            stop(self.layout)
            if is_patched(self.layout.initrd.read_bytes()):
                raise ValidationError("full scrub verification failed: initramfs remains patched")
            state_data.pop("initrd", None)
            state_data.pop("system", None)
            state_data["transaction"] = {"phase": "host-restored"}
            self.state.save(state_data)

            state_data.pop("transaction", None)
            self.state.save(state_data)
            self.log(
                "[+] FULL HOST SCRUB PASS: all instances clean; "
                "factory host initramfs verified"
            )
