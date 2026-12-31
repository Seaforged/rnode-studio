"""Pack one finished candidate build, its committed source and license notices into an offline kit. Reads files only.

    python -IB tools/package_candidate.py --build WORK --commit FULL_ID --tools BUNDLE --compiler GCC_ROOT --out DIR

WORK is a finished build_candidate.py work directory. Only its receipt, exported application and the application, ELF
and partition files in out/ are read. kit/inventory.json lists, for one reviewed sketch and lock, what the image links,
the third-party source copied from the tool bundle, the license and source notices in kit/notices and the compiler,
which build inputs the kit carries or only names, and the gaps that remain. kit/OBJECTS.tsv maps each selected object
to its source and notices. Nothing is built, downloaded, uploaded, installed or changed. Files that agree with each other are not an
approval, a release, a legal review or a hardware result.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_candidate as c  # noqa: E402

r2 = c.r2
ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent / "kit"
LOCK_PATH = "firmware/tools/r2-3c2ec00.lock.json"
# Committed paths copied to source/. The candidate guide's links resolve to the other three documents.
SOURCE = ("LICENSE", "firmware", "studio/docs/candidate-firmware.md", "studio/docs/r2-recovery.md",
          "studio/docs/r2-service.md", "studio/gps_share.md")
REVIEWED = ("sketch_tree", "sketch_files_sha256", "lock_sha256")
RECEIPT_KEYS = {"status", "approved", "hardware_tested", "notice", "commit", "sketch_tree", "sketch_files_sha256",
                "lock_sha256", "fqbn", "flags", "matches_3c2ec00_release", "image", "flash_bytes", "flash_max",
                "static_ram_bytes", "static_ram_free_bytes", "static_ram_max", "export"}
PRIVATE = re.compile(r"(?i)(^|/)([^/]*\.(eeprom|pem|key|p12|pfx|jks|keystore|kdbx)|\.env"
                     r"|id_(rsa|dsa|ecdsa|ed25519)[^/]*|[^/]*(backup|identit|profile|secret)[^/]*)(/|$)")
LINK = re.compile(r"\]\(([^)\s]+)\)")
SKETCH_PREFIX = "firmware/RNode_Firmware/"
OBJECTS_HEADER = "archive\tmember\torigin\tsource\tblob\tclass\tnotices"
STATUS = {"carried": "Carried", "external": "External", "withheld": "Withheld", "unavailable": "Unavailable"}

READ_FIRST = """# Read first: unqualified Heltec V4 PA R2 firmware candidate

**This kit installs nothing.** It holds one application image, its build receipt, the committed source the receipt \
names, the source of the Arduino core parts and libraries compiled into the image, the build recipe, license notices \
and this note. It has no backup, no rollback image and no install command \
for this image. The upstream source and the historical guides it includes describe installing other images. Do not \
use those steps for this one.

**This is an unqualified candidate, not a release.** The receipt says `"status": "unqualified candidate"`, \
`"approved": false` and `"hardware_tested": false`, and this kit keeps those values. The receipt is unsigned. \
Matching checksums show only that these files agree with each other. They do not show who built them, that anyone \
approved them or that the image works on a board.

## Identify the image

| Item | Value |
|---|---|
| Source commit | `{commit}` |
| Sketch tree | `{sketch_tree}` |
| Application file | `{export}`, {length:,} bytes |
| Application file SHA-256 | `{sha256}` |
| Running digest | `{runtime}` |
| ELF SHA-256 | `{elf_sha256}`. The ELF is not included because it contains build host paths |
| Required partition table SHA-256 | `{partition_sha256}` |
| Lock SHA-256 | `{lock_sha256}` |

**Two different digests.** The application file SHA-256 covers the whole file. Use it to check this download. The \
running digest covers the file without its final 32 bytes, where the image stores that digest. The board reports \
the running digest, so it never equals the file SHA-256. Compare all 64 digits of the right one.

## Board and layout

- Only the **Heltec WiFi LoRa 32 V4 PA ESP32-S3 R2** with 2 MB PSRAM. Not the R8. USB identity and flash size \
alone cannot tell an R2 from an R8.
- This is an application only, for a board **already provisioned** with the R2 `no_ota` single-slot layout: the \
partition table above and one 2 MiB application slot at `0x10000`. It holds no bootloader, partition table or \
per-board data, so it cannot set up a blank or erased board.
- There is one application slot. An interrupted write can leave the board unable to start.
- The firmware keeps the radio off while the board's stored target digest differs from the running image. No tool \
in this kit sets it.

