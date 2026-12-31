"""The offline Windows setup. The programs that setup would start are replaced here and the wheel files are made up,
so these checks install nothing, make no real venv and run on any computer. Only the last one starts the real
launcher, and only to be refused: it needs Windows with CPython 3.11 and is skipped elsewhere."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import setup_windows as setup

REAL_LOCK, REAL_PYTHON_PROBLEM = setup.LOCK, setup.python_problem
REAL_RUN = setup.run


class Setup(unittest.TestCase):
    def setUp(self):
        self.kit = Path(tempfile.mkdtemp(prefix="setup test ")).resolve()  # a space in every path
        self.addCleanup(shutil.rmtree, self.kit, True)
        self.venv, self.wheels, self.lock = self.kit / "venv", self.kit / "wheels", self.kit / "lock.txt"
        self.wheels.mkdir()
        pins = []
        for name, version in setup.PINS.items():
            (self.wheels / f"{name}-{version}-py3-none-any.whl").write_bytes(name.encode())
            pins.append(f"{name}=={version} --hash=sha256:{hashlib.sha256(name.encode()).hexdigest()}\n")
        self.lock.write_text("# a comment\n" + "".join(pins), encoding="ascii")
        site = self.venv / "Lib" / "site-packages"
        self.report = dict(
            python=[3, 11, 9], implementation="cpython", platform="win-amd64", prefix=str(self.venv),
            executable=str(self.venv / "Scripts" / "python.exe"), base=str(self.kit / "python311"), user_site=False,
            packages=dict(setup.PINS, pip="24.0", setuptools="65.5.0"), provider=setup.PROVIDER, outside=[],
            origins={module: str(site / module / "__init__.py") for module in setup.MODULES})
        self.ran, self.failing = [], set()
        for name, value in (("VENV", self.venv), ("LOCK", self.lock), ("python_problem", lambda: None),
                            ("run", self.run_instead)):
            patch = mock.patch.object(setup, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_instead(self, argv, capture=False):
        argv = [str(a) for a in argv]
        self.ran.append(argv)
        kind = self.kinds()[-1]
        if kind == "venv":
            self.make_venv()
        return subprocess.CompletedProcess(argv, int(kind in self.failing), json.dumps(self.report), "")

    def make_venv(self, system_site="false"):
        (self.venv / "Scripts").mkdir(parents=True)
        (self.venv / "Scripts" / "python.exe").write_bytes(b"")
        (self.venv / "pyvenv.cfg").write_text(f"include-system-site-packages = {system_site}\n", encoding="utf-8")

    def kinds(self):
        """Which step each started program was: making the venv, pip install, pip check or the report."""
        return [next(k for k in ("venv", "install", "check", "-c") if k in argv) for argv in self.ran]

    def call(self, *argv):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = setup.main([str(a) for a in argv])
        return code, said.getvalue()

    def refused_before_anything(self, words):
        code, said = self.call("install", self.wheels)
        self.assertEqual((code, self.ran, self.venv.exists()), (2, [], False), said)
        self.assertIn(words, said)
        self.assertIn("Nothing was made or changed.", said)

    def test_the_committed_lock_is_the_six_pins_and_setup_holds_no_hash_of_its_own(self):
        with mock.patch.object(setup, "LOCK", REAL_LOCK):
            hashes = setup.read_lock()
        self.assertEqual(list(hashes), list(setup.PINS))
        self.assertTrue(all(re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values()))
        self.assertIsNone(re.search("[0-9a-f]{64}", Path(setup.__file__).read_text(encoding="utf-8")))

    def test_a_lock_of_another_shape_is_refused_before_anything_is_made(self):
        good = self.lock.read_text(encoding="ascii")
        lines = good.splitlines(keepends=True)
        for name, text in (("another package", good + "other==1.0 --hash=sha256:" + "0" * 64 + "\n"),
                           ("another version", good.replace("cffi==2.0.0", "cffi==2.0.1")),
                           ("an option", "--index-url https://example.invalid/\n" + good),
                           ("a pin without its hash", good.replace(lines[1], "rns==1.6.2\n")),
                           ("a package twice", good + lines[1]),
                           ("a missing package", good.replace(lines[6], ""))):
            with self.subTest(name):
                self.lock.write_text(text, encoding="ascii")
                self.refused_before_anything("is not the lock this setup knows")

    def test_install_refuses_a_missing_changed_or_extra_wheel_before_anything_is_made(self):
        cffi = self.wheels / "cffi-2.0.0-py3-none-any.whl"
        cffi.rename(self.kit / "aside.whl")
        self.refused_before_anything("cffi 2.0.0: no wheel file")
        cffi.write_bytes(b"cffj")
        self.refused_before_anything("cffi-2.0.0-py3-none-any.whl: its SHA-256 is not the one in the lock")
        cffi.write_bytes(b"cffi")
        (self.wheels / "cffi-2.0.0-cp312-cp312-win_amd64.whl").write_bytes(b"cffi")
        self.refused_before_anything("cffi 2.0.0: more than one wheel file")
        (self.wheels / "cffi-2.0.0-cp312-cp312-win_amd64.whl").rename(self.wheels / "other-1.0-py3-none-any.whl")
        self.refused_before_anything("other-1.0-py3-none-any.whl: not one of the six files")
        self.wheels.rename(self.kit / "gone")
        self.refused_before_anything("cannot be read")

    def test_install_refuses_an_existing_venv_and_leaves_it(self):
        self.venv.mkdir()
        (self.venv / "kept").write_bytes(b"kept")
        code, said = self.call("install", self.wheels)
        self.assertEqual((code, self.ran, (self.venv / "kept").read_bytes()), (2, [], b"kept"), said)
        self.assertIn("exists already", said)

    def test_another_python_is_refused_before_anything_is_made(self):
        with mock.patch.object(setup, "python_problem", REAL_PYTHON_PROBLEM), \
                mock.patch.object(sys, "version_info", (3, 12, 0, "final", 0)):
            self.refused_before_anything("This needs Windows with CPython 3.11, 64-bit.")

    def test_install_makes_the_venv_installs_offline_from_the_lock_then_checks(self):
        code, said = self.call("install", self.wheels)
        self.assertEqual((code, self.kinds()), (0, ["venv", "install", "-c", "check"]), said)
        python = str(self.venv / "Scripts" / "python.exe")
        self.assertEqual(self.ran[0], [sys.executable, "-IB", "-m", "venv", str(self.venv)])
        self.assertEqual(self.ran[1], [
            python, "-IB", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir", "install",
            "--no-index", "--find-links", str(self.wheels), "--no-deps", "--require-hashes", "-r", str(self.lock)])
        self.assertEqual(self.ran[3], [python, "-IB", "-m", "pip", "--isolated", "--disable-pip-version-check",
                                       "--no-cache-dir", "check"])
        self.assertEqual(self.ran[2][:3] + self.ran[2][4:], [python, "-IB", "-c", str(self.venv), *setup.MODULES])
        self.assertIn(f"Installed and checked: {self.venv}", said)

    def test_a_failed_step_names_the_stage_and_the_partial_venv_and_deletes_nothing(self):
        self.failing = {"install"}
        code, said = self.call("install", self.wheels)
        self.assertEqual((code, self.kinds()), (1, ["venv", "install"]), said)
        self.assertIn("Setup stopped at pip install: it ended with exit code 1", said)
        self.assertIn(f"A partial venv was left at {self.venv}. Setup deletes nothing.", said)
        self.assertTrue((self.venv / "pyvenv.cfg").is_file())
        self.assertNotIn("Nothing was made or changed", said)

    def test_check_needs_a_venv_and_passes_the_pinned_one_without_installing(self):
        code, said = self.call("check")
        self.assertEqual((code, self.ran), (2, []), said)
        self.assertIn("There is no venv at", said)
        self.make_venv()
        code, said = self.call("check")
        self.assertEqual((code, self.kinds()), (0, ["-c", "check"]), said)
        self.assertIn(f"Reticulum's cryptography: {setup.PROVIDER}", said)
        self.assertIn(f"Checked, nothing changed: {self.venv}", said)

    def test_check_fails_a_venv_that_is_not_the_pinned_set_and_repairs_nothing(self):
        self.make_venv()
        for name in ("cryptography", "cffi", "pycparser"):  # what the three wheels of the Linux file alone give
            del self.report["packages"][name]
            self.report["origins"][name] = "not importable (ModuleNotFoundError)"
        self.report["provider"] = "internal"
        self.failing = {"check"}
        code, said = self.call("check")
        self.assertEqual((code, self.kinds()), (1, ["-c", "check"]), said)
        for words in ("Setup stopped at the check of the venv: this venv is not the pinned set:",
                      "pip check found a missing or conflicting package", "cryptography is not installed, not 46.0.4",
                      "cryptography is not importable (ModuleNotFoundError), not a file under",
                      "Reticulum's cryptography is internal, not openssl, PyCA 46.0.4",
                      "check installs and repairs nothing."):
            self.assertIn(words, said)

    def test_each_other_difference_from_the_pinned_venv_is_found(self):
        self.make_venv("true")
        code, said = self.call("check")
        self.assertEqual(code, 1, said)
        self.assertIn("does not say include-system-site-packages = false", said)
        self.assertEqual(setup.judge(self.report), [])
        elsewhere = str(self.kit / "python311" / "Lib" / "site-packages" / "RNS" / "__init__.py")
        for change, words in ((dict(origins=dict(self.report["origins"], RNS=elsewhere)), "RNS is "),
                              (dict(outside=[elsewhere]), "loaded code from outside"),
                              (dict(user_site=True), "per-user packages"),
                              (dict(packages=dict(self.report["packages"], requests="2.0")), "other packages too"),
                              (dict(packages=dict(self.report["packages"], rns="1.6.3")), "rns is 1.6.3, not 1.6.2"),
                              (dict(python=[3, 12, 0]), "not CPython 3.11"),
                              (dict(executable=sys.executable), "not as this venv")):
            with self.subTest(words):
                found = setup.judge(dict(self.report, **change))
                self.assertEqual(len(found), 1, found)
                self.assertIn(words, found[0])

    def test_run_disables_inherited_pip_configuration(self):
        with mock.patch.dict(os.environ, {"PIP_CONFIG_FILE": "a configured outside target"}), \
                mock.patch.object(subprocess, "run") as child:
            REAL_RUN([sys.executable, "-IB", "-c", ""])
        self.assertEqual(child.call_args.kwargs["env"]["PIP_CONFIG_FILE"], os.devnull)

    def test_duplicate_or_unsafe_site_flags_start_no_venv_child(self):
        self.make_venv()
        for text in ("include-system-site-packages = true\n",
                     "include-system-site-packages = false\ninclude-system-site-packages = true\n", ""):
            with self.subTest(text):
                (self.venv / "pyvenv.cfg").write_text(text, encoding="utf8")
                code, said = self.call("check")
                self.assertEqual((code, self.ran), (1, []), said)
                self.assertIn("refused before starting its Python", said)

    def test_probe_refuses_a_different_prefix_before_importing_dependencies(self):
        result = subprocess.run([sys.executable, "-IB", "-c", setup.PROBE, str(self.venv), "this"],
                                capture_output=True, text=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")  # importing this would print the Zen
        self.assertIn("Refused before dependency imports", result.stderr)

    def test_the_launcher_finds_the_kit_from_its_own_place_and_keeps_the_exit_code(self):
        if os.name != "nt" or not shutil.which("py") or subprocess.run(
                ["py", "-3.11", "-c", ""], capture_output=True).returncode:
            self.skipTest("needs Windows with CPython 3.11 and the py launcher")
        folder, elsewhere = self.kit / "a kit" / "transport-relay", self.kit / "some other folder"
        folder.mkdir(parents=True)
        elsewhere.mkdir()
        for name in ("setup-windows.bat", "setup_windows.py", "requirements-windows.txt"):
            shutil.copyfile(HERE.parent / name, folder / name)
        for argv, code, words in ((["check"], 2, f"There is no venv at {self.kit / 'a kit' / 'venv'}."),
                                  (["install"], 2, 'setup-windows.bat install "WHEELS"'),
                                  (["install", self.kit / "no such folder"], 2, "cannot be read")):
            with self.subTest(argv[0]):
                line = " ".join(f'"{word}"' for word in (folder / "setup-windows.bat", *argv))
                done = subprocess.run(f'cmd /d /s /c "{line}"',  # /s: cmd takes the line between the outer quotes
                                      cwd=elsewhere, capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                self.assertIn(words, done.stdout)
        self.assertEqual(sorted(p.name for p in (self.kit / "a kit").iterdir()), ["transport-relay"])
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["requirements-windows.txt", "setup-windows.bat", "setup_windows.py"])


if __name__ == "__main__":
    unittest.main()
