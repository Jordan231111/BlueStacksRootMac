"""BlueStacks-owned ADB session isolated from Android SDK ADB servers."""

from __future__ import annotations

import re
import socket
import subprocess
import time
from typing import Callable, List, Optional, Sequence

from .commands import run
from .config import BlueStacksConfig
from .errors import CommandError
from .lifecycle import instance_pid, instance_pids, launch
from .models import BlueStacksLayout, Instance


Log = Callable[[str], None]


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class AdbSession:
    def __init__(self, layout: BlueStacksLayout, log: Log = print):
        self.layout = layout
        self.log = log
        self.server_port = _free_tcp_port()
        self.env = {"ANDROID_ADB_SERVER_PORT": str(self.server_port)}
        self.serial: Optional[str] = None
        self.started = False

    def __enter__(self) -> "AdbSession":
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _run(self, args: Sequence[object], *, check: bool = True, timeout: float = 30):
        return run(
            [self.layout.adb, *args],
            check=check,
            timeout=timeout,
            env=self.env,
        )

    def start(self) -> None:
        if self.started:
            return
        result = self._run(["start-server"], check=False)
        if result.returncode != 0:
            raise CommandError(f"BlueStacks ADB server failed to start: {result.stdout}")
        self.started = True
        self.log(f"[*] isolated BlueStacks ADB server: 127.0.0.1:{self.server_port}")

    def close(self) -> None:
        if self.started:
            self._run(["kill-server"], check=False, timeout=10)
        self.started = False

    def _candidate_ports(self, instance: Instance) -> List[int]:
        ports = []
        # Re-read runtime status each pass; BlueStacks may update it after launch.
        try:
            config = BlueStacksConfig(self.layout.instance_conf(instance.name))
            prefix = f"bst.instance.{instance.name}."
            for key in ("status.adb_port", "adb_port"):
                try:
                    value = int(config.get(prefix + key, "") or "")
                except ValueError:
                    continue
                if 1 <= value <= 65535:
                    ports.append(value)
        except Exception:
            pass
        for value in (instance.runtime_adb_port, instance.adb_port):
            if value:
                ports.append(value)

        listeners = set()
        for pid in instance_pids(self.layout, instance):
            output = run(
                ["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"],
                check=False,
                timeout=10,
            ).stdout or ""
            for match in re.finditer(r"TCP\s+(?:\[[^]]+\]|[^: ]+):(\d+)\s+\(LISTEN\)", output):
                listeners.add(int(match.group(1)))
        # A stale config may point at a different product's live ADB endpoint.
        return [port for port in dict.fromkeys(ports) if port in listeners]

    def _state(self, serial: str) -> str:
        result = self._run(["-s", serial, "get-state"], check=False, timeout=5)
        lines = [
            line.strip()
            for line in (result.stdout or "").splitlines()
            if line.strip() and not line.startswith("*")
        ]
        return lines[-1] if lines else ""

    def _repair(self, serial: str) -> None:
        self._run(["disconnect", serial], check=False, timeout=5)
        time.sleep(0.25)
        self._run(["connect", serial], check=False, timeout=5)

    def _is_bluestacks(self, serial: str) -> bool:
        output = self._run(
            ["-s", serial, "shell", "getprop"], check=False, timeout=10
        ).stdout or ""
        return bool(re.search(r"\[(?:bst\.|init\.svc\.bst|ro\.bst)", output))

    def wait_for_instance(
        self,
        instance: Instance,
        *,
        timeout: float = 300,
        launch_first: bool = True,
    ) -> str:
        self.serial = None
        if launch_first:
            self.log(f"[*] launching instance {instance.name}")
            launch(self.layout, instance.name)
        started = time.monotonic()
        last_progress = started - 30
        relaunched = False
        last = "no ADB candidates"
        while time.monotonic() - started < timeout:
            elapsed = time.monotonic() - started
            if (launch_first and elapsed > 35 and not relaunched
                    and instance_pid(self.layout, instance) is None):
                self.log(f"[~] {instance.name} exited before ADB was ready; relaunching once")
                launch(self.layout, instance.name)
                relaunched = True
            ports = self._candidate_ports(instance)
            for port in ports:
                serial = f"127.0.0.1:{port}"
                try:
                    self._run(["connect", serial], check=False, timeout=8)
                    state = self._state(serial)
                    if state != "device":
                        self._repair(serial)
                        state = self._state(serial)
                    if state != "device":
                        last = f"{serial} state={state or 'unavailable'}"
                        continue
                    boot = self._run(
                        ["-s", serial, "shell", "getprop", "sys.boot_completed"],
                        check=False,
                        timeout=10,
                    ).stdout or ""
                    if "1" not in [line.strip() for line in boot.splitlines()]:
                        last = f"{serial} connected; Android still booting"
                        continue
                    if not self._is_bluestacks(serial):
                        last = f"{serial} is not a BlueStacks guest"
                        continue
                    # Require three consecutive shell responses; adbd can restart late in boot.
                    stable = 0
                    for _ in range(15):
                        ping = self._run(
                            ["-s", serial, "shell", "echo", "BSR_READY"],
                            check=False,
                            timeout=10,
                        ).stdout or ""
                        if "BSR_READY" in ping:
                            stable += 1
                            if stable == 3:
                                if port not in self._candidate_ports(instance):
                                    raise CommandError("The selected VM lost its ADB connection")
                                self.serial = serial
                                self.log(f"[+] booted and ADB-stable: {serial}")
                                return serial
                        else:
                            stable = 0
                            self._repair(serial)
                        time.sleep(1)
                except CommandError as exc:
                    # A port can start listening before adbd accepts commands.
                    # Only retry transport/readiness probes, never guest writes.
                    if not isinstance(exc.__cause__, subprocess.TimeoutExpired):
                        raise
                    last = f"{serial} still starting"
            if time.monotonic() - last_progress >= 30:
                self.log(f"[~] waiting for {instance.name}: {elapsed:.0f}s ({last})")
                last_progress = time.monotonic()
            time.sleep(2)
        raise CommandError(
            f"instance {instance.name!r} did not become ADB-ready within {int(timeout)}s ({last})"
        )

    def command(self, args: Sequence[object], *, check: bool = True, timeout: float = 60) -> str:
        if not self.serial:
            raise CommandError("ADB instance is not connected")
        result = self._run(["-s", self.serial, *args], check=check, timeout=timeout)
        return (result.stdout or "").strip()

    def shell(self, command: str, *, check: bool = True, timeout: float = 60) -> str:
        return self.command(["shell", command], check=check, timeout=timeout)

    def install(self, apk, *, timeout: float = 180) -> str:
        output = self.command(["install", "-r", str(apk)], check=False, timeout=timeout)
        if "Success" not in output:
            raise CommandError(f"Magisk APK installation failed: {output}")
        return output
