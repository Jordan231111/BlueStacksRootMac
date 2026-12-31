from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import zipfile

from bluestacks_root.errors import ValidationError
from bluestacks_root.payload import extract_magisk, validate_package_name


class PayloadTests(unittest.TestCase):
    def test_bundled_apk_uses_its_arm64_core(self):
        apk = Path(__file__).resolve().parents[1] / "assets/MagiskMyStableBuild.apk"
        result = subprocess.CompletedProcess([], 0, "package: name='example.manager'")
        with patch("bluestacks_root.payload.run", return_value=result), zipfile.ZipFile(apk) as archive:
            payload = extract_magisk(apk, Path("aapt"))
            self.assertEqual(payload.files["magisk"], archive.read("lib/arm64-v8a/libmagisk.so"))
            self.assertNotIn("magisk64", payload.files)

    def test_package_name_is_ascii_and_shell_safe(self):
        self.assertEqual(
            "io.github.huskydg.magisk",
            validate_package_name("io.github.huskydg.magisk"),
        )
        for unsafe in ("magisk", "io.github.bad-name", "io.github.bad;id", "io.éxample.app"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValidationError):
                validate_package_name(unsafe)


if __name__ == "__main__":
    unittest.main()
