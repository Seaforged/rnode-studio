"""Offline regression cases for the 3c2ec00 private compiler-prefix compatibility patch."""
import json
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_r2 as r

GCC = Path("D:/Stage/gcc")
TOOLS = Path("D:/Stage/Tools")
WORK = Path("D:/Stage/Run")
SYNTHETIC = Path("C:/FakeOrigin/Toolchain-legacy")
LOCK = json.loads(r.LOCK.read_bytes())
FIXTURE_HASH = r.sha(str(SYNTHETIC).lower().encode("ascii"))


@unittest.skipUnless(os.name == "nt", "Windows-only legacy recipe")
class LegacyTests(unittest.TestCase):
    def test_relocated_fails_before_any_source_or_work(self):
        with patch.object(r, "source_bytes", side_effect=AssertionError("unexpected")):
            with patch.object(r.Path, "exists", return_value=False):
                for hint in (None, str(GCC), "C:/Somebody/Toolchain-legacy", ""):
                    with self.subTest(hint=hint), self.assertRaises(ValueError):
                        r.build(TOOLS, GCC, WORK, legacy_compiler_root=hint)

    def test_malformed_prefixes(self):
        for path in ("relative", "D:driveRelative", "//host/share/root", "C:/bad name",
                     "C:/old/../origin", "C:/root=other", "C:/root&other", "C:/é", "C:/old;extra"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                r.compiler_prefix(GCC, path)

    def test_wrong_hint_rejected_even_when_already_at_origin(self):
        with patch.object(r, "LEGACY_GCC_SHA256", FIXTURE_HASH):
            with self.assertRaises(ValueError):
                r.compiler_prefix(SYNTHETIC, GCC)

    def test_only_c_and_cpp_properties_change(self):
        with patch.object(r, "LEGACY_GCC_SHA256", FIXTURE_HASH):
            prefix = r.compiler_prefix(GCC, SYNTHETIC)
            self.assertEqual(prefix, r" -ffile-prefix-map=d:\stage\gcc=c:\fakeorigin\toolchain-legacy")
            self.assertEqual(prefix, r.compiler_prefix(GCC, "C:/FAKEorigin/toolchain-legacy/"))
            before = r.command(TOOLS, GCC, WORK, LOCK)
            after = r.command(TOOLS, GCC, WORK, LOCK, prefix)
            self.assertEqual(len(before), len(after))
            changes = []
            for a, b in zip(before, after):
                if a != b:
                    changes.append(a.split("=")[0])
                    self.assertEqual(a + prefix, b)
                    self.assertEqual(b.count("-ffile-prefix-map="), 3)
                    self.assertIn("-ffile-prefix-map=D:/Stage/Tools=/firmware ", b)
                    self.assertIn("-ffile-prefix-map=D:/Stage/Run=/firmware/build ", b)
            self.assertEqual(changes, ["compiler.cpp.extra_flags", "compiler.c.extra_flags"])
            self.assertFalse(set(after) & {"upload", "--upload", "--port", "--export-binaries"})
            self.assertEqual(after[after.index("--jobs")+1], "1")

    def test_legacy_command_unchanged(self):
        with patch.object(r, "LEGACY_GCC_SHA256", FIXTURE_HASH):
            for hint in (None, SYNTHETIC, SYNTHETIC.as_posix().upper()):
                self.assertEqual(r.compiler_prefix(SYNTHETIC, hint), "")

    def test_build_uses_validated_map(self):
        # Stop before even creating a work tree. No external tools execute.
        with patch.object(r, "LEGACY_GCC_SHA256", FIXTURE_HASH), \
                patch.object(r.Path, "exists", return_value=False), \
                patch.object(r, "compiler_prefix", wraps=r.compiler_prefix) as check, \
                patch.object(r, "source_bytes", side_effect=RuntimeError("before staging")):
            with self.assertRaisesRegex(RuntimeError, "before staging"):
                r.build(TOOLS, GCC, WORK, legacy_compiler_root=SYNTHETIC)
            check.assert_called_once_with(GCC, SYNTHETIC)

    def test_staged_command_reaches_execution_boundary_with_both_maps(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as source:
            source.writestr("stub.ino", "void setup() {}")
        with tempfile.TemporaryDirectory(dir=ROOT) as folder, \
                patch.object(r, "LEGACY_GCC_SHA256", FIXTURE_HASH), \
                patch.object(r, "source_bytes", return_value=data.getvalue()), \
                patch.object(r, "verify_tools"), patch.object(r.shutil, "copytree"), \
                patch.object(r.shutil, "copyfile"), \
                patch.object(r.subprocess, "run", side_effect=RuntimeError("dry stop")) as runner:
            work = Path(folder) / "out1"
            with self.assertRaisesRegex(RuntimeError, "dry stop"):
                r.build(TOOLS, GCC, work, legacy_compiler_root=SYNTHETIC)
            runner.assert_called_once()
            cmd = runner.call_args.args[0]
            self.assertTrue(cmd == json.loads((work / "command.json").read_bytes()))
            props = [a for a in cmd if a.startswith(("compiler.c.extra_flags=", "compiler.cpp.extra_flags="))]
            self.assertEqual(len(props), 2)
            self.assertTrue(all(a.endswith(r.compiler_prefix(GCC, SYNTHETIC)) for a in props))


if __name__ == "__main__":
    unittest.main()