## Rollback and recovery

A *prepared* rollback is the board's previous application, taken from a new private full backup of that same board \
and checked against the running digest the board reported. An *exercised* rollback has been written back and \
checked on the board. Preparing one does not show that it works. Neither shows that a board can be rescued after an \
interrupted write or a power loss. This kit includes no backup or rollback image and claims none of these.

## Before anyone installs it

Installing is a separate decision for one exact board, one backup and its rollback image. The owner approves it in \
writing and the bench operator carries it out. Follow the [candidate guide](source/studio/docs/candidate-firmware.md) \
from the source commit. The [R2 service drill](source/studio/docs/r2-service.md), \
[offline recovery check](source/studio/docs/r2-recovery.md) and [GPS sharing guide](source/studio/gps_share.md) are \
included only so the guide's links work. The drill and the check cover earlier images and refuse this one.

A bench report about this image, if you receive one, is separate evidence about the boards it names. It is not part \
of this kit and does not change the receipt.

## Check and rebuild

From this folder, check every file against [SHA256SUMS.txt](SHA256SUMS.txt), for example with \
`sha256sum -c SHA256SUMS.txt`. [MANIFEST.json](MANIFEST.json) lists the identities and what was left out.

The [firmware notes](source/firmware/README.md) describe the locked candidate build. The \
[reference build guide](source/firmware/tools/R2_BUILD.md) lists the pinned tools. A byte-for-byte rebuild needs a \
Git checkout containing the source commit, plus the tool bundle and compiler named by the \
[lock](source/firmware/tools/r2-3c2ec00.lock.json). Only such a rebuild shows that the image came from this \
source. Compiling the source any other way makes a new, unqualified image, usually with different digests. \
[third_party](third_party/) holds the unchanged source of the Arduino core parts and libraries compiled into the \
image, for review. The precompiled ESP-IDF libraries, the binary-only libraries and the compiler are not included. \
[NOTICES.md](NOTICES.md) says which build inputs this kit carries, which it only identifies and which still need a \
release decision.

## Licenses

The image is a modified RNode Firmware under the GNU GPL version 3 or later. [NOTICES.md](NOTICES.md) lists every \
component linked into the image with its notices, and the **notice gaps that remain**. While that list has entries, \
the kit is incomplete. Matching files and a completed inventory are not a legal review, publisher authentication or \
approval to release.
"""

NOTICES_MD = """# Licenses and notices

The application is a modified [RNode Firmware](source/firmware/RNode_Firmware/README.md) by Mark Qvist and \
contributors, under the [GNU GPL version 3 or later](source/firmware/RNode_Firmware/LICENSE). Its source includes \
an SX1276 driver under the MIT license by Sandeep Mistry and Mark Qvist. The [firmware notes](source/firmware/README.md) \
describe the changes from upstream. `source/` holds the complete committed firmware source the receipt names.

The project's original build, test and packaging tools are under the [MIT license](source/LICENSE). That grant does \
not relicense the firmware.

## Components linked into the application

This inventory was reviewed for sketch tree `{sketch_tree}`, sketch files `{sketch_files_sha256}` and lock \
`{lock_sha256}`. {method} The packager refuses any other sketch or lock until the inventory is reviewed again.

Files under `notices/` are unchanged upstream license files and upstream source files whose own notices apply, each \
checked by SHA-256 and Git blob ID against the commit that [MANIFEST.json](MANIFEST.json) names, or license files of \
the locked compiler. [OBJECTS.tsv](OBJECTS.tsv) gives every selected object and reviewed header with its source file \
and the notices that cover it. `third_party/` holds the \
complete, unchanged source of the Arduino core parts and libraries compiled into the image, checked against pinned \
digests of the locked tool bundle.

| Component | Version | Terms | In the image as | Notices |
|---|---|---|---|---|
{table}

## Build and relink inputs

Naming an input here does not supply it. *Carried* inputs are in this kit. *External* inputs are identified only by \
the immutable reference given. *Withheld* inputs exist but are left out. *Unavailable* inputs have no immutable public \
reference. Each release decision listed is open. This kit does not answer it.

{inputs}

## Notice gaps

Each gap below leaves this kit incomplete. Do not fill one with text from another version.

