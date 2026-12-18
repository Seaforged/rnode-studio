"""Offline host checks. No ADB, emulator, Bluetooth stack or real device is used."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ANDROID = HERE.parent
JAVA = ANDROID / "app/src/main/java/org/seaforged/rnode/messenger"


class AndroidChecks(unittest.TestCase):
    def test_java(self):
        source = [JAVA / "BlePort.java", JAVA / "Ux.java"]
        source.extend(sorted((HERE / "java").rglob("*.java")))
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", temp, *source],
                           check=True, timeout=90)
            for suite in ("BlePortTest", "UxTest"):
                with self.subTest(suite=suite):
                    subprocess.run(["java", "-ea", "-cp", temp,
                                    "org.seaforged.rnode.messenger." + suite],
                                   check=True, timeout=90)

    def test_boot(self):
        # RNS is a process singleton and redirects stdout on shutdown. Run the
        # test in a clean process and check an explicit success marker.
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([sys.executable, "-IB", str(HERE / "boot_check.py"), temp],
                           check=True, timeout=60)
            self.assertEqual((Path(temp) / "result").read_text(), "ok")

    def test_offline_preparation(self):
        with tempfile.TemporaryDirectory() as temp:
            for stage in ("first", "cached", "cancel"):
                subprocess.run([sys.executable, "-IB", str(HERE / "prepare_check.py"), temp, stage],
                               check=True, timeout=40)
                self.assertEqual((Path(temp) / stage).read_text(), "ok")


if __name__ == "__main__":
    unittest.main()
