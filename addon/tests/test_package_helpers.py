import os
import tempfile
import unittest

import importlib.util

_PACKAGE_PATH = os.path.join(os.path.dirname(__file__), "..", "core", "package.py")
_SPEC = importlib.util.spec_from_file_location("upkg_package_under_test", _PACKAGE_PATH)
package = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(package)


class PackageHelperTests(unittest.TestCase):
    def test_texture_stem_normalization(self):
        self.assertEqual(package.normalized_texture_stem("Base Colorsuit_Blue-Harness.PNG"),
                         "basecolorsuitblueharness")
        self.assertEqual(package.normalized_texture_stem("Black.png"), "black")

    def test_copy_asset_preserves_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            source = os.path.join(temp, "source.bin")
            target_dir = os.path.join(temp, "nested", "output")
            target = os.path.join(target_dir, "copy.bin")
            with open(source, "wb") as stream:
                stream.write(b"UPKGBlend 1.3.62 test")
            package.ensure_directory(target_dir)
            package.copy_asset(source, target)
            with open(target, "rb") as stream:
                self.assertEqual(stream.read(), b"UPKGBlend 1.3.62 test")

    def test_safe_join_still_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                package.safe_join(temp, "../escape.txt")


if __name__ == "__main__":
    unittest.main()
