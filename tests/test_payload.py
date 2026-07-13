import unittest

from bluestacks_root.errors import ValidationError
from bluestacks_root.payload import validate_package_name


class PayloadTests(unittest.TestCase):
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