{gaps}
"""


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), "-c", "core.autocrlf=false", *args],
                                   env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))


def committed_source(commit):
    """Return {repository path: (mode, bytes)} for SOURCE exactly as committed."""
    modes = {}
    for row in git("ls-tree", "-r", "-z", "--full-tree", commit, "--", *SOURCE).split(b"\0")[:-1]:
        meta, path = row.split(b"\t", 1)
        mode, kind, _ = meta.split(b" ")
        name = path.decode("utf8")
        r2.require(kind == b"blob" and mode in (b"100644", b"100755"), f"Not an ordinary file: {name}")
        modes[name] = int(mode, 8)
    for want in SOURCE:
        r2.require(any(n == want or n.startswith(want + "/") for n in modes), f"Missing from commit: {want}")
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", commit, "--", *SOURCE))) as archive:
        r2.require(archive.comment.decode("ascii") == commit, "Source archive names another commit")
        files = {i.filename: archive.read(i) for i in archive.infolist() if not i.is_dir()}
    r2.require(sorted(files) == sorted(modes), "Source archive differs from the committed tree")
    return {name: (modes[name], files[name]) for name in modes}


def check_build(build, commit, lock_bytes):
    """Return the receipt, its original bytes and the application after checking every recorded identity."""
    raw = (build / "candidate-receipt.json").read_bytes()
    receipt = json.loads(raw)
    r2.require(raw == (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf8"),
               "Receipt was rewritten after the build")
    r2.require(set(receipt) == RECEIPT_KEYS, "Receipt fields differ from build_candidate.py")
    r2.require(receipt["status"] == "unqualified candidate" and receipt["approved"] is False
               and receipt["hardware_tested"] is False and receipt["notice"] == c.NOTICE
               and receipt["matches_3c2ec00_release"] is False, "Receipt status was altered")
    r2.require(receipt["commit"] == commit, "Receipt names another commit")
    r2.require(receipt["export"] == f"RNode-V4-PA-R2-candidate-{commit[:12]}.application.bin",
               "Unexpected application name")
    r2.require(r2.sha(lock_bytes) == receipt["lock_sha256"], "Lock differs between commit and receipt")
    lock = json.loads(lock_bytes)
    r2.require((receipt["fqbn"], receipt["flags"]) == (lock["fqbn"], lock["flags"]), "Board options differ")
    actual = r2.image_report(build / "out", lock)["actual"]
    r2.require(actual["partition_sha256"] == lock["expected"]["partition_sha256"],
               "Partition table differs from the R2 no_ota layout")
    r2.require(actual == receipt["image"], "Build output differs from the receipt")
    app = (build / receipt["export"]).read_bytes()
    r2.require(app == (build / "out/RNode_Firmware.ino.bin").read_bytes(), "Exported application differs")
    return receipt, raw, app


def check_sketch(commit, receipt, source):
    """The kit's sketch must be the archive build_candidate.py compiled, with the digests in the receipt."""
    tree, raw = c.sketch_archive(commit)
    r2.require(tree == receipt["sketch_tree"], "Sketch tree differs from the receipt")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive, tempfile.TemporaryDirectory() as tmp:
        archive.extractall(tmp)
        r2.require(r2.tree_digest(Path(tmp)) == receipt["sketch_files_sha256"], "Sketch files differ from the receipt")
        built = {i.filename: archive.read(i) for i in archive.infolist() if not i.is_dir()}
    kit = {n[len(SKETCH_PREFIX):]: d for n, (_, d) in source.items() if n.startswith(SKETCH_PREFIX)}
    r2.require(kit == built, "Kit source differs from the compiled sketch")


def kit_path(name, prefix):
    r2.require(name.startswith(prefix) and ".." not in name.split("/"), f"Unexpected kit path in the inventory: {name}")
    return name


def third_party(inventory, tools):
    """Each reviewed source folder of the tool bundle, whole and unchanged, under its kit path."""
    files = {}
    for entry in inventory["sources"]:
        root = tools / entry["from"]
        got = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        digest = r2.sha(json.dumps(sorted((n, r2.sha(d)) for n, d in got.items()), separators=(",", ":")).encode())
        r2.require(digest == entry["sha256"], f"Third-party source differs from the reviewed inventory: {entry['from']}")
        files.update({kit_path(f"{entry['to']}/{n}", "third_party/"): d for n, d in got.items()})
    return files


