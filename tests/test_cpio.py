import stat
import unittest

from bluestacks_root.cpio import Archive, Entry
from bluestacks_root.errors import ValidationError


class CpioTests(unittest.TestCase):
    def fixture(self) -> Archive:
        return Archive(
            [
                Entry(".", ino=1, mode=stat.S_IFDIR | 0o775, nlink=2),
                Entry("boot", ino=2, mode=stat.S_IFDIR | 0o755, nlink=2),
                Entry("boot/init", b"#!/bin/sh\n", ino=3, mode=stat.S_IFREG | 0o775),
            ]
        )

    def test_round_trip_preserves_entries_and_metadata(self):
        original = self.fixture()
        parsed = Archive.from_bytes(original.to_bytes())
        self.assertEqual([e.name for e in original.entries], [e.name for e in parsed.entries])
        self.assertEqual(original.require("boot/init").data, parsed.require("boot/init").data)
        self.assertEqual(original.require("boot/init").mode, parsed.require("boot/init").mode)

    def test_upsert_is_idempotent(self):
        archive = self.fixture()
        archive.upsert_file("boot/init", b"new", 0o700)
        archive.upsert_file("boot/init", b"new", 0o700)
        self.assertEqual(1, len([e for e in archive.entries if e.name == "boot/init"]))
        self.assertEqual(b"new", archive.require("boot/init").data)

    def test_rejects_nonzero_trailing_data(self):
        with self.assertRaises(ValidationError):
            Archive.from_bytes(self.fixture().to_bytes() + b"bad")

    def test_rejects_parent_traversal_path(self):
        archive = self.fixture()
        archive.entries.append(
            Entry("../escape", b"bad", ino=9, mode=stat.S_IFREG | 0o644)
        )
        with self.assertRaises(ValidationError):
            Archive.from_bytes(archive.to_bytes())


if __name__ == "__main__":
    unittest.main()
