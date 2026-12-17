"""Rebuild the pinned V4 PA R2 application offline. No upload or device I/O."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import zipfile

LOCK = Path(__file__).with_name("r2-3c2ec00.lock.json")
LEGACY_GCC_SHA256 = "3f25e00096e84441fc3784fdcccf10cf18bbb6ab53ce35bb33f4db5352c3d1aa"
INDEXES = ("library_index.json", "library_index.json.sig", "package_index.json",
           "package_index.json.sig", "package_esp32_index.json")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tree_digest(root):
    """Hash relative paths and contents. Ignore timestamps, native separators and ordering."""
    require(root.is_dir(), f"Missing directory {root}")
    rows = []
    for directory, dirs, files in os.walk(root, onerror=raise_error):
        for name in dirs + files:
            p = Path(directory) / name
            require(not p.is_symlink(), f"Unexpected symlink {p}")
        for name in files:
            p = Path(directory) / name
            with p.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            rows.append((p.relative_to(root).as_posix(), digest))
    require(rows, f"Empty directory {root}")
    return sha(json.dumps(sorted(rows), separators=(",", ":")).encode("ascii"))


def raise_error(exc):
    raise exc


def tools_manifest(tools, compiler):
    return {
        **{name: sha((tools / name).read_bytes()) for name in
           ("tools/arduino-cli.exe", "esptool/esptool/esptool.exe",
            *("data/" + name for name in INDEXES))},
        "data/packages": tree_digest(tools / "data/packages"),
        "user": tree_digest(tools / "user"),
        "compiler": tree_digest(compiler),
    }


def verify_tools(tools, compiler, lock):
    observed = tools_manifest(tools, compiler)
    require(observed == lock["inputs"],
            "Toolchain mismatch: " + ", ".join(k for k in observed if observed[k] != lock["inputs"].get(k)))


def source_bytes(path, lock):
    if path:
        raw = path.read_bytes()
        if sha(raw) == lock["review_sha256"]:
            with zipfile.ZipFile(io.BytesIO(raw)) as review:
                raw = review.read("RNode_Firmware-source.zip")
    else:
        raw = subprocess.check_output(
            ["git", "-C", str(LOCK.parent.parent), "-c", "core.autocrlf=false",
             "archive", "--format=zip", lock["revision"]],
            env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
        )
    require(sha(raw) == lock["source_sha256"], "Expected the pinned source ZIP or local review ZIP")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(archive.comment.decode("ascii") == lock["revision"], "Source revision mismatch")
    return raw


def compiler_prefix(compiler, hint):
    """Match the lower-case native include paths embedded in the original ELF."""
    def native(path):
        p = PureWindowsPath(path)
        require(re.fullmatch(r"[A-Za-z]:/[A-Za-z0-9_./-]+", p.as_posix()) and ".." not in p.parts,
                "Expected a simple absolute Windows compiler root")
        return str(p).lower()

    current = native(compiler)
    legacy = current if hint is None else native(hint)
    require(sha(legacy.encode("ascii")) == LEGACY_GCC_SHA256,
            "Supply the original pinned compiler path via --legacy-compiler-root")
    return "" if current == legacy else f" -ffile-prefix-map={current}={legacy}"


def command(tools, compiler, work, lock, compiler_map=""):
    prefix = (f"-ffile-prefix-map={tools.as_posix()}=/firmware "
              f"-ffile-prefix-map={work.as_posix()}=/firmware/build{compiler_map}")
    args = [str(tools / "tools/arduino-cli.exe"), "--config-file", str(work / "arduino-cli.yaml"),
            "compile", "--clean", "--verbose", "--jobs", "1", "--fqbn", lock["fqbn"],
            "--build-path", str(work / "out")]
    esptool = (tools / "esptool/esptool").as_posix()
    for prop in (
        "build.partitions=no_ota", "upload.maximum_size=2097152",
        "compiler.cpp.extra_flags=" + lock["flags"] + " " + prefix,
        "compiler.c.extra_flags=" + prefix,
        "tools.xtensa-esp32s3-elf-gcc.path=" + compiler.as_posix(),
        "tools.esptool_py.path=" + esptool,
        "runtime.tools.xtensa-esp32s3-elf-gcc.path=" + compiler.as_posix(),
        "runtime.tools.esptool_py.path=" + esptool,
    ):
        args.extend(["--build-property", prop])
    return args + [str(work / "RNode_Firmware")]


def image_report(out, lock):
    app = (out / "RNode_Firmware.ino.bin").read_bytes()
    require(1024 < len(app) <= 0x200000, "Application length outside R2 slot")
    require(app[:1] == b"\xe9" and app[12:14] == b"\x09\x00" and app[23] == 1, "S3 header")
    require(sha(app[:-32]) == app[-32:].hex(), "Appended image digest mismatch")
    elf_hash = sha((out / "RNode_Firmware.ino.elf").read_bytes())
    require(elf_hash == app[0xb0:0xd0].hex(), "Embedded ELF digest mismatch")
    actual = {
        "sha256": sha(app), "runtime": app[-32:].hex(), "length": len(app),
        "elf_sha256": elf_hash,
        "partition_sha256": sha((out / "RNode_Firmware.ino.partitions.bin").read_bytes()),
    }
    return {"revision": lock["revision"], "application_only": True,
            "matched": actual == lock["expected"], "actual": actual}


def build(tools, compiler, work, source=None, *, legacy_compiler_root=None):
    require(os.name == "nt", "This lock uses Windows x64 tools")
    for root in (tools, compiler, work):
        require(re.fullmatch(r"[A-Za-z]:/[A-Za-z0-9_./-]+", root.as_posix()),
                "Use a local path with only letters, digits, underscores, dashes and dots")
    for root in (tools, compiler):
        require(not work.is_relative_to(root), "Output must be separate from toolchain")
    require(not work.exists(), "Work directory must be new")
    compiler_map = compiler_prefix(compiler, legacy_compiler_root)
    lock = json.loads(LOCK.read_bytes())
    raw = source_bytes(source, lock)
    print("Checking pinned toolchain", flush=True)
    verify_tools(tools, compiler, lock)
    work.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        archive.extractall(work / "RNode_Firmware")
    shutil.copytree(tools / "data/packages", work / "data/packages")
    for name in INDEXES:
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
    args = command(tools, compiler, work, lock, compiler_map)
    (work / "command.json").write_text(json.dumps(args, indent=2), encoding="utf8")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ARDUINO_")}
    env.update({k: str(work / "tmp") for k in ("TEMP", "TMP", "TMPDIR")})
    env["ARDUINO_UPDATER_ENABLE_NOTIFICATION"] = "false"
    print("Compiling", lock["revision"], flush=True)
    with (work / "build.log").open("xb") as log:
        subprocess.run(args, env=env, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=1800)
    report = image_report(work / "out", lock)
    report["lock_sha256"] = sha(LOCK.read_bytes())
    result = json.dumps(report, indent=2, sort_keys=True) + "\n"
    (work / "verification.json").write_text(result, encoding="utf8")
    print(result, end="")
    require(report["matched"], "Differences from pinned 3c2ec00 artifact, no application exported")
    target = work / "RNode-V4-PA-R2-3c2ec00.application.bin"
    with target.open("xb") as out:
        out.write((work / "out/RNode_Firmware.ino.bin").read_bytes())
    require(sha(target.read_bytes()) == lock["expected"]["sha256"], "Export mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True, help="Preinstalled Arduino tool bundle")
    parser.add_argument("--compiler", type=Path, required=True, help="Xtensa ESP32-S3 GCC root")
    parser.add_argument("--work", type=Path, required=True, help="New build directory")
    parser.add_argument("--source", type=Path, help="Source or review ZIP. Defaults to local git archive")
    parser.add_argument("--legacy-compiler-root",
                        help="Original compiler prefix for exact 3c2ec00 ELF reproduction. Keep logs private.")
    opt = parser.parse_args()
    try:
        build(opt.tools.resolve(), opt.compiler.resolve(), opt.work.resolve(), opt.source,
              legacy_compiler_root=opt.legacy_compiler_root)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as e:
        sys.exit(f"Build failed: {e}")
