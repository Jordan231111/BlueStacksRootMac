import gzip
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from bluestacks_root.cpio import Archive, Entry
from bluestacks_root.initrd import patch_initrd
from bluestacks_root.errors import ValidationError
from bluestacks_root.models import BlueStacksLayout, Instance
from bluestacks_root.payload import MagiskPayload
from bluestacks_root.pipeline import Pipeline
from bluestacks_root.state import StateStore


class PipelinePureTests(unittest.TestCase):
    @staticmethod
    def _clean_initrd() -> bytes:
        archive = Archive(
            [
                Entry(".", ino=1, mode=stat.S_IFDIR | 0o755, nlink=2),
                Entry("boot", ino=2, mode=stat.S_IFDIR | 0o755, nlink=2),
                Entry(
                    "boot/init",
                    b"/data stage2.sh",
                    ino=3,
                    mode=stat.S_IFREG | 0o755,
                ),
                Entry(
                    "boot/stage2.sh",
                    b"#!/bin/sh\nexec /init\n",
                    ino=4,
                    mode=stat.S_IFREG | 0o755,
                ),
            ]
        )
        return gzip.compress(archive.to_bytes(), mtime=0)

    def test_su_inventory_accepts_only_magisk_links(self):
        inventory = "/system/bin/su|link|/sbin/magisk\n/sbin/su|link|./magisk\n"
        self.assertEqual([], Pipeline._classify_su_inventory(inventory))

    def test_su_inventory_rejects_files_and_foreign_links(self):
        inventory = "/system/xbin/su|file|\n/vendor/bin/su|link|busybox\n"
        self.assertEqual(
            ["/system/xbin/su", "/vendor/bin/su"],
            Pipeline._classify_su_inventory(inventory),
        )

    def test_vendor_paths_foreign_binaries_and_running_helpers_fail(self):
        for line in ("/system/xbin/bstk/su|vendor|", "/boot/bin/su|link|/boot/bin/busybox",
                     "/vendor/bin/su|foreign|./magisk", "/data/local/tmp/su|link|./not-magisk",
                     "/system/xbin/bstk/su (deleted)|process|"):
            self.assertEqual([line.split("|")[0]], Pipeline._classify_su_inventory(line))

    def test_ambiguous_vendor_file_is_never_silently_removed(self):
        from unittest.mock import Mock
        adb = Mock()
        adb.shell.return_value = "absent"
        self.assertIsNone(Pipeline._vendor_identity(adb))
        adb.shell.return_value = "a" * 64 + "  /system/xbin/bstk/su"
        self.assertEqual(Pipeline._vendor_identity(adb), "a" * 64)
        for value in ("", "unknown", "permission denied", "a" * 64 + "  /system/xbin/su"):
            adb.shell.return_value = value
            with self.assertRaises(ValidationError):
                Pipeline._vendor_identity(adb)

    def test_manager_environment_requires_aligned_versions(self):
        databin = "MAGISK_VER='31.0-kitsune'\nMAGISK_VER_CODE=31000"
        package = "versionCode=31000 minSdk=23\nversionName=31.0-kitsune"
        self.assertEqual(
            [],
            Pipeline._manager_environment_failures(
                "31.0-kitsune:MAGISK:R (31000)", databin, package
            ),
        )
        failures = Pipeline._manager_environment_failures(
            "31.0-kitsune:MAGISK:R (31000)",
            "BAD:busybox\n" + databin,
            "versionCode=99999\nversionName=31.0-kitsune",
        )
        self.assertTrue(any("incomplete" in item for item in failures))
        self.assertTrue(any("mismatch" in item for item in failures))

    def test_kitsune_next_checks_both_version_codes(self):
        daemon = "example:MAGISK:R (31100)"
        databin = "MAGISK_VER='example'\nMAGISK_VER_CODE=31100\nKITSUNE_APP_VERSION_CODE=31036"
        app = "versionName=example\nversionCode=31036"
        verify = Pipeline._manager_environment_failures
        self.assertEqual([], verify(daemon, databin, app))
        self.assertTrue(verify(daemon, databin, app.replace("31036", "31100")))
        self.assertTrue(verify(daemon.replace("31100", "31036"), databin, app))
        self.assertTrue(verify(daemon, databin, app.replace("example", "different")))

    def test_repatch_preserves_first_byte_exact_factory_baseline(self):
        clean = self._clean_initrd()
        payload = MagiskPayload(
            Path("fake.apk"),
            "a" * 64,
            "example.magisk",
            {"busybox": b"busybox", "magisk64": b"magisk64"},
        )
        patched = patch_initrd(clean, payload)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initrd = root / "initrd.img"
            initrd.write_bytes(patched)
            state = StateStore(root / "state")
            backup = state.backup_bytes(clean)
            layout = BlueStacksLayout(
                app=root / "BlueStacks.app",
                version="1.2.3",
                executable=root / "player",
                adb=root / "adb",
                aapt=root / "aapt",
                initrd=initrd,
                data_dir=root,
                conf=root / "bluestacks.conf",
                player_log=root / "Player.log",
            )
            pipeline = Pipeline(layout, state)
            saved = {
                "initrd": {
                    "path": str(initrd),
                    "app_version": "1.2.3",
                    "base_sha256": backup.stem,
                    "backup": str(backup),
                }
            }
            baseline, selected = pipeline._baseline_for_patch(patched, True, saved)
            self.assertEqual(clean, baseline)
            self.assertEqual(backup, selected)

    def _operation_fixture(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        initrd = root / "initrd.img"
        initrd.write_bytes(self._clean_initrd())
        conf = root / "bluestacks.conf"
        conf.write_text(
            'bst.enable_adb_access="0"\n'
            'bst.instance.Test.enable_root_access="0"\n'
            'bst.instance.Test.adb_port="5555"\n'
        )
        layout = BlueStacksLayout(
            app=root / "BlueStacks.app",
            version="1.2.3",
            executable=root / "player",
            adb=root / "adb",
            aapt=root / "aapt",
            initrd=initrd,
            data_dir=root,
            conf=conf,
            player_log=root / "Player.log",
        )
        instance = Instance("Test", "Test", 5555, None, root / "data.qcow2", 0)
        payload = MagiskPayload(
            root / "Magisk.apk",
            "a" * 64,
            "example.magisk",
            {"busybox": b"busybox", "magisk64": b"magisk64"},
        )
        return layout, instance, payload, StateStore(root / "state")

    def test_root_failure_after_staging_discards_guest_changes(self):
        layout, instance, payload, state = self._operation_fixture()
        pipeline = Pipeline(layout, state)
        with (
            patch("bluestacks_root.pipeline.select_instance", return_value=instance),
            patch("bluestacks_root.pipeline.extract_magisk", return_value=payload),
            patch("bluestacks_root.pipeline.stop"),
            patch("bluestacks_root.pipeline.AdbSession"),
            patch.object(pipeline, "_online_stage_request"),
            patch.object(
                pipeline,
                "_host_patch",
                side_effect=ValidationError("simulated host failure"),
            ),
            patch.object(pipeline, "_discard_staged_online") as discard,
        ):
            with self.assertRaisesRegex(ValidationError, "simulated host failure"):
                pipeline.root("Test", payload.apk_path)
        discard.assert_called_once_with(instance, "example.magisk", uninstall=True)
        self.assertEqual({"schema": 1, "instances": {}}, state.load())

    def test_refuses_shared_payload_change_with_recorded_root(self):
        layout, instance, payload, state = self._operation_fixture()
        first = patch_initrd(layout.initrd.read_bytes(), payload)
        layout.initrd.write_bytes(first)
        state.save(
            {
                "schema": 1,
                "instances": {"Test": {"rooted": True}},
                "initrd": {"payload_sha256": payload.apk_sha256},
            }
        )
        changed = MagiskPayload(
            payload.apk_path,
            "b" * 64,
            payload.package_name,
            payload.files,
        )
        pipeline = Pipeline(layout, state)
        with (
            patch("bluestacks_root.pipeline.select_instance", return_value=instance),
            patch("bluestacks_root.pipeline.extract_magisk", return_value=changed),
        ):
            with self.assertRaisesRegex(ValidationError, "shared Magisk payload"):
                pipeline.root("Test", changed.apk_path)

    def test_root_refuses_missing_hook_without_app_update(self):
        layout, instance, payload, state = self._operation_fixture()
        state.save(
            {
                "schema": 1,
                "instances": {"Test": {"rooted": True}},
                "initrd": {
                    "path": str(layout.initrd),
                    "app_version": layout.version,
                    "payload_sha256": payload.apk_sha256,
                },
            }
        )
        pipeline = Pipeline(layout, state)
        with (
            patch("bluestacks_root.pipeline.select_instance", return_value=instance),
            patch("bluestacks_root.pipeline.extract_magisk", return_value=payload),
        ):
            with self.assertRaisesRegex(ValidationError, "managed host hook is absent"):
                pipeline.root("Test", payload.apk_path)

    def test_root_accepts_missing_hook_after_app_update(self):
        layout, instance, payload, state = self._operation_fixture()
        state.save(
            {
                "schema": 1,
                "instances": {"Test": {"rooted": True}},
                "initrd": {
                    "path": str(layout.initrd),
                    "app_version": "1.2.2",
                    "payload_sha256": payload.apk_sha256,
                },
            }
        )
        pipeline = Pipeline(layout, state)
        with (
            patch("bluestacks_root.pipeline.select_instance", return_value=instance),
            patch("bluestacks_root.pipeline.extract_magisk", return_value=payload),
            patch("bluestacks_root.pipeline.stop"),
            patch("bluestacks_root.pipeline.AdbSession"),
            patch.object(pipeline, "_online_stage_request"),
            patch.object(
                pipeline,
                "_host_patch",
                side_effect=ValidationError("simulated host failure"),
            ),
            patch.object(pipeline, "_discard_staged_online") as discard,
        ):
            with self.assertRaisesRegex(ValidationError, "simulated host failure"):
                pipeline.root("Test", payload.apk_path)
        discard.assert_called_once_with(instance, "example.magisk", uninstall=False)

    def test_unroot_refuses_unprovable_cleanup_without_host_hook(self):
        layout, instance, _, state = self._operation_fixture()
        state.save(
            {"schema": 1, "instances": {"Test": {"rooted": True}}}
        )
        pipeline = Pipeline(layout, state)
        with (
            patch("bluestacks_root.pipeline.select_instance", return_value=instance),
            patch.object(pipeline, "_unroot_online") as online,
        ):
            with self.assertRaisesRegex(ValidationError, "cannot be proved"):
                pipeline.unroot("Test")
        online.assert_not_called()


if __name__ == "__main__":
    unittest.main()