def notices(inventory, compiler):
    """License files from kit/notices, which must equal the upstream Git blob, and from the locked compiler."""
    files, roots = {}, {"kit": ASSETS, "compiler": compiler}
    for entry in inventory["notices"]:
        path = roots[entry["from"]] / entry["path"]
        r2.require(path.is_file(), f"Missing notice: {entry['path']}")
        data = path.read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        r2.require(r2.sha(data) == entry["sha256"] and (entry["from"] != "kit" or entry.get("blob") == blob),
                   f"Notice differs from the reviewed inventory: {entry['path']}")
        name = entry["path"] if entry["from"] == "kit" else "notices/compiler/" + entry["path"]
        files[kit_path(name, "notices/")] = data
    return files


def objects(inventory, files):
    """kit/OBJECTS.tsv as reviewed. Every notice or source it names must be in the kit."""
    data = (ASSETS / "OBJECTS.tsv").read_bytes()
    r2.require(r2.sha(data) == inventory["objects_sha256"], "OBJECTS.tsv differs from the reviewed inventory")
    lines = data.decode("utf8").split("\n")
    r2.require(lines[0] == OBJECTS_HEADER and lines[-1] == "", "OBJECTS.tsv columns differ")
    for row in lines[1:-1]:
        cells = row.split("\t")
        r2.require(len(cells) == 7, "OBJECTS.tsv columns differ")
        for name in cells[6].split(","):
            r2.require(name in files, f"OBJECTS.tsv names a file the kit lacks: {name}")
    return data


def check_inputs(inventory, files):
    """Only a carried input names kit paths, and each of those must hold files."""
    for entry in inventory["inputs"]:
        r2.require(entry["status"] in STATUS, f"Unknown input status: {entry['name']}")
        kit = entry.get("kit", [])
        r2.require(bool(kit) == (entry["status"] == "carried"), f"Input status and kit paths differ: {entry['name']}")
        for path in kit:
            r2.require(any(n.startswith(path + "/") for n in files), f"Carried input is not in the kit: {path}")


def link(path):
    name = path.rstrip("/").rsplit("/", 1)[-1] + ("/" if path.endswith("/") else "")
    return f"[{name}]({path})"


def input_line(entry):
    where = " in " + ", ".join(f"`{k}`" for k in entry["kit"]) if entry.get("kit") else ""
    words = [f"- **{entry['name']}**: {STATUS[entry['status']]}{where}. {entry['identity']}."]
    words += [f"{entry['note']}."] if entry.get("note") else []
    words += [f"Open release decision: {entry['decision']}."] if entry.get("decision") else []
    return " ".join(words)


def notices_md(inventory):
    table = "\n".join(f"| {c['name']} | {c['version']} | {c['terms']} | {c['linked']} | "
                      f"{', '.join(map(link, c['notices']))} |" for c in inventory["components"])
    return NOTICES_MD.format(
        **inventory["reviewed"], table=table, inputs="\n".join(map(input_line, inventory["inputs"])),
        gaps="\n".join(f"{i}. {g}." for i, g in enumerate(inventory["gaps"], 1)) or "None are recorded.")


def broken_links(files):
    """Relative Markdown links that miss the kit. Upstream sketch and third-party documents keep their own links."""
    dirs = {n.rsplit("/", k)[0] for n in files for k in range(1, n.count("/") + 1)}
    for name, data in files.items():
        if name.endswith(".md") and not name.startswith(("source/" + SKETCH_PREFIX, "third_party/")):
            for target in LINK.findall(data.decode("utf8")):
                path = posixpath.normpath(posixpath.join(posixpath.dirname(name), target.split("#")[0]))
                if not re.match(r"[a-z]+:|#", target) and path not in files and path not in dirs:
                    yield f"{name} -> {target}"


def sums(files):
    return "".join(f"{r2.sha(files[n])}  {n}\n" for n in sorted(files)).encode("utf8")


