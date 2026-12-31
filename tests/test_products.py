import contextlib
from io import StringIO
import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bluestacks_root import cli, discovery, engine, lifecycle
from bluestacks_root.adb import AdbSession
from bluestacks_root.config import BlueStacksConfig
from bluestacks_root.errors import CommandError, DiscoveryError, ValidationError
from bluestacks_root.initrd import desktop_init_import, inspect_initrd, patch_initrd, sha256
from bluestacks_root.payload import MagiskPayload
from bluestacks_root.pipeline import Pipeline
from bluestacks_root.state import StateStore
from tests import test_pipeline as fixtures


class ProductTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.shared = self.home / "Shared"
        self.air_data = self.shared / "Air"
        self.desktop_data = self.shared / "Polar"
        self.air = self.home / "Air.app"
        self.desktop = self.home / "Desktop.app"
        self.runtime = self.home / "Application Support/Polar"
        self.instances = self.home / "Library/Application Support/Polar/instances"
        self.state = self.home / "state"
        self.apk = self.home / "manager.apk"
        self.payload = MagiskPayload(self.apk, "1"*64, "example.manager", {"busybox": b"x"})
        for root in [self.air_data, self.desktop_data]:
            (root / "Engine").mkdir(parents=True)
        self.make_bundle(self.air, "com.now.gg.BlueStacks", self.air / "Contents")
        self.make_bundle(self.desktop, discovery.DESKTOP_ID, self.runtime)
        (self.runtime / "guest-image").write_text("Example64")
        (self.desktop_data / "bluestacks.conf").write_text(
            'bst.feature.rooting="0"\nbst.enable_adb_remote_access="0"\n'
            'bst.instance.Example64.adb_port="5101"\n')
        (self.air_data / "bluestacks.conf").write_text(
            'bst.enable_adb_access="1"\nbst.instance.Dual.enable_root_access="0"\n'
            'bst.instance.Dual.display_name="Air primary"\nbst.instance.Dual.adb_port="5101"\n')
        for root in (self.air_data / "Engine", self.instances):
            (root / "Dual").mkdir(parents=True)
            (root / "Dual/data.qcow2").write_bytes(b"disk")
        self.local = self.instances / "Dual.conf"
        self.local.write_text(
            'bst.instance.Dual.display_name="My Desktop"\nbst.instance.Dual.abi_list="arm64"\n'
            'bst.instance.Dual.adb_port="5102"\nbst.instance.Dual.status.adb_port="5103"\n'
            'bst.instance.Dual.enable_root_access="0"\nbst.instance.Dual.enable_adb_access="0"\n')
        for mock in [
            patch("pathlib.Path.home", return_value=self.home),
            patch.object(discovery, "SHARED_SUPPORT", self.shared),
            patch.object(discovery, "_app_candidates", return_value=[self.air, self.desktop]),
            patch.object(discovery, "_conf_candidates", return_value=[
                self.desktop_data / "bluestacks.conf", self.air_data / "bluestacks.conf"]),
            patch.object(discovery, "discover_adb", side_effect=lambda path: path / "adb"),
            patch.object(discovery, "discover_aapt", side_effect=lambda path: path / "aapt"),
            patch.object(engine, "extract_magisk", return_value=self.payload),
            patch.dict("os.environ", {"BSR_DATA_DIR": "", "BSR_APP": ""}),
        ]:
            mock.start()
            self.addCleanup(mock.stop)

    def make_bundle(self, app, bundle_id, runtime):
        mac = app / "Contents/MacOS"
        mac.mkdir(parents=True)
        (mac.parent / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": bundle_id, "CFBundleExecutable": "launch", "CFBundleVersion": "test"}))
        (mac / "launch").write_text(f'ROOT="{runtime}"\n')
        (mac / "launch").chmod(0o755)
        (runtime / "bin").mkdir(parents=True)
        (runtime / "bin/player").touch(mode=0o755)
        (runtime / "img").mkdir()
        (runtime / "img/initrd.img").write_bytes(fixtures.PipelinePureTests._clean_initrd())

    def scan(self):
        targets, issues = engine.inventory(state_dir=self.state, apk=self.apk)
        self.assertEqual(issues, [])
        return targets

    def test_pairing_ignores_machine_template_and_recency(self):
        air, desktop = self.scan()
        self.assertEqual(air.layout.data_dir, self.air_data)
        self.assertEqual(air.layout.initrd.parent, self.air / "Contents/img")
        self.assertEqual(desktop.layout.initrd.parent, self.runtime / "img")
        self.assertEqual(desktop.instance.display_name, "My Desktop")
        self.assertEqual(desktop.report["port"], 5103)
        self.assertNotEqual(air.report["id"], desktop.report["id"])
        self.assertFalse(self.state.exists(), "scans must not initialize recovery directories")
        self.assertEqual(engine.resolve_target([air, desktop], "My Desktop"), desktop)
        for name in (None, "Dual"):
            with self.assertRaises(DiscoveryError):
                engine.resolve_target([air, desktop], name)
        with self.assertRaises(DiscoveryError):
            engine.resolve_target([air, desktop], None, full=True)

    def test_explicit_cross_product_data_directory_fails(self):
        for product, wrong in (("air", self.desktop_data), ("desktop", self.air_data)):
            with self.assertRaises(DiscoveryError):
                discovery.discover_layout(product=product, data_dir=wrong)

    def test_malformed_desktop_launcher_does_not_disable_air(self):
        (self.desktop / "Contents/MacOS/launch").write_text('ROOT="$(exit 1)"')
        targets, issues = engine.inventory()
        self.assertEqual(["air"], [t.layout.product for t in targets])
        self.assertIn("launcher", issues[0])

    def test_mismatched_disk_config_blocks_only_desktop(self):
        self.local.write_text(self.local.read_text().replace("Dual.", "Wrong."))
        targets, issues = engine.inventory()
        self.assertEqual(len(targets), 1)
        self.assertIn("Missing configuration", issues[0])

    def test_isolated_recovery_preserves_legacy_air_state(self):
        air, desktop = self.scan()
        store = StateStore(self.state)
        store.save({"schema": 1, "instances": {"Dual": {"rooted": True}}})
        air_backup = store.backup_bytes(b"air backup")
        prior = store.path.read_bytes()
        desktop.store.save({"schema": 1, "instances": {"Dual": {"rooted": False}}})
        self.assertTrue(air.store.load()["instances"]["Dual"]["rooted"])
        self.assertFalse(desktop.store.load()["instances"]["Dual"]["rooted"])
        self.assertEqual(prior, store.path.read_bytes())
        self.assertEqual(air_backup.read_bytes(), b"air backup")
        self.assertNotEqual(desktop.store.lock_path, air.store.lock_path)

    def test_rejects_old_confirmation_after_disk_replacement(self):
        target = self.scan()[1]
        target.instance.data_image.rename(self.instances / "old")
        target.instance.data_image.touch()
        with patch("bluestacks_root.pipeline.stop") as stop, self.assertRaisesRegex(
                ValidationError, "changed"):
            engine.execute(target, "verify", self.apk)
        stop.assert_not_called()

    def test_unchanged_image_remains_usable_after_explicit_backup_disposal(self):
        target = self.scan()[1]
        layout = target.layout
        image = patch_initrd(layout.initrd.read_bytes(), self.payload, init_import="/init.example.rc")
        layout.initrd.write_bytes(image)
        state = {
            "schema": 1, "instances": {"Dual": {"rooted": True}},
            "initrd": {"path": str(layout.initrd), "app_version": layout.version,
                       "patched_sha256": sha256(image), "payload_sha256": self.payload.apk_sha256},
        }
        target.store.save(state)
        with self.assertRaisesRegex(ValidationError, "recovery record"):
            engine.inspect_installation(layout, target.store, self.apk)
        state["initrd"]["backup_discarded"] = True
        target.store.save(state)
        row, = engine.inspect_installation(layout, target.store, self.apk)
        self.assertEqual(row.report["action"], "verify")
        self.assertFalse(row.report["canRestore"])
        pipeline = Pipeline(layout, target.store, log=lambda _: None)
        pipeline.init_import = "/init.example.rc"
        with patch("bluestacks_root.pipeline.privileged_replace") as replace:
            self.assertTrue(pipeline._host_patch(self.payload, state)["reused"])
            with self.assertRaisesRegex(ValidationError, "deleted"):
                pipeline.full_scrub()
            replace.assert_not_called()
        self.assertFalse((target.store.root / "backups").exists())
        state["initrd"]["patched_sha256"] = "f" * 64
        target.store.save(state)
        with self.assertRaises(ValidationError):
            engine.inspect_installation(layout, target.store, self.apk)

    def test_desktop_config_restores_adb_on_failure_and_success(self):
        air, target = self.scan()
        before = [path.read_bytes() for path in (air.layout.conf, target.layout.conf, self.local)]
        pipeline = Pipeline(target.layout, target.store, log=lambda _: None)
        with patch("bluestacks_root.pipeline.stop"):
            with self.assertRaisesRegex(ValidationError, "fixture"):
                with pipeline._connection(target.instance):
                    self.assertEqual("1", BlueStacksConfig(self.local).get(target.layout.adb_key("Dual")))
                    raise ValidationError("fixture")
            with pipeline._connection(target.instance):
                pass
        self.assertEqual(before, [path.read_bytes() for path in (air.layout.conf, target.layout.conf, self.local)])

    def test_structural_desktop_import_checks(self):
        imports = "import /init.environ.rc\nimport /init.example.rc\n"
        entry = desktop_init_import(imports, "Example64")
        self.assertEqual("/init.example.rc", entry)
        for bad in (imports + imports, "", "import /init.other.rc"):
            with self.assertRaises(ValidationError):
                desktop_init_import(bad, "Example64")
        original = fixtures.PipelinePureTests._clean_initrd()
        edited = patch_initrd(original, self.payload, init_import=entry)
        archive, _ = inspect_initrd(edited)
        self.assertIn(b"/init.example.rc", archive.require("boot/bsr/early.sh").data)
        self.assertNotIn(b"/init.bst.rc", archive.require("boot/bsr/early.sh").data)
        with self.assertRaises(ValidationError):
            patch_initrd(original, self.payload, init_import="/init.other.rc; exit")

    def test_other_instance_or_product_is_never_stopped(self):
        air, target = self.scan()
        output = (f"900 {target.layout.executable} --vm=Other\n"
                  f"901 {air.layout.executable} --instance Dual\n"
                  f"902 {self.runtime}/bin/BlueStacksHub --mim\n")
        result = subprocess.CompletedProcess([], 0, output)
        with patch.object(lifecycle, "run", return_value=result), patch.object(lifecycle.os, "kill") as kill:
            self.assertEqual([900], [pid for pid, _ in lifecycle.processes(target.layout)])
            with self.assertRaises(CommandError):
                lifecycle.stop(target.layout, target.instance)
            kill.assert_not_called()

    def test_desktop_launch_matches_hub_runtime_and_guest(self):
        _, t = self.scan()
        with patch.object(lifecycle, "run", side_effect=[
            subprocess.CompletedProcess([], 0, str(self.home) + "/\n"),
            subprocess.CompletedProcess([], 0, "")
        ]) as invoke:
            lifecycle.launch(t.layout, t.instance.name)
        self.assertEqual(invoke.call_args[0][0], [
            "/usr/bin/open", "-na", self.desktop, "--args", "--player", "--guest",
            f"--runtime-dir={self.home}/bst-run", "--present=embed", "--vm=Dual"
        ])

    def test_port_must_belong_to_the_selected_player(self):
        _, target = self.scan()
        adb = AdbSession(target.layout)
        result = subprocess.CompletedProcess([], 0, "player TCP *:5103 (LISTEN)\nplayer TCP *:5101 (LISTEN)\n")
        with patch("bluestacks_root.adb.instance_pids", return_value=[900]), patch(
                "bluestacks_root.adb.run", return_value=result):
            self.assertEqual([5103], adb._candidate_ports(target.instance))
        with patch("bluestacks_root.adb.instance_pids", return_value=[]):
            self.assertEqual([], adb._candidate_ports(target.instance))

    def test_event_mode_reports_inventory_and_rejects_stale_or_ambiguous_request(self):
        for args, expected in [(["doctor"], "inventory"),
                               (["--snapshot", "stale", "--product", "air", "root", "--yes"], "error"),
                               (["root", "--yes", "--instance", "Dual"], "error"),
                               (["full-scrub", "--yes"], "error")]:
            output = StringIO()
            with contextlib.redirect_stdout(output), patch.object(cli, "execute") as run:
                rc = cli.main(["--events", "--state-dir", str(self.state), *args])
                run.assert_not_called()
            result = json.loads(output.getvalue())
            self.assertEqual(expected, result["event"])
            self.assertEqual(1, result["schema"])
            self.assertEqual(expected == "inventory", rc == 0)
        self.assertFalse(self.state.exists())
