from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from bluestacks_root.errors import ValidationError
from bluestacks_root.system_image import (
    COPIED, HEADER, Partition, _apply, _extract, inspect_qcow, stage_cleanup,
)


class SystemImageTests(unittest.TestCase):
    block = 4096

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.image = self.base / "Root.qcow2"
        size = self.block
        data = bytearray(7 * size)
        HEADER.pack_into(data, 0, b"QFI\xfb", 3, 0, 0, 12, size * 16, 0, 1,
                         size, 2 * size, 1, 0, 0, 0, 0, 0, 4, 104)
        struct.pack_into(">Q", data, size, COPIED | (4 * size))
        struct.pack_into(">Q", data, 2 * size, 3 * size)
        struct.pack_into(">7H", data, 3 * size, *([1] * 7))
        struct.pack_into(">QQ", data, 4 * size, COPIED | (5 * size), COPIED | (6 * size))
        data[5 * size + 450] = 0x83
        struct.pack_into("<II", data, 5 * size + 454, 8, 120)
        data[5 * size + 510:5 * size + 512] = b"\x55\xaa"
        data[6 * size + 1080:6 * size + 1082] = b"\x53\xef"
        self.raw = self.base / "partition.ext4"
        self.target = self.base / "staged.qcow2"
        self.image.write_bytes(data)

    def test_only_allocated_partition_data_changes(self):
        original = self.image.read_bytes()
        self.target.write_bytes(original)
        with self.image.open("rb") as handle:
            part = inspect_qcow(handle)
            self.assertEqual(Partition(self.block, self.block, self.block * 15,
                                       {0: self.block * 5, self.block: self.block * 6}), part)
            _extract(handle, part, self.raw)
            with self.raw.open("r+b") as f:
                f.seek(2000)
                f.write(b"test")
            _apply(handle, part, self.raw, self.target)
        self.assertEqual(original, self.image.read_bytes())
        start = self.block * 6 + 2000
        self.assertEqual(original[:start] + b"test" + original[start + 4:], self.target.read_bytes())

    def test_rejects_unsupported_geometry_and_aliasing(self):
        original = self.image.read_bytes()
        for offset, fmt, value in [
            (0, ">I", 0), (8, ">Q", 64), (20, ">I", 60), (32, ">I", 1),
            (60, ">I", 1), (72, ">Q", 1), (3 * self.block + 12, ">H", 2),
            (4 * self.block, ">Q", COPIED | self.block),
            (4 * self.block, ">Q", COPIED | (6 * self.block)),
            (4 * self.block, ">Q", COPIED | (1 << 62)),
            (5 * self.block + 462, "B", 1), (5 * self.block + 454, "<I", 0),
            (6 * self.block + 1080, "<H", 0),
        ]:
            with self.subTest(offset=offset, value=value):
                data = bytearray(original)
                struct.pack_into(fmt, data, offset, value)
                self.image.write_bytes(data)
                with self.image.open("rb") as f, self.assertRaises(ValidationError):
                    inspect_qcow(f)

    def test_refuses_edit_that_allocates_new_clusters(self):
        self.target.write_bytes(self.image.read_bytes())
        with self.image.open("rb") as f:
            part = inspect_qcow(f)
            _extract(f, part, self.raw)
            with self.raw.open("r+b") as edit:
                edit.seek(self.block)
                edit.write(b"x")
            with self.assertRaisesRegex(ValidationError, "allocating"):
                _apply(f, part, self.raw, self.target)

    def test_unknown_vendor_file_cannot_be_removed(self):
        original = self.image.read_bytes()
        with patch("bluestacks_root.system_image._tool"), patch(
                "bluestacks_root.system_image._check"), patch(
                "bluestacks_root.system_image._inspect", return_value="Type: symlink") as command:
            with self.assertRaisesRegex(ValidationError, "attributes"):
                stage_cleanup(self.image, self.base / "work", "a" * 64)
        self.assertEqual(1, command.call_count)
        self.assertEqual(original, self.image.read_bytes())

    def test_never_edits_instance_disks(self):
        with self.assertRaisesRegex(ValidationError, "unexpected system disk"):
            stage_cleanup(self.base / "data.qcow2", self.base, "a" * 64)