def zip_bytes(stem, files, modes):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name in sorted(files):
            entry = zipfile.ZipInfo(f"{stem}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = modes.get(name, 0o100644) << 16
            z.writestr(entry, files[name])
    return buffer.getvalue()


def check_zip(data, stem, files):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        r2.require(z.testzip() is None, "ZIP CRC check failed")
        r2.require(z.namelist() == [f"{stem}/{n}" for n in sorted(files)], "ZIP membership differs")
        r2.require(all(r2.sha(z.read(f"{stem}/{n}")) == r2.sha(d) for n, d in files.items()),
                   "ZIP content differs")


def package(build, commit, tools, compiler, out):
    r2.require(re.fullmatch(r"[0-9a-f]{40}", commit), "Name the source by its full 40-character commit ID")
    source = committed_source(commit)
    r2.require(LOCK_PATH in source, f"Missing from commit: {LOCK_PATH}")
    receipt, raw, app = check_build(build, commit, source[LOCK_PATH][1])
    check_sketch(commit, receipt, source)
    inventory_raw = (ASSETS / "inventory.json").read_bytes()
    inventory = json.loads(inventory_raw)
    r2.require(all(receipt[k] == inventory["reviewed"][k] for k in REVIEWED),
               "The component inventory was reviewed for another sketch or lock. Check what this build links and "
               "review kit/inventory.json again")
    image = receipt["image"]
    stem = f"RNode-V4-PA-R2-candidate-{commit[:12]}-{image['sha256'][:12]}-kit"
    files = {f"source/{n}": d for n, (_, d) in source.items()}
    modes = {f"source/{n}": m for n, (m, _) in source.items()}
    files.update(notices(inventory, compiler))
    files.update(third_party(inventory, tools))
    files["OBJECTS.tsv"] = objects(inventory, files)
    check_inputs(inventory, files)
    files[receipt["export"]] = app
    files["candidate-receipt.json"] = raw
    files["READ-FIRST.md"] = READ_FIRST.format(**receipt, **image).encode("utf8")
    files["NOTICES.md"] = notices_md(inventory).encode("utf8")
    manifest = {
        "kit": stem, "commit": commit, "sketch_tree": receipt["sketch_tree"],
        "sketch_files_sha256": receipt["sketch_files_sha256"], "lock_sha256": receipt["lock_sha256"],
        "image": image, "export": receipt["export"], "receipt_sha256": r2.sha(raw),
        "checked": "Application, receipt, ELF and partition digests, lock, committed sketch, the reviewed component "
                   "inventory, its third-party source and its notices agree. That is not an approval, a release, a "
                   "legal review or a hardware result.",
        "source": list(SOURCE), "notices": sorted(n for n in files if n.startswith("notices/")),
        "notice_gaps": inventory["gaps"], "inventory": inventory, "inventory_sha256": r2.sha(inventory_raw),
        "not_included": ["ELF, map, build log and command line: they contain build host paths",
                         "Bootloader and partition table: they provision a blank board",
                         "Toolchain, caches, backups, identities, profiles and keys"],
        "packager_sha256": r2.sha(Path(__file__).read_bytes()),
    }
    files["MANIFEST.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf8")
    private = [n for n in files if PRIVATE.search(n)]
    r2.require(not private, "Private-looking member: " + ", ".join(private))
    r2.require([n for n in files if n.endswith(".bin")] == [receipt["export"]], "Unexpected image in source")
    files["SHA256SUMS.txt"] = sums(files)
    broken = list(broken_links(files))
    r2.require(not broken, "Broken links: " + ", ".join(broken))
    data = zip_bytes(stem, files, modes)
    check_zip(data, stem, files)
    out.mkdir(parents=True, exist_ok=True)
    target, sidecar = out / f"{stem}.zip", out / f"{stem}.zip.sha256"
    r2.require(not target.exists() and not sidecar.exists(), "Kit already exists. Choose a new output directory")
    with target.open("xb") as f:
        f.write(data)
    check_zip(target.read_bytes(), stem, files)
    line = sums({target.name: data})
    with sidecar.open("xb") as f:
        f.write(line)
    return line.decode("utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", type=Path, required=True, help="Finished build_candidate.py work directory")
    parser.add_argument("--commit", required=True, help="Full 40-character ID of the commit that was built")
    parser.add_argument("--tools", type=Path, required=True, help="Locked Arduino tool bundle, for third-party source")
    parser.add_argument("--compiler", type=Path, required=True, help="Locked Xtensa ESP32-S3 GCC root, for notices")
    parser.add_argument("--out", type=Path, required=True, help="Directory for the kit ZIP and its .sha256")
    opt = parser.parse_args()
    try:
        print(package(opt.build, opt.commit, opt.tools, opt.compiler, opt.out), end="")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as e:
        sys.exit(f"Packaging failed: {e}")
    gaps = json.loads((ASSETS / "inventory.json").read_bytes())["gaps"]
    print(f"Unqualified candidate kit. Recorded notice gaps: {len(gaps)}. See NOTICES.md.")
