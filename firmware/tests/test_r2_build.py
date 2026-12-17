"""Offline unit checks. No toolchain, board or review package required."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_r2 as r2


class BuildTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.lock = json.loads(r2.LOCK.read_bytes())

    def test_command(self):
        args = r2.command(self.root / "tools", self.root / "gcc", self.root, self.lock)
        self.assertEqual(args[3], "compile")
        self.assertEqual(args[args.index("--jobs") + 1], "1")
        self.assertEqual(args[args.index("--fqbn") + 1], "esp32:esp32:esp32s3:CDCOnBoot=cdc")
        self.assertIn("build.partitions=no_ota", args)
        self.assertFalse({"--upload", "--port", "upload", "--export-binaries"} & set(args))
        flags = next(a for a in args if a.startswith("compiler.cpp.extra_flags="))
        self.assertTrue(flags.startswith("compiler.cpp.extra_flags=-DBOARD_MODEL=0x3F "
                                         "-DSTUDIO_GNSS_HELTEC_V4_R2=1 -DSTUDIO_BATTERY_GPS=1 "
                                         "-DSTUDIO_RELAY=1 -ffile-prefix-map="))

    def test_tree_identity(self):
        p = self.root / "a"
        p.write_bytes(b"file1")
        old = r2.tree_digest(self.root)
        p.touch()
        self.assertEqual(r2.tree_digest(self.root), old)
        p.write_bytes(b"file2")
        self.assertNotEqual(r2.tree_digest(self.root), old)
        p.write_bytes(b"file1")
        p.rename(self.root / "b")
        self.assertNotEqual(r2.tree_digest(self.root), old)

    def test_source(self):
        source = self.root / "source.zip"
        with zipfile.ZipFile(source, "w") as z:
            z.comment = self.lock["revision"].encode()
            z.writestr("RNode_Firmware.ino", b"test")
        raw = source.read_bytes()
        self.lock["source_sha256"] = r2.sha(raw)
        self.assertEqual(r2.source_bytes(source, self.lock), raw)
        review = self.root / "review.zip"
        with zipfile.ZipFile(review, "w") as z:
            z.writestr("RNode_Firmware-source.zip", raw)
        self.lock["review_sha256"] = r2.sha(review.read_bytes())
        self.assertEqual(r2.source_bytes(review, self.lock), raw)
        source.write_bytes(raw + b"!")
        with self.assertRaisesRegex(ValueError, "Expected"):
            r2.source_bytes(source, self.lock)
        self.lock["revision"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "revision"):
            r2.source_bytes(review, self.lock)

    def make_image(self):
        elf = b"fake compiler output"
        image = bytearray(2048)
        image[0], image[12], image[23] = 0xe9, 9, 1
        image[0xb0:0xd0] = bytes.fromhex(r2.sha(elf))
        image[-32:] = bytes.fromhex(r2.sha(image[:-32]))
        part = b"example"
        self.app = self.root / "RNode_Firmware.ino.bin"
        self.app.write_bytes(image)
        (self.root / "RNode_Firmware.ino.elf").write_bytes(elf)
        self.part = self.root / "RNode_Firmware.ino.partitions.bin"
        self.part.write_bytes(part)
        self.lock["expected"] = {"length": len(image), "sha256": r2.sha(image),
                                 "runtime": image[-32:].hex(), "partition_sha256": r2.sha(part),
                                 "elf_sha256": r2.sha(elf)}
        return image

    def test_partition_must_also_match(self):
        self.make_image()
        self.assertTrue(r2.image_report(self.root, self.lock)["matched"])
        self.part.write_bytes(b"changed")
        self.assertFalse(r2.image_report(self.root, self.lock)["matched"])

    def test_app_drift(self):
        image = self.make_image()
        image[25] = 9
        self.app.write_bytes(image)
        with self.assertRaisesRegex(ValueError, "Appended"):
            r2.image_report(self.root, self.lock)
        image[-32:] = bytes.fromhex(r2.sha(image[:-32]))
        self.app.write_bytes(image)
        self.assertFalse(r2.image_report(self.root, self.lock)["matched"])

    def test_elf_drift(self):
        self.make_image()
        (self.root / "RNode_Firmware.ino.elf").write_bytes(b"other ELF")
        with self.assertRaisesRegex(ValueError, "ELF"):
            r2.image_report(self.root, self.lock)

    def test_wrong_chip(self):
        image = self.make_image()
        image[12] = 0
        self.app.write_bytes(image)
        with self.assertRaisesRegex(ValueError, "S3"):
            r2.image_report(self.root, self.lock)

    def test_oversize(self):
        self.make_image()
        self.app.write_bytes(b"z" * (0x200000 + 1))
        with self.assertRaisesRegex(ValueError, "length"):
            r2.image_report(self.root, self.lock)

    @unittest.skipUnless(sys.platform == "win32", "Windows path checks")
    def test_reuse_disallowed_before_compiling(self):
        for path, error in ((self.root, "must be new"),
                            (self.root / "tools" / "work", "separate"),
                            (self.root / "bad name", "local path")):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, error):
                r2.build(self.root / "tools", self.root / "gcc", path)


if __name__ == "__main__":
    unittest.main()
