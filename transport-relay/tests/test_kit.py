"""The network kit recipe. Needs git and this repository's history: without them every check is skipped. It writes
temporary folders only, and starts no program of the kit."""
import contextlib
import errno
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import kit


def quiet(*args, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return kit.build(*args, **kw)


class Failing:
    """A file kit.build created itself, failing as a full disk does: half of a write lands and it raises, or all
    of it lands and the close raises."""
    def __init__(self, real, at):
        self.real, self.at = real, at

    def __enter__(self):
        return self

    def write(self, data):
        if self.at == "write":
            self.real.write(data[:len(data) // 2])
            raise OSError(errno.ENOSPC, "No space left on device")
        return self.real.write(data)

    def __exit__(self, *error):
        self.real.close()
        if self.at == "close":
            raise OSError(errno.EIO, "Input/output error")


def failing(end, at):
    """An open for kit.build. Every create is the real exclusive one. The output whose name ends so fails at that
    point, or was taken by another caller after the check for existing files."""
    def opened(path, mode):
        if str(path).endswith(end) and at == "taken":
            Path(path).write_bytes(b"theirs")
        real = open(path, mode)
        return Failing(real, at) if str(path).endswith(end) else real
    return opened


class Kit(unittest.TestCase):
    def setUp(self):
        try:
            self.head = kit.git(kit.ROOT, "rev-parse", "HEAD").decode().strip()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout")
        self.name = kit.PREFIX + self.head[:12]

    def folder(self):
        made = Path(tempfile.mkdtemp(prefix="kit-test-"))
        self.addCleanup(shutil.rmtree, made, True)
        return made

    def test_the_kit_holds_the_listed_committed_files_a_manifest_and_nothing_else(self):
        self.assertIn("docs/network-kit-field.md", kit.FILES)
        first, second = self.folder(), self.folder()
        made = quiet(first, self.head)
        self.assertEqual(made, first / (self.name + ".zip"))
        receipt = (first / (self.name + ".zip.sha256")).read_bytes()
        self.assertEqual(receipt, f"{hashlib.sha256(made.read_bytes()).hexdigest()}  {self.name}.zip\n".encode())
        self.assertEqual(sorted(p.name for p in first.iterdir()), [self.name + ".zip", self.name + ".zip.sha256"])
        # HEAD resolves to the same commit, and the same commit gives the same bytes.
        again = quiet(second)
        self.assertEqual((again.read_bytes(), Path(f"{again}.sha256").read_bytes()), (made.read_bytes(), receipt))
        with zipfile.ZipFile(made) as archive:
            self.assertEqual(sorted(archive.namelist()),
                             sorted(f"{self.name}/{p}" for p in kit.FILES + ("MANIFEST.txt",)))
            manifest = archive.read(f"{self.name}/MANIFEST.txt").decode()
            for words in (f"Kit: {self.name} Source commit: {self.head} Made by", "not a release, not published and "
                          "not signed", "Building it qualifies nothing", "e669de53a66b0ca2b903a7463986f8eb676cbe98",
                          "docs/validation/installed-kit77-field/RESULTS.md", "Separate attended Windows installed-kit",
                          "results apply only to those exact frozen kits; they do not qualify this build by construction",
                          "rns 1.6.2, lxmf 0.9.4 and "
                          "pyserial 3.5 exactly as linux/requirements.txt pins them",
                          "setup helper, six guides and the notices", "Native Linux is not qualified",
                          "On Windows install transport-relay/requirements-windows.txt instead, with CPython 3.11, "
                          "64-bit", "adds cryptography 46.0.4, cffi 2.0.0 and pycparser 3.0"):
                self.assertIn(words, " ".join(manifest.split()))
            listed = manifest.split("each file:\n")[1].splitlines()
            self.assertEqual(len(listed), len(kit.FILES))  # one line for each file and no other
            for path in kit.FILES:
                info = archive.getinfo(f"{self.name}/{path}")
                data = archive.read(info)
                committed = kit.git(kit.ROOT, "cat-file", "blob", f"{self.head}:{path}")
                self.assertNotIn(b"\r", committed, path)
                self.assertEqual(data, committed.replace(b"\n", b"\r\n") if path.endswith(".bat") else committed, path)
                mode = 0o755 if path.endswith(".sh") else 0o644
                self.assertEqual((info.external_attr >> 16, info.compress_type), (0o100000 | mode, zipfile.ZIP_STORED))
                self.assertIn(f"{hashlib.sha256(data).hexdigest()}  {len(data):>7}  {mode:04o}  {path}", listed)
        for path in kit.FILES:  # no venv, wheel, test, profile, identity or store, by name
            self.assertNotRegex(path, r"(?i)venv|\.whl|tests?[/_]|test_|identity|profile|history|storage|\.log|\.apk")

    def test_the_windows_lock_keeps_the_three_pins_and_adds_only_the_qualified_provider(self):
        def pins(path):
            lines = kit.git(kit.ROOT, "cat-file", "blob", f"{self.head}:{path}").decode("ascii").splitlines()
            return [line for line in lines if not line.startswith("#")]
        linux, windows = pins("linux/requirements.txt"), pins("transport-relay/requirements-windows.txt")
        self.assertEqual(windows[:3], linux)  # the same three wheels, byte for byte
        self.assertEqual([line.split(" ")[0] for line in windows],
                         ["rns==1.6.2", "lxmf==0.9.4", "pyserial==3.5", "cryptography==46.0.4", "cffi==2.0.0",
                          "pycparser==3.0"])
        for line in windows:  # one exact version and one wheel hash each: no range, option, URL or second file
            self.assertRegex(line, r"\A[a-z]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}\Z")
        for path in ("transport-relay/requirements-windows.txt", "transport-relay/notices/cryptography.txt",
                     "transport-relay/notices/cffi.txt", "transport-relay/notices/pycparser.txt"):
            self.assertIn(path, kit.FILES)

    def test_nothing_in_a_working_tree_or_index_reaches_the_kit(self):
        # A copy of the repository with no checkout: its working tree holds only what is put there now.
        clone = self.folder() / "clone"
        try:
            subprocess.run(["git", "clone", "-q", "--no-checkout", "--shared", str(kit.ROOT), str(clone)],
                           check=True, capture_output=True)
        except subprocess.CalledProcessError:
            self.skipTest("this repository cannot be cloned here")
        for path in kit.FILES + ("venv/pyvenv.cfg", "transport-relay/identity", "transport-relay/extra.py"):
            (clone / path).parent.mkdir(parents=True, exist_ok=True)
            (clone / path).write_bytes(b"working tree noise\n")
        subprocess.run(["git", "-C", str(clone), "add", "-A"], check=True, capture_output=True)  # staged as well
        clean, noisy = self.folder(), self.folder()
        self.assertEqual(quiet(noisy, self.head, clone).read_bytes(), quiet(clean, self.head).read_bytes())

    def test_an_existing_zip_or_receipt_and_an_inexact_or_incomplete_commit_write_nothing(self):
        for taken in (self.name + ".zip", self.name + ".zip.sha256"):
            folder = self.folder()
            (folder / taken).write_bytes(b"kept")
            with self.assertRaises(SystemExit) as refused:
                quiet(folder, self.head)
            self.assertIn("exists already. Nothing was written.", str(refused.exception))
            self.assertEqual([(p.name, p.read_bytes()) for p in folder.iterdir()], [(taken, b"kept")])
        folder = self.folder()
        root = kit.git(kit.ROOT, "rev-list", "--max-parents=0", self.head).decode().split()[0]
        tree = kit.git(kit.ROOT, "rev-parse", self.head + "^{tree}").decode().strip()
        for commit, words in ((self.head[:12], "full ID"), ("main", "full ID"), ("HEAD~0", "full ID"),
                              ("-" + self.head[1:], "full ID"), ("0" * 40, "did not find the commit"),
                              (tree, "did not find the commit"),  # an object of this repository, but no commit
                              (root, "is not an ordinary file in")):  # the first commit has no Transport host
            with self.assertRaises(SystemExit) as refused:
                quiet(folder, commit)
            self.assertIn(words, str(refused.exception), commit)
            self.assertIn("Nothing was written.", str(refused.exception))
        self.assertEqual(list(folder.iterdir()), [])

    def test_a_failed_write_names_exactly_what_this_run_created_and_removes_nothing(self):
        good = self.folder()
        made = quiet(good, self.head)
        whole = {".zip": made.read_bytes(), ".zip.sha256": Path(f"{made}.sha256").read_bytes()}
        half = {end: data[:len(data) // 2] for end, data in whole.items()}
        reasons = {"write": "No space left on device", "close": "Input/output error",
                   "taken": os.strerror(errno.EEXIST)}
        for end, at, created in (
                (".zip", "write", {".zip": half[".zip"]}),
                (".zip", "close", {".zip": whole[".zip"]}),
                (".zip.sha256", "write", {".zip": whole[".zip"], ".zip.sha256": half[".zip.sha256"]}),
                (".zip.sha256", "close", whole),
                (".zip", "taken", {}),  # the other caller's zip is not this run's to name or remove
                (".zip.sha256", "taken", {".zip": whole[".zip"]})):
            with self.subTest(end=end, at=at):
                folder = self.folder()
                (folder / "unrelated.txt").write_bytes(b"kept")
                with mock.patch.object(kit, "open", failing(end, at), create=True), \
                        self.assertRaises(SystemExit) as failed:
                    quiet(folder, self.head)
                left = {"unrelated.txt": b"kept", **{self.name + name: data for name, data in created.items()}}
                if at == "taken":
                    left[self.name + end] = b"theirs"
                self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, left)
                paths = " and ".join(str(folder / (self.name + name)) for name in created)
                self.assertEqual(str(failed.exception), (
                    f"{folder / (self.name + end)} could not be written: {reasons[at]}. No kit was made. "
                    + (f"This run created {paths} and removed nothing. Whole or partial, what is there is not a "
                       "kit: delete it yourself before you build again." if created else "Nothing was written.")))
                with self.assertRaises(SystemExit) as refused:  # what was left is never adopted or replaced
                    quiet(folder, self.head)
                self.assertIn("exists already. Nothing was written.", str(refused.exception))
                self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, left)


if __name__ == "__main__":
    unittest.main()
