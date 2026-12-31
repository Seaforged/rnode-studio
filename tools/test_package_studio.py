"""Checks of tools/package_studio.py: the current-development snapshot of one commit, and that the two historical
modes keep their pins and still build from their pinned sources. Needs git and this repository, with the recipe
committed: the development mode packages a commit only with that commit's own recipe. Uses temporary folders
only: no network, port or device.

    python -IB tools/test_package_studio.py

A snapshot built here is a test artifact. It is not a hardware result or a release."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "package_studio.py"
GENERATED = {"REVISION.txt", "PROVENANCE.txt", "SHA256SUMS.txt"}
SHARED = ("docs/network-kit-quickstart.md", "docs/network-kit-handoff.md",
          "docs/network-kit-field.md")  # outside studio/, same paths in both kits


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def package(*args):
    return subprocess.run([sys.executable, "-IB", str(TOOL), *map(str, args)], capture_output=True, text=True)


class Development(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.head = git("rev-parse", "HEAD").decode().strip()
        cls.bundle = f"RNode-Studio-development-{cls.head[:12]}-private"
        cls.space = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.space.cleanup)
        cls.first, cls.second = Path(cls.space.name, "first"), Path(cls.space.name, "second")
        cls.runs = [package("--development", "HEAD", folder) for folder in (cls.first, cls.second)]
        cls.zip = cls.first / f"{cls.bundle}.zip"
        assert [run.returncode for run in cls.runs] == [0, 0], cls.runs[0].stderr

    def test_one_commit_gives_the_same_bytes_and_receipt_twice(self):
        data = self.zip.read_bytes()
        self.assertEqual(self.runs[0].stdout, f"{sha256(data).hexdigest()}  {self.zip.name}\n")
        self.assertEqual(data, (self.second / self.zip.name).read_bytes())
        receipt = f"{sha256(data).hexdigest()}  {self.zip.name}\n".encode()
        for folder in (self.first, self.second):
            self.assertEqual(sorted(p.name for p in folder.iterdir()), [self.zip.name, self.zip.name + ".sha256"])
            self.assertEqual((folder / (self.zip.name + ".sha256")).read_bytes(), receipt)

    def test_members_are_exactly_the_commits_studio_files_shared_guides_and_license(self):
        committed = git("ls-tree", "-r", "--name-only", self.head, "--", "studio").decode().split()
        expected = {name[len("studio/"):]: name for name in committed} | {name: name for name in ("LICENSE", *SHARED)}
        with ZipFile(BytesIO(self.zip.read_bytes())) as archive:
            members = {info.filename: archive.read(info) for info in archive.infolist()}
            self.assertEqual({info.date_time for info in archive.infolist()}, {(1980, 1, 1, 0, 0, 0)})
        files = {name[len(self.bundle) + 1:]: data for name, data in members.items()}
        self.assertEqual(len(files), len(members))
        self.assertTrue(all(name.startswith(self.bundle + "/") for name in members))
        self.assertEqual(set(files), set(expected) | GENERATED)
        for name, path in expected.items():  # byte for byte what the commit holds, whatever the working tree holds
            self.assertEqual(files[name], git("cat-file", "blob", f"{self.head}:{path}"), name)
        self.assertEqual(files["REVISION.txt"], (self.head + "\n").encode())
        listed = sorted(set(files) - {"SHA256SUMS.txt"})
        sums = "".join(f"{sha256(files[name]).hexdigest()}  {name}\n" for name in listed)
        self.assertEqual(files["SHA256SUMS.txt"].decode(), sums)
        provenance = files["PROVENANCE.txt"].decode()
        tree = git("rev-parse", self.head + "^{tree}").decode().strip()
        recipe = sha256(git("cat-file", "blob", f"{self.head}:tools/package_studio.py")).hexdigest()
        for words in (self.bundle, "Current-development", f"Source commit: {self.head}", f"Source tree: {tree}",
                      "not a public release", "not a hardware qualification", recipe, f"Shared guides: {', '.join(SHARED)}",
                      "Separate attended Windows installed-kit", "e669de53a66b0ca2b903a7463986f8eb676cbe98",
                      "docs/validation/installed-kit77-field/RESULTS.md",
                      "results apply only to those exact frozen kits; they do not qualify this build by construction",
                      "Native Linux is deferred and not qualified"):
            self.assertIn(words, provenance)

    def test_the_shared_guides_link_no_local_file_and_the_studio_page_links_them(self):
        with ZipFile(self.zip) as archive:
            readme = archive.read(f"{self.bundle}/README.md")
            # Both kits carry these guides, so they name files by kit and path rather than linking locally.
            for name in SHARED:
                self.assertIn(f"{self.bundle}/{name}", archive.namelist())
                guide = archive.read(f"{self.bundle}/{name}")
                self.assertEqual([link for link in re.findall(rb"\]\(([^)#\s]+)", guide) if b"://" not in link], [])
                self.assertIn(f"]({name})".encode(), readme)

    def test_an_existing_zip_or_receipt_is_never_replaced(self):
        before = self.zip.read_bytes()
        again = package("--development", "HEAD", self.first)
        self.assertEqual(again.returncode, 2)
        self.assertIn("already exists", again.stderr)
        self.assertEqual(self.zip.read_bytes(), before)
        receipt_only = Path(self.space.name, "receipt-only")
        receipt_only.mkdir()
        (receipt_only / (self.zip.name + ".sha256")).write_bytes(b"kept")
        self.assertEqual(package("--development", "HEAD", receipt_only).returncode, 2)
        self.assertEqual([p.read_bytes() for p in receipt_only.iterdir()], [b"kept"])

    def test_a_commit_without_the_listed_files_is_refused_and_nothing_is_written(self):
        first = git("rev-list", "--max-parents=0", "HEAD").decode().split()[0]
        for commit in (first, "no-such-commit"):
            folder = Path(self.space.name, "refused-" + commit[:12])
            refused = package("--development", commit, folder)
            self.assertEqual(refused.returncode, 2, commit)
            self.assertFalse(folder.exists(), commit)

    def test_a_commit_that_holds_another_recipe_is_refused(self):
        changed = git("rev-list", "-1", "HEAD", "--", "tools/package_studio.py").decode().strip()
        folder = Path(self.space.name, "other-recipe")
        refused = package("--development", changed + "^", folder)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("does not hold this copy of tools/package_studio.py", refused.stderr)
        self.assertFalse(folder.exists())

    def test_it_cannot_be_combined_with_the_private_mode(self):
        folder = Path(self.space.name, "both")
        self.assertEqual(package("--private", "--development", "HEAD", folder).returncode, 2)
        self.assertFalse(folder.exists())


class Historical(unittest.TestCase):
    def test_the_pins_are_unchanged(self):
        text = TOOL.read_text(encoding="utf-8")
        for pin in ('NAME = "RNode-Studio-0.1.0-alpha6"', 'REVISION = "2d9769b537522fb3db2cc449d7b59a93aee70e1f"',
                    'BASE_DIGEST = "5002d817f756988031f8cc12c9d6e456050e356d78fe6546808c18399342d9c1"',
                    'PRIVATE_NAME = "RNode-Studio-rc16-dev5-06ed8e1-identity-private"',
                    'PRIVATE_REVISION = "06ed8e1089a25c3a07eedd952c9b8abedc076196"',
                    'PRIVATE_DIGEST = "0c67781b526d62d3f2bb370e5024a81fd387e418d8595cafca3c2381fc0ea4e5"',
                    'LICENSE_DIGEST = "91d47a832b424e12b8ef9be5e04212de73f55139eff4bb28202b97497b04d5e6"'):
            self.assertEqual(text.count(pin), 1, pin)

    def test_both_still_build_from_their_pinned_sources(self):
        """This recipe beside each pinned revision's files: the recipe itself checks their count and digest."""
        for flags, revision, name in (((), "2d9769b537522fb3db2cc449d7b59a93aee70e1f", "RNode-Studio-0.1.0-alpha6"),
                                      (("--private",), "06ed8e1089a25c3a07eedd952c9b8abedc076196",
                                       "RNode-Studio-rc16-dev5-06ed8e1-identity-private")):
            with self.subTest(name), tempfile.TemporaryDirectory() as space:
                try:
                    source = tarfile.open(fileobj=BytesIO(git("archive", revision, "--", "studio", "LICENSE")))
                except subprocess.CalledProcessError:
                    self.skipTest(f"{revision} is not in this clone")
                for member in filter(tarfile.TarInfo.isfile, source):
                    target = Path(space, member.name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.extractfile(member).read())
                Path(space, "tools").mkdir()
                Path(space, "tools", TOOL.name).write_bytes(TOOL.read_bytes())
                built = subprocess.run([sys.executable, "-IB", str(Path(space, "tools", TOOL.name)), *flags,
                                        str(Path(space, "out"))], capture_output=True, text=True)
                self.assertEqual(built.returncode, 0, built.stderr)
                made = sorted(p.name for p in Path(space, "out").iterdir())
                self.assertEqual(made, [name + ".zip", name + ".zip.sha256"])
                with ZipFile(Path(space, "out", name + ".zip")) as archive:
                    self.assertEqual(archive.read(f"{name}/REVISION.txt"), (revision + "\n").encode())

    def test_both_still_refuse_a_checkout_that_is_not_their_pinned_source(self):
        with tempfile.TemporaryDirectory() as space:
            for flags, revision in (((), "2d9769b5"), (("--private",), "06ed8e10")):
                folder = Path(space, "out" + "".join(flags))
                refused = package(*flags, folder)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(f"Studio files differ from pinned revision {revision}", refused.stderr)
                self.assertFalse(folder.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
