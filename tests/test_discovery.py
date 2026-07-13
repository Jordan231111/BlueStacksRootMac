from pathlib import Path
import plistlib
import tempfile
import unittest

from bluestacks_root.discovery import (
    discover_app,
    discover_data_dir,
    discover_instances,
    select_instance,
)
from bluestacks_root.models import BlueStacksLayout


class DiscoveryTests(unittest.TestCase):
    def fixture(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        engine = root / "Engine"
        for name in ("Tiramisu64", "Tiramisu64_1"):
            folder = engine / name
            folder.mkdir(parents=True)
            (folder / "data.qcow2").write_bytes(b"data")
        (root / "bluestacks.conf").write_text(
            'bst.instance.Tiramisu64.adb_port="5555"\n'
            'bst.instance.Tiramisu64.status.adb_port="5555"\n'
            'bst.instance.Tiramisu64.display_name="Primary"\n'
            'bst.instance.Tiramisu64.enable_root_access="0"\n'
            'bst.instance.Tiramisu64_1.adb_port="5565"\n'
            'bst.instance.Tiramisu64_1.display_name="Clone"\n'
            'bst.instance.Tiramisu64_1.enable_root_access="0"\n'
        )
        return BlueStacksLayout(
            app=root / "BlueStacks.app",
            version="test",
            executable=root / "BlueStacks",
            adb=root / "hd-adb",
            aapt=root / "hd-aapt",
            initrd=root / "initrd.img",
            data_dir=root,
            conf=root / "bluestacks.conf",
            player_log=root / "Logs" / "Player.log",
        )

    def test_parses_dynamic_instance_names_and_ports(self):
        layout = self.fixture()
        instances = discover_instances(layout)
        by_name = {item.name: item for item in instances}
        self.assertEqual(5555, by_name["Tiramisu64"].runtime_adb_port)
        self.assertEqual(5565, by_name["Tiramisu64_1"].adb_port)
        self.assertEqual("Clone", by_name["Tiramisu64_1"].display_name)

    def test_explicit_display_name_selection(self):
        layout = self.fixture()
        self.assertEqual("Tiramisu64_1", select_instance(layout, "Clone").name)

    def test_explicit_data_dir_is_honored_exactly(self):
        layout = self.fixture()
        self.assertEqual(layout.data_dir.resolve(), discover_data_dir(layout.data_dir))

    def test_explicit_app_is_honored_exactly(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = Path(temp.name) / "Custom BlueStacks.app"
        macos = app / "Contents" / "MacOS"
        macos.mkdir(parents=True)
        (app / "Contents" / "img").mkdir()
        executable = macos / "BlueStacks"
        executable.write_bytes(b"#!/bin/sh\n")
        executable.chmod(0o755)
        with (app / "Contents" / "Info.plist").open("wb") as handle:
            plistlib.dump(
                {
                    "CFBundleIdentifier": "com.now.gg.BlueStacks",
                    "CFBundleExecutable": "BlueStacks",
                    "CFBundleVersion": "9.9.9",
                },
                handle,
            )
        selected, version, selected_executable = discover_app(app)
        self.assertEqual(app.resolve(), selected)
        self.assertEqual("9.9.9", version)
        self.assertEqual(executable.resolve(), selected_executable)


if __name__ == "__main__":
    unittest.main()
