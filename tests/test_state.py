from pathlib import Path
import tempfile
import unittest

from bluestacks_root.state import StateStore, file_sha256
from bluestacks_root.errors import ValidationError


class StateTests(unittest.TestCase):
    def test_backup_is_content_addressed_and_state_is_atomic(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory))
            first = store.backup_bytes(b"pristine")
            second = store.backup_bytes(b"pristine")
            self.assertEqual(first, second)
            self.assertEqual(file_sha256(first), first.stem)
            state = {"schema": 1, "instances": {"A": {"rooted": True}}}
            store.save(state)
            self.assertEqual(state, store.load())

    def test_rejects_unsafe_stage_name_and_damaged_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory))
            with self.assertRaises(ValidationError):
                store.stage_bytes(b"x", "../escape")
            backup = store.backup_bytes(b"pristine")
            backup.write_bytes(b"damaged")
            with self.assertRaises(ValidationError):
                store.backup_bytes(b"pristine")


if __name__ == "__main__":
    unittest.main()
