from pathlib import Path
import tempfile
import unittest

from bluestacks_root.config import BlueStacksConfig
from bluestacks_root.errors import ValidationError


class ConfigTests(unittest.TestCase):
    def make(self, text):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "bluestacks.conf"
        path.write_text(text)
        return path

    def test_atomic_edit_changes_only_requested_line(self):
        path = self.make(
            'bst.feature.rooting="0"\n'
            'bst.instance.Tiramisu64.enable_root_access="0"\n'
            'bst.instance.Tiramisu64.adb_port="5555"\n'
        )
        conf = BlueStacksConfig(path)
        conf.set_many(conf.root_updates("Tiramisu64", True))
        self.assertEqual(
            'bst.feature.rooting="1"\n'
            'bst.instance.Tiramisu64.enable_root_access="1"\n'
            'bst.instance.Tiramisu64.adb_port="5555"\n',
            path.read_text(),
        )

    def test_missing_required_key_fails_closed(self):
        path = self.make('bst.instance.Tiramisu64.adb_port="5555"\n')
        with self.assertRaises(ValidationError):
            BlueStacksConfig(path).set_many({"bst.enable_adb_access": "1"})


if __name__ == "__main__":
    unittest.main()
