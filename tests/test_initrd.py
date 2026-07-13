import gzip
from pathlib import Path
import stat
import tempfile
import unittest

from bluestacks_root.cpio import Archive, Entry
from bluestacks_root.errors import ValidationError
from bluestacks_root.initrd import PATCH_BEGIN, is_patched, patch_initrd, unpatch_initrd
from bluestacks_root.payload import MagiskPayload


class InitrdTests(unittest.TestCase):
    def fixture(self, stage2=b"#!/boot/bin/sh\necho start\nexec /init\n") -> bytes:
        archive = Archive(
            [
                Entry(".", ino=1, mode=stat.S_IFDIR | 0o775, nlink=2),
                Entry("boot", ino=2, mode=stat.S_IFDIR | 0o775, nlink=2),
                Entry(
                    "boot/init",
                    b"#!/boot/bin/sh\nmount -t ext4 /dev/vdb1 /data\nexec sh /boot/stage2.sh\n",
                    ino=3,
                    mode=stat.S_IFREG | 0o775,
                ),
                Entry(
                    "boot/stage2.sh",
                    stage2,
                    ino=4,
                    mode=stat.S_IFREG | 0o664,
                    uid=1000,
                    gid=1000,
                    mtime=123456,
                ),
            ]
        )
        return gzip.compress(archive.to_bytes(), mtime=0)

    def payload(self):
        return MagiskPayload(
            Path("fake.apk"),
            "a" * 64,
            "example.magisk.manager",
            {
                "busybox": b"busybox",
                "magisk64": b"magisk64",
                "magiskboot": b"magiskboot",
                "magiskinit": b"magiskinit",
                "magiskpolicy": b"magiskpolicy",
                "stub.apk": b"stub",
                "util_functions.sh": b"util",
                "boot_patch.sh": b"boot",
                "addon.d.sh": b"addon",
            },
        )

    def test_patch_is_idempotent_and_gated(self):
        once = patch_initrd(self.fixture(), self.payload())
        twice = patch_initrd(once, self.payload())
        self.assertTrue(is_patched(twice))
        archive = Archive.from_bytes(gzip.decompress(twice))
        stage2 = archive.require("boot/stage2.sh").data.decode()
        self.assertEqual(1, stage2.count(PATCH_BEGIN))
        self.assertLess(stage2.index(PATCH_BEGIN), stage2.index("exec /init"))
        early = archive.require("boot/bsr/early.sh").data
        self.assertIn(b"/data/adb/.bsr_root", early)
        self.assertIn(b"/data/local/tmp/.bsr_root_request", early)
        self.assertIn(b"/data/local/tmp/.bsr_unroot_done", early)
        self.assertIn(b"BSR_UNROOT_OK", early)
        self.assertIn(b'BB=$M/busybox', early)
        self.assertIn(b'cmp -s', early)
        self.assertIn(b'chmod -R 0755', early)
        self.assertIn(b'.bsr_magisk_new', early)
        manifest = archive.require("boot/bsr/payload/.bsr_manifest").data.decode()
        self.assertIn("busybox\n", manifest)
        self.assertIn("config\n", manifest)
        patched_stage2 = archive.require("boot/stage2.sh")
        self.assertEqual((1000, 1000, 123456), (
            patched_stage2.uid,
            patched_stage2.gid,
            patched_stage2.mtime,
        ))

    def test_repatch_removes_obsolete_managed_payload_member(self):
        first_payload = self.payload()
        first_payload.files["obsolete"] = b"old"
        once = patch_initrd(self.fixture(), first_payload)
        twice = patch_initrd(once, self.payload())
        archive = Archive.from_bytes(gzip.decompress(twice))
        self.assertIsNone(archive.get("boot/bsr/payload/obsolete"))
        manifest = archive.require("boot/bsr/payload/.bsr_manifest").data
        self.assertNotIn(b"obsolete", manifest)

    def test_semantic_unpatch_removes_only_managed_tree_and_hook(self):
        patched = patch_initrd(self.fixture(), self.payload())
        clean = unpatch_initrd(patched)
        self.assertFalse(is_patched(clean))
        archive = Archive.from_bytes(gzip.decompress(clean))
        self.assertIsNone(archive.get("boot/bsr"))
        self.assertEqual(
            b"#!/boot/bin/sh\necho start\nexec /init\n",
            archive.require("boot/stage2.sh").data,
        )

    def test_refuses_ambiguous_handoff(self):
        with self.assertRaises(ValidationError):
            patch_initrd(self.fixture(b"exec /init\nexec /init\n"), self.payload())

    def test_installed_bluestacks_initrd_is_supported_when_present(self):
        path = Path("/Applications/BlueStacks.app/Contents/img/initrd_hvf.img")
        if not path.exists():
            self.skipTest("BlueStacks Air is not installed")
        patched = patch_initrd(path.read_bytes(), self.payload())
        self.assertTrue(is_patched(patched))


if __name__ == "__main__":
    unittest.main()
