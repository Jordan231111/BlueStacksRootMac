import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bluestacks_root import state
from bluestacks_root.errors import CommandError, ValidationError


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="BSR test 'quoted' ")
        self.addCleanup(work.cleanup)
        base = Path(work.name).resolve()
        (base / "img").mkdir()
        self.target = base / "img/initrd_hvf.img"
        self.backup = base / "copy"
        self.staged = base / "next"
        self.backup.write_bytes(b"original")
        self.target.write_bytes(b"original")
        self.staged.write_bytes(b"replacement")
        self.old = state.file_sha256(self.target)
        self.new = state.file_sha256(self.staged)

    def replace(self, staged=None, digest=None):
        # Fake root-owned metadata only. No privileged process is started.
        original = Path.stat

        def metadata(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            if path in {self.target, self.target.parent}:
                attrs = list(value)
                attrs[4] = 0
                attrs[0] &= ~0o022
                return os.stat_result(attrs)
            return value
        with patch.object(Path, "stat", metadata):
            state.privileged_replace(staged or self.staged, self.target, digest or self.new,
                                     log=lambda _: None, before_sha256=self.old,
                                     backup=self.backup, native=True, product="desktop")

    def test_cancel_denial_and_failure_do_not_fall_back(self):
        for reply in ["User canceled. (-128)", "Not authorized.", "command failed"]:
            with patch.object(state, "run", return_value=SimpleNamespace(
                    returncode=1, stdout=reply)) as run:
                with self.assertRaisesRegex(CommandError, "cancelled" if "-128" in reply else "denied"):
                    self.replace()
                run.assert_called_once()
                args = run.call_args[0][0]
                self.assertEqual(args[0], "/usr/bin/osascript")
                self.assertIn("BlueStacks Desktop", args[3])
                self.assertNotIn(str(self.staged), args[2])
                self.assertEqual(self.target.read_bytes(), b"original")

    def test_unchanged_image_needs_no_approval(self):
        with patch.object(state, "run") as run:
            self.replace(self.backup, self.old)
            run.assert_not_called()

    def test_tampering_with_any_input_prevents_authorization(self):
        for path in (self.target, self.backup, self.staged):
            previous = path.read_bytes()
            path.write_bytes(b"changed")
            with patch.object(state, "run") as run, self.assertRaises(ValidationError):
                self.replace()
            run.assert_not_called()
            path.write_bytes(previous)

    def test_unexpected_location_and_symlink_refused(self):
        link = self.staged.parent / "redirect"
        link.symlink_to(self.staged)
        with patch.object(state, "run") as run, self.assertRaises(ValidationError):
            self.replace(link)
        run.assert_not_called()
        self.target = self.backup
        with self.assertRaises(ValidationError):
            self.replace()

    @unittest.skipUnless(sys.platform == "darwin", "macOS system utilities")
    def test_both_images_are_verified_before_either_is_replaced(self):
        root = self.target.with_name("Root.qcow2")
        root.write_bytes(b"original")
        script = state._AUTHORIZE.replace(" with prompt explanation with administrator privileges", "")
        cmd = ["/usr/bin/osascript", "-e", script, "test", "/usr/bin/env", "-i",
               "PATH=/usr/bin:/bin", "/bin/sh", "-c", state._REPLACE_SCRIPT, "test"]
        for path in (self.target, root):
            before = path.stat()
            cmd.extend([self.staged, path, self.backup, self.old, self.new,
                        str(before.st_uid), str(before.st_gid), f"{before.st_mode & 0o777:o}",
                        str(before.st_ino)])
        root.write_bytes(b"changed")
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual(self.target.read_bytes(), b"original")
        root.write_bytes(b"original")
        subprocess.run(cmd, check=True, capture_output=True)
        for path in (self.target, root):
            self.assertEqual(path.read_bytes(), b"replacement")
        self.assertEqual(len(list(root.parent.iterdir())), 2)

    @unittest.skipUnless(sys.platform == "darwin", "macOS system utilities")
    def test_actual_script_unprivileged_in_disposable_folder(self):
        # Exercise AppleScript quoting and the complete replacement, omitting
        # administrator approval and using only the test user's own files.
        self.assertIn("with prompt explanation with administrator privileges", state._AUTHORIZE)
        script = state._AUTHORIZE.replace(" with prompt explanation with administrator privileges", "")
        before = self.target.stat()
        cmd = ["/usr/bin/osascript", "-e", script, "test", "/usr/bin/env", "-i",
               "PATH=/usr/bin:/bin", "/bin/sh", "-c", state._REPLACE_SCRIPT, "test",
               self.staged, self.target, self.backup, self.old, self.new,
               str(before.st_uid), str(before.st_gid), f"{before.st_mode & 0o777:o}", str(before.st_ino)]
        subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual(self.target.read_bytes(), b"replacement")
        self.assertEqual(self.backup.read_bytes(), b"original")
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.assertEqual([self.target], list(self.target.parent.iterdir()))
