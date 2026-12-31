"""Offline checks for the candidate build entry. No toolchain, board or network. Needs git."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_candidate as c

r2 = c.r2
LOG = (b"Sketch uses 2048 bytes (0%) of program storage space. Maximum is 2097152 bytes.\n"
       b"Global variables use 10 bytes (10%) of dynamic memory, leaving 90 bytes for local variables. "
       b"Maximum is 100 bytes.\n")


class CandidateTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.lock = json.loads(r2.LOCK.read_bytes())

    def test_commit_must_be_a_full_id(self):
        with patch.object(c.subprocess, "check_output", side_effect=AssertionError("git called")):
            for bad in ("HEAD", "3293bdd", "--output=x", "A" * 40, "g" * 40, "0" * 39, "0" * 41, ""):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "40-character"):
                    c.sketch_archive(bad)

    def test_archive_is_the_committed_tree(self):
        repo = self.root / "repo"
        sketch = repo / "firmware/RNode_Firmware"
        (sketch / "tests").mkdir(parents=True)
        (self.root / "hooks").mkdir()

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(repo), "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
                 "-c", f"core.hooksPath={self.root / 'hooks'}", "-c", "user.name=test",
                 "-c", "user.email=test@example.invalid", *args]).decode("ascii").strip()

        git("init", "-q")
        (sketch / "RNode_Firmware.ino").write_bytes(b"one\r\n")
        (sketch / "tests/t.py").write_bytes(b"two\n")
        (repo / "outside.txt").write_bytes(b"not sketch")
        git("add", "-A")
        git("commit", "-qm", "sketch")
        commit = git("rev-parse", "HEAD")
        (sketch / "RNode_Firmware.ino").write_bytes(b"uncommitted")
        with patch.object(c, "SKETCH", sketch):
            tree, raw = c.sketch_archive(commit)
            self.assertEqual(tree, git("rev-parse", "HEAD:firmware/RNode_Firmware"))
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
            self.assertEqual(files, {"RNode_Firmware.ino": b"one\r\n", "tests/t.py": b"two\n"})
            with self.assertRaisesRegex(ValueError, "Not a commit"):
                c.sketch_archive(tree)

    def make_out(self, partition=b"p"):
        work = self.root / "work"
        (work / "out").mkdir(parents=True)
        elf = b"fake compiler output"
        image = bytearray(2048)
        image[0], image[12], image[23] = 0xe9, 9, 1
        image[0xb0:0xd0] = bytes.fromhex(r2.sha(elf))
        image[-32:] = bytes.fromhex(r2.sha(image[:-32]))
        (work / "out/RNode_Firmware.ino.bin").write_bytes(image)
        (work / "out/RNode_Firmware.ino.elf").write_bytes(elf)
        (work / "out/RNode_Firmware.ino.partitions.bin").write_bytes(partition)
        (work / "build.log").write_bytes(LOG)
        self.lock["expected"]["partition_sha256"] = r2.sha(b"p")
        return work, bytes(image)

    def test_receipt_never_claims_approval(self):
        work, image = self.make_out()
        receipt = json.loads(c.record(work, self.lock, "a" * 40, "b" * 40, "c" * 64))
        self.assertEqual(receipt["status"], "unqualified candidate")
        self.assertIs(receipt["approved"], False)
        self.assertIs(receipt["hardware_tested"], False)
        self.assertIs(receipt["matches_3c2ec00_release"], False)
        self.assertEqual((receipt["flash_bytes"], receipt["static_ram_bytes"]), (2048, 10))
        self.assertEqual(receipt["export"], "RNode-V4-PA-R2-candidate-aaaaaaaaaaaa.application.bin")
        self.assertEqual((work / receipt["export"]).read_bytes(), image)
        self.assertEqual(json.loads((work / "candidate-receipt.json").read_bytes()), receipt)
        self.assertFalse((work / "verification.json").exists())
        self.assertFalse((work / "RNode-V4-PA-R2-3c2ec00.application.bin").exists())

    def test_partition_drift_exports_nothing(self):
        work, _ = self.make_out(partition=b"other")
        with self.assertRaisesRegex(ValueError, "Partition"):
            c.record(work, self.lock, "a" * 40, "b" * 40, "c" * 64)
        self.assertEqual(list(work.glob("*.bin")) + list(work.glob("*.json")), [])

    @unittest.skipUnless(os.name == "nt", "Windows tool lock")
    def test_refuses_before_source_or_compile(self):
        work = self.root / "exists"
        work.mkdir()
        with patch.object(c, "sketch_archive", side_effect=AssertionError("unexpected")), \
                patch.object(c.subprocess, "run", side_effect=AssertionError("unexpected")):
            with self.assertRaisesRegex(ValueError, "must be new"):
                c.build(self.root / "tools", self.root / "gcc", work, "a" * 40)


if __name__ == "__main__":
    unittest.main()
