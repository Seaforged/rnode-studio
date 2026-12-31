"""Build an unqualified candidate application from one commit's sketch. Offline. No upload, port or device.

    python -IB tools/build_candidate.py --commit FULL_COMMIT_ID --tools BUNDLE --compiler GCC_ROOT --work NEW_DIR

The pinned tool bundle, compiler, board options, flags, path maps and image checks are those of build_r2.py,
which still reproduces only the 3c2ec00 release. The source is firmware/RNode_Firmware exactly as committed,
never the working tree. The result is a new build: not approved and not tested on hardware, whatever its digest.
"""
import argparse
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_r2 as r2  # noqa: E402

SKETCH = Path(__file__).resolve().parents[1] / "RNode_Firmware"
SIZES = re.compile(r"Sketch uses (\d+) bytes .*?Maximum is (\d+) bytes\.\s*Global variables use (\d+) bytes "
                   r".*?leaving (\d+) bytes for local variables\. Maximum is (\d+) bytes\.", re.S)
NOTICE = ("Unqualified candidate: a new build of the named commit, not an approved release. "
          "Not tested on hardware. Nothing was uploaded or installed.")


def sketch_archive(commit):
    """Return the committed sketch tree ID and a ZIP of exactly that tree."""
    r2.require(re.fullmatch(r"[0-9a-f]{40}", commit), "Name the candidate by its full 40-character commit ID")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(SKETCH), "-c", "core.autocrlf=false", *args],
                                       env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))

    r2.require(git("cat-file", "-t", commit).strip() == b"commit", "Not a commit")
    tree = git("rev-parse", "--verify", commit + ":./").decode("ascii").strip()
    # Run from the sketch folder, git archives only that folder, relative to it.
    raw = git("archive", "--format=zip", commit)
    listed = git("ls-tree", "-r", "-z", "--name-only", "--full-tree", tree).split(b"\0")[:-1]
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = sorted(n for n in archive.namelist() if not n.endswith("/"))
        r2.require(archive.comment.decode("ascii") == commit and
                   names == sorted(n.decode("utf8") for n in listed),
                   "Archive differs from the committed sketch tree")
    return tree, raw


def record(work, lock, commit, tree, sketch_sha256):
    """Check the image, then write the receipt and export the application under a candidate name."""
    report = r2.image_report(work / "out", lock)
    image = report["actual"]
    r2.require(image["partition_sha256"] == lock["expected"]["partition_sha256"],
               "Partition table differs from the R2 no_ota layout")
    sizes = SIZES.search((work / "build.log").read_text(encoding="utf8", errors="replace"))
    r2.require(sizes, "Size report missing from build log")
    target = work / f"RNode-V4-PA-R2-candidate-{commit[:12]}.application.bin"
    receipt = {
        "status": "unqualified candidate", "approved": False, "hardware_tested": False, "notice": NOTICE,
        "commit": commit, "sketch_tree": tree, "sketch_files_sha256": sketch_sha256,
        "lock_sha256": r2.sha(r2.LOCK.read_bytes()), "fqbn": lock["fqbn"], "flags": lock["flags"],
        "matches_3c2ec00_release": report["matched"], "image": image,
        "flash_bytes": int(sizes[1]), "flash_max": int(sizes[2]), "static_ram_bytes": int(sizes[3]),
        "static_ram_free_bytes": int(sizes[4]), "static_ram_max": int(sizes[5]), "export": target.name,
    }
    with target.open("xb") as out:
        out.write((work / "out/RNode_Firmware.ino.bin").read_bytes())
    r2.require(r2.sha(target.read_bytes()) == image["sha256"], "Export mismatch")
    text = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    (work / "candidate-receipt.json").write_bytes(text.encode("utf8"))
    return text


def build(tools, compiler, work, commit, *, legacy_compiler_root=None):
    # The same preconditions and workspace as build_r2.build(), which stays byte-for-byte historical.
    r2.require(os.name == "nt", "This lock uses Windows x64 tools")
    for root in (tools, compiler, work):
        r2.require(re.fullmatch(r"[A-Za-z]:/[A-Za-z0-9_./-]+", root.as_posix()),
                   "Use a local path with only letters, digits, underscores, dashes and dots")
    for root in (tools, compiler):
        r2.require(not work.is_relative_to(root), "Output must be separate from toolchain")
    r2.require(not work.exists(), "Work directory must be new")
    compiler_map = r2.compiler_prefix(compiler, legacy_compiler_root)
    lock = json.loads(r2.LOCK.read_bytes())
    tree, raw = sketch_archive(commit)
    print("Checking pinned toolchain", flush=True)
    r2.verify_tools(tools, compiler, lock)
    work.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        archive.extractall(work / "RNode_Firmware")
    sketch_sha256 = r2.tree_digest(work / "RNode_Firmware")
    shutil.copytree(tools / "data/packages", work / "data/packages")
    for name in r2.INDEXES:
        shutil.copyfile(tools / "data" / name, work / "data" / name)
    (work / "tmp").mkdir()
    config = f"""directories:
  data: {(work/'data').as_posix()}
  downloads: {(work/'cache').as_posix()}
  user: {(tools/'user').as_posix()}
build_cache:
  path: {(work/'compiled').as_posix()}
updater:
  enable_notification: false
"""
    (work / "arduino-cli.yaml").write_text(config, encoding="utf8")
    args = r2.command(tools, compiler, work, lock, compiler_map)
    (work / "command.json").write_text(json.dumps(args, indent=2), encoding="utf8")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ARDUINO_")}
    env.update({k: str(work / "tmp") for k in ("TEMP", "TMP", "TMPDIR")})
    env["ARDUINO_UPDATER_ENABLE_NOTIFICATION"] = "false"
    print("Compiling candidate", commit, flush=True)
    with (work / "build.log").open("xb") as log:
        subprocess.run(args, env=env, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=1800)
    print(record(work, lock, commit, tree, sketch_sha256) + NOTICE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--commit", required=True, help="Full 40-character ID of the commit to build")
    parser.add_argument("--tools", type=Path, required=True, help="Preinstalled Arduino tool bundle")
    parser.add_argument("--compiler", type=Path, required=True, help="Xtensa ESP32-S3 GCC root")
    parser.add_argument("--work", type=Path, required=True, help="New build directory")
    parser.add_argument("--legacy-compiler-root",
                        help="Original compiler prefix, as for build_r2.py. Keep logs private.")
    opt = parser.parse_args()
    try:
        build(opt.tools.resolve(), opt.compiler.resolve(), opt.work.resolve(), opt.commit,
              legacy_compiler_root=opt.legacy_compiler_root)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as e:
        sys.exit(f"Build failed: {e}")
