"""Offline checks for the candidate kit entry. No toolchain, board or network. Needs git."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import package_candidate as pk

c, r2 = pk.c, pk.r2
LOG = (b"Sketch uses 2048 bytes (0%) of program storage space. Maximum is 2097152 bytes.\n"
       b"Global variables use 10 bytes (10%) of dynamic memory, leaving 90 bytes for local variables. "
       b"Maximum is 100 bytes.\n")
EXEC = "firmware/RNode_Firmware/Release/tool.py"
# Every file the kit's notes link to, one executable, an upstream web template and one file outside SOURCE.
TREE = {
    "LICENSE": b"MIT\n",
    "firmware/README.md": b"[recipe](tools/R2_BUILD.md) [sketch](RNode_Firmware/)\n",
    "firmware/tools/R2_BUILD.md": b"recipe\n",
    "firmware/RNode_Firmware/LICENSE": b"GPL\n",
    "firmware/RNode_Firmware/README.md": b"[web]({ASSET_PATH}x.html)\n",
    "firmware/RNode_Firmware/RNode_Firmware.ino": b"one\r\n",
    EXEC: b"#!python\n",
    "studio/docs/candidate-firmware.md": b"[drill](r2-service.md) [gps](../gps_share.md#field-checklist)\n",
    "studio/docs/r2-service.md": b"[check](r2-recovery.md)\n",
    "studio/docs/r2-recovery.md": b"check\n",
    "studio/gps_share.md": b"[guide](docs/candidate-firmware.md)\n",
    "studio/index.html": b"not in the kit\n",
}
# Third-party source in the tool bundle, an upstream license file in kit/notices and one compiler license file.
BUNDLE = {
    "user/core/cores/esp32/Arduino.h": b"core\n",
    "user/core/cores/esp32/LICENSE": b"LGPL\n",
    "user/libraries/Lib/Lib.cpp": b"lib\r\n",
    "user/libraries/Lib/README.md": b"[upstream link](docs/missing.md)\n",
}
KIT_NOTICE, GCC_NOTICE = "notices/up/LICENSE", "share/licenses/gcc/COPYING.RUNTIME"
OBJECTS = (pk.OBJECTS_HEADER + f"\nlibup.a\tx.o\tup 1\tsrc/x.c\t{'0' * 40}\tno notice\t{KIT_NOTICE},"
           "third_party/core/cores/esp32/LICENSE\n").encode()


class KitTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.repo = self.root / "repo"
        (self.root / "hooks").mkdir()
        lock = json.loads(r2.LOCK.read_bytes())
        lock["expected"]["partition_sha256"] = r2.sha(b"p")
        self.lock_bytes = json.dumps(lock).encode()
        (self.root / "lock.json").write_bytes(self.lock_bytes)
        files = {**{f"repo/{k}": v for k, v in {**TREE, pk.LOCK_PATH: self.lock_bytes}.items()},
                 **{f"tools/{k}": v for k, v in BUNDLE.items()},
                 f"assets/{KIT_NOTICE}": b"Apache\n", "assets/OBJECTS.tsv": OBJECTS, f"gcc/{GCC_NOTICE}": b"runtime\n"}
        for rel, data in files.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_bytes(data)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("update-index", "--chmod=+x", EXEC)
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        for target, attr, value in ((pk, "ROOT", self.repo), (c, "SKETCH", self.repo / "firmware/RNode_Firmware"),
                                    (r2, "LOCK", self.root / "lock.json"), (pk, "ASSETS", self.root / "assets")):
            self.enterContext(patch.object(target, attr, value))
        tree, raw = c.sketch_archive(self.base)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            z.extractall(self.root / "reviewed-sketch")
        self.reviewed = {"sketch_tree": tree, "sketch_files_sha256": r2.tree_digest(self.root / "reviewed-sketch"),
                         "lock_sha256": r2.sha(self.lock_bytes), "method": "Reviewed by a test."}
        self.inventory = self.write_inventory(self.root / "tools", self.root / "assets")

    def write_inventory(self, tools, assets, **changes):
        """An inventory whose pins match the given bundle and kit assets, with some fields replaced."""
        notice = (assets / KIT_NOTICE).read_bytes()
        inventory = {
            "reviewed": self.reviewed,
            "sources": [{"from": "user/core", "to": "third_party/core", "sha256": r2.tree_digest(tools / "user/core")},
                        {"from": "user/libraries/Lib", "to": "third_party/libraries/Lib",
                         "sha256": r2.tree_digest(tools / "user/libraries/Lib")}],
            "notices": [{"from": "kit", "path": KIT_NOTICE, "sha256": r2.sha(notice),
                         "blob": hashlib.sha1(b"blob %d\0" % len(notice) + notice).hexdigest()},
                        {"from": "compiler", "path": GCC_NOTICE, "sha256": r2.sha(b"runtime\n")}],
            "components": [{"name": "Core", "version": "1", "terms": "LGPL", "linked": "From source",
                            "notices": [KIT_NOTICE, "third_party/core/cores/esp32/LICENSE",
                                        f"notices/compiler/{GCC_NOTICE}"]}],
            "objects_sha256": r2.sha((assets / "OBJECTS.tsv").read_bytes()),
            "inputs": [{"name": "Core source", "status": "carried", "kit": ["third_party/core"], "identity": "Tag 1"},
                       {"name": "Precompiled libraries", "status": "external", "identity": "Archive digest",
                        "decision": "Whether to ship them"}],
            "gaps": ["One notice nobody supplies"],
            **changes,
        }
        (assets / "inventory.json").write_bytes(json.dumps(inventory).encode())
        return inventory

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
             "-c", f"core.hooksPath={self.root / 'hooks'}", "-c", "user.name=test",
             "-c", "user.email=test@example.invalid", *args]).decode("utf8").strip()

    def commit_with(self, changes):
        """Commit the base tree with some files replaced or removed, and return the new commit."""
        self.git("reset", "-q", "--hard", self.base)
        for rel, data in changes.items():
            if data is None:
                self.git("rm", "-q", rel)
            else:
                (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (self.repo / rel).write_bytes(data)
        self.git("add", "-A")
        self.git("commit", "-qm", "variant")
        return self.git("rev-parse", "HEAD")

    def make_build(self, commit, name="build"):
        """A finished work directory whose receipt build_candidate.record wrote, plus private clutter."""
        work = self.root / name
        (work / "out").mkdir(parents=True)
        elf = b"fake compiler output"
        image = bytearray(2048)
        image[0], image[12], image[23] = 0xe9, 9, 1
        image[0xb0:0xd0] = bytes.fromhex(r2.sha(elf))
        image[-32:] = bytes.fromhex(r2.sha(image[:-32]))
        (work / "out/RNode_Firmware.ino.bin").write_bytes(image)
        (work / "out/RNode_Firmware.ino.elf").write_bytes(elf)
        (work / "out/RNode_Firmware.ino.partitions.bin").write_bytes(b"p")
        (work / "out/RNode_Firmware.ino.bootloader.bin").write_bytes(b"boot")
        (work / "build.log").write_bytes(LOG + str(self.root).encode())
        (work / "command.json").write_bytes(json.dumps([str(self.root)]).encode())
        (work / "backup").mkdir()
        (work / "backup/full-flash.bin").write_bytes(b"private")
        tree, raw = c.sketch_archive(commit)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            z.extractall(self.root / f"{name}-sketch")
        c.record(work, json.loads(self.lock_bytes), commit, tree, r2.tree_digest(self.root / f"{name}-sketch"))
        return work

    def package(self, build, commit, out="out", tools="tools", gcc="gcc"):
        return pk.package(build, commit, self.root / tools, self.root / gcc, self.root / out)

    def kit(self, out="out"):
        (path,) = (self.root / out).glob("*.zip")
        with zipfile.ZipFile(path) as z:
            stem = path.name[:-4]
            files = {n[len(stem) + 1:]: z.read(n) for n in z.namelist()}
            modes = {n[len(stem) + 1:]: z.getinfo(n).external_attr >> 16 for n in z.namelist()}
        return path, files, modes

    def test_kit_from_exact_build(self):
        build = self.make_build(self.base)
        receipt = json.loads((build / "candidate-receipt.json").read_bytes())
        line = self.package(build, self.base)
        path, files, modes = self.kit()
        app = receipt["image"]["sha256"]
        self.assertEqual(path.name, f"RNode-V4-PA-R2-candidate-{self.base[:12]}-{app[:12]}-kit.zip")
        self.assertEqual(line, f"{r2.sha(path.read_bytes())}  {path.name}\n")
        self.assertEqual((path.parent / (path.name + ".sha256")).read_text(encoding="utf8"), line)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), sorted([path.name, path.name + ".sha256"]))
        source = {f"source/{n}" for n in {**TREE, pk.LOCK_PATH: b""} if n != "studio/index.html"}
        notices = {KIT_NOTICE, f"notices/compiler/{GCC_NOTICE}"}
        third = {"third_party/core/cores/esp32/Arduino.h", "third_party/core/cores/esp32/LICENSE",
                 "third_party/libraries/Lib/Lib.cpp", "third_party/libraries/Lib/README.md"}
        top = {"READ-FIRST.md", "NOTICES.md", "MANIFEST.json", "SHA256SUMS.txt", "candidate-receipt.json",
               "OBJECTS.tsv", receipt["export"]}
        self.assertEqual(set(files), source | notices | third | top)
        self.assertEqual(files["third_party/libraries/Lib/Lib.cpp"], b"lib\r\n")
        self.assertEqual(files[KIT_NOTICE], b"Apache\n")
        self.assertEqual(files["OBJECTS.tsv"], OBJECTS)
        self.assertEqual(files["candidate-receipt.json"], (build / "candidate-receipt.json").read_bytes())
        self.assertEqual(files[receipt["export"]], (build / "out/RNode_Firmware.ino.bin").read_bytes())
        self.assertEqual(files["source/firmware/RNode_Firmware/RNode_Firmware.ino"], b"one\r\n")
        self.assertEqual(modes["source/" + EXEC], 0o100755)
        self.assertEqual(modes["READ-FIRST.md"], 0o100644)
        for name, data in files.items():
            self.assertNotIn(str(self.root).encode(), data, name)
        sums = dict(reversed(row.split("  ", 1)) for row in files["SHA256SUMS.txt"].decode().splitlines())
        self.assertEqual(sums, {n: r2.sha(d) for n, d in files.items() if n != "SHA256SUMS.txt"})
        note = files["READ-FIRST.md"].decode()
        for value in (receipt["image"]["sha256"], receipt["image"]["runtime"], self.base, "R8", "blank",
                      '"approved": false', '"hardware_tested": false'):
            self.assertIn(value, note)
        for word in ("esptool", "write_flash", "--port"):
            self.assertNotIn(word, note)
        manifest = json.loads(files["MANIFEST.json"])
        self.assertEqual((manifest["image"], manifest["export"]), (receipt["image"], receipt["export"]))
        self.assertEqual((manifest["inventory"], manifest["notice_gaps"]), (self.inventory, self.inventory["gaps"]))
        self.assertEqual(manifest["inventory_sha256"], r2.sha((self.root / "assets/inventory.json").read_bytes()))
        self.assertNotIn("approved", manifest)
        notes = files["NOTICES.md"].decode()
        for value in ("1. One notice nobody supplies.", "- **Core source**: Carried in `third_party/core`. Tag 1.",
                      "- **Precompiled libraries**: External. Archive digest. Open release decision: Whether to ship "
                      "them.", self.reviewed["sketch_files_sha256"],
                      f"| Core | 1 | LGPL | From source | [LICENSE]({KIT_NOTICE}), "):
            self.assertIn(value, notes)

    def test_rejects_altered_inputs(self):
        build = self.make_build(self.base)
        other = self.commit_with({"firmware/RNode_Firmware/RNode_Firmware.ino": b"two\n"})

        def receipt(**changes):
            def edit(work):
                path = work / "candidate-receipt.json"
                data = {**json.loads(path.read_bytes()), **changes}
                path.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode())
            return edit

        def flip(rel, at=-1):
            def edit(work):
                data = bytearray((work / rel).read_bytes())
                data[at] ^= 1
                (work / rel).write_bytes(data)
            return edit

        def reformat(work):
            path = work / "candidate-receipt.json"
            path.write_bytes(json.dumps(json.loads(path.read_bytes()), indent=4).encode())

        export = f"RNode-V4-PA-R2-candidate-{self.base[:12]}.application.bin"
        image = json.loads((build / "candidate-receipt.json").read_bytes())["image"]
        cases = {
            "exported application": (flip(export), self.base, "Exported application differs"),
            "both application copies": (lambda w: (flip(export, 100)(w), flip("out/RNode_Firmware.ino.bin", 100)(w)),
                                        self.base, "Appended image digest"),
            "approval": (receipt(approved=True), self.base, "status was altered"),
            "hardware flag": (receipt(hardware_tested=True), self.base, "status was altered"),
            "extra field": (receipt(qualified=True), self.base, "fields differ"),
            "reformatted receipt": (reformat, self.base, "rewritten"),
            "running digest": (receipt(image={**image, "runtime": "0" * 64}), self.base, "differs from the receipt"),
            "sketch tree": (receipt(sketch_tree="0" * 40), self.base, "Sketch tree differs"),
            "sketch files": (receipt(sketch_files_sha256="0" * 64), self.base, "Sketch files differ"),
            "lock": (receipt(lock_sha256="0" * 64), self.base, "Lock differs"),
            "other commit": (lambda w: None, other, "another commit"),
            "partition": (lambda w: (w / "out/RNode_Firmware.ino.partitions.bin").write_bytes(b"other"),
                          self.base, "Partition table"),
            "elf": (flip("out/RNode_Firmware.ino.elf"), self.base, "Embedded ELF digest"),
            "notice": (lambda w: notice.write_bytes(b"x"), self.base, "Notice differs"),
        }
        notice = self.root / "gcc" / GCC_NOTICE
        original = notice.read_bytes()
        for i, (label, (edit, commit, message)) in enumerate(cases.items()):
            with self.subTest(label):
                work = shutil.copytree(build, self.root / f"case{i}")
                edit(work)
                with self.assertRaisesRegex(ValueError, message):
                    self.package(work, commit, out=f"out{i}")
                self.assertFalse((self.root / f"out{i}").exists())
            notice.write_bytes(original)

    def test_rejects_altered_notices_and_third_party_source(self):
        build = self.make_build(self.base)

        def write(rel, data):
            return lambda tools, assets: (tools / rel).write_bytes(data)

        def inventory(**changes):
            return lambda tools, assets: self.write_inventory(tools, assets, **changes)

        blob = {**self.inventory["notices"][0], "blob": "0" * 40}
        core, libraries = self.inventory["inputs"]

        def table(data):
            return lambda tools, assets: ((assets / "OBJECTS.tsv").write_bytes(data), self.write_inventory(tools, assets))
        cases = {
            "kit notice": (lambda tools, assets: (assets / KIT_NOTICE).write_bytes(b"Apache 2\n"), "Notice differs"),
            "missing kit notice": (lambda tools, assets: (assets / KIT_NOTICE).unlink(), "Missing notice"),
            "upstream blob": (inventory(notices=[blob, *self.inventory["notices"][1:]]), "Notice differs"),
            "third-party file": (write("user/core/cores/esp32/Arduino.h", b"changed\n"), "Third-party source differs"),
            "extra third-party file": (write("user/core/cores/esp32/extra.h", b"x\n"), "Third-party source differs"),
            "missing third-party folder": (lambda tools, assets: shutil.rmtree(tools / "user/libraries/Lib"),
                                           "Third-party source differs"),
            "path outside third_party": (inventory(sources=[{**self.inventory["sources"][0], "to": "source/core"}]),
                                         "Unexpected kit path"),
            "inventory for another lock": (inventory(reviewed={**self.reviewed, "lock_sha256": "0" * 64}),
                                           "reviewed for another sketch or lock"),
            "object table": (lambda tools, assets: (assets / "OBJECTS.tsv").write_bytes(OBJECTS + b"x\n"),
                             "OBJECTS.tsv differs"),
            "object table names a missing notice": (table(OBJECTS.replace(b"up/LICENSE", b"up/COPYING")),
                                                    "names a file the kit lacks"),
            "object table columns": (table(OBJECTS.replace(b"\tno notice", b"")), "columns differ"),
            "carried input not in the kit": (inventory(inputs=[{**core, "kit": ["third_party/absent"]}, libraries]),
                                             "Carried input is not in the kit"),
            "named input claimed as carried": (inventory(inputs=[core, {**libraries, "kit": ["third_party/core"]}]),
                                               "status and kit paths differ"),
            "carried input without a kit path": (inventory(inputs=[{**libraries, "status": "carried"}]),
                                                 "status and kit paths differ"),
            "unknown input status": (inventory(inputs=[{**libraries, "status": "available"}]), "Unknown input status"),
        }
        for i, (label, (edit, message)) in enumerate(cases.items()):
            with self.subTest(label):
                tools, assets = (shutil.copytree(self.root / n, self.root / f"case{i}-{n}") for n in ("tools", "assets"))
                edit(tools, assets)
                with patch.object(pk, "ASSETS", assets), self.assertRaisesRegex(ValueError, message):
                    self.package(build, self.base, out=f"out{i}", tools=tools.name)
                self.assertFalse((self.root / f"out{i}").exists())

    def test_inventory_is_for_the_reviewed_sketch(self):
        # A sketch that includes another library has another tree, so the reviewed inventory no longer applies.
        other = self.commit_with({"firmware/RNode_Firmware/RNode_Firmware.ino": b"#include <Extra.h>\r\n"})
        build = self.make_build(other)
        with self.assertRaisesRegex(ValueError, "reviewed for another sketch or lock"):
            self.package(build, other)
        self.assertFalse((self.root / "out").exists())

    def test_third_party_membership(self):
        build = self.make_build(self.base)
        for i, (label, rel, message) in enumerate((("private file", "user/core/cores/esp32/backup.txt",
                                                    "Private-looking member"),
                                                   ("flash image", "user/libraries/Lib/firmware.bin",
                                                    "Unexpected image"))):
            with self.subTest(label):
                tools, assets = (shutil.copytree(self.root / n, self.root / f"case{i}-{n}") for n in ("tools", "assets"))
                (tools / rel).write_bytes(b"x")
                self.write_inventory(tools, assets)
                with patch.object(pk, "ASSETS", assets), self.assertRaisesRegex(ValueError, message):
                    self.package(build, self.base, out=f"out{i}", tools=tools.name)
                self.assertFalse((self.root / f"out{i}").exists())

    def test_source_membership(self):
        for i, (label, changes, message) in enumerate((
                ("private file", {"firmware/board.eeprom": b"x"}, "Private-looking member"),
                ("key in a folder", {"firmware/keys/id_ed25519.pub": b"x"}, "Private-looking member"),
                ("flash image", {"firmware/dump.bin": b"x"}, "Unexpected image"),
                ("broken guide link", {"studio/docs/candidate-firmware.md": b"[x](missing.md)\n"}, "Broken links"),
                ("missing guide", {"studio/docs/candidate-firmware.md": None}, "Missing from commit: studio/docs/"))):
            with self.subTest(label):
                commit = self.commit_with(changes)
                # A missing file stops before the build is read, so any finished build will do.
                build = self.make_build(self.base if None in changes.values() else commit, name=f"build{i}")
                with self.assertRaisesRegex(ValueError, message):
                    self.package(build, commit, out=f"out{i}")
                self.assertFalse((self.root / f"out{i}").exists())

    def test_kit_source_is_the_compiled_sketch(self):
        build = self.make_build(self.base)
        committed = pk.committed_source

        def converted(commit):  # As if the kit's archive had normalized line endings.
            source = committed(commit)
            mode, _ = source["firmware/RNode_Firmware/RNode_Firmware.ino"]
            source["firmware/RNode_Firmware/RNode_Firmware.ino"] = (mode, b"one\n")
            return source

        with patch.object(pk, "committed_source", converted), self.assertRaisesRegex(ValueError, "compiled sketch"):
            self.package(build, self.base)

    def test_repeat_is_identical(self):
        build = self.make_build(self.base)
        self.package(build, self.base, out="one")
        self.package(build, self.base, out="two")
        (one, _, _), (two, _, _) = self.kit("one"), self.kit("two")
        self.assertEqual(one.read_bytes(), two.read_bytes())
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.package(build, self.base, out="one")


if __name__ == "__main__":
    unittest.main()
