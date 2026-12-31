"""Check the public R2 source files against the pinned application review ZIP, offline."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
CONSOLE = "Release/console_image.bin"
CONSOLE_SHA = "22600e61dc70d68f9c9985fbb2f52a9edf4816f9a0a979aadcde735146b33219"
# Sketch files this checkout changed after 3c2ec00. Every other archived file must still match byte for byte.
CHANGED = frozenset((
    "BLESerial.cpp", "BLESerial.h", "Bluetooth.h", "Config.h", "Display.h", "PacketIO.h", "RNode_Firmware.ino",
    "Remote.h", "StudioBeacon.h", "Utilities.h", "sx126x.cpp", "sx126x.h", "tests/transport_test.py"))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(path):
    lock = json.loads((ROOT / "tools/r2-3c2ec00.lock.json").read_bytes())
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == lock["review_sha256"], "Unexpected release ZIP")
    with ZipFile(io.BytesIO(raw)) as package:
        src = package.read("RNode_Firmware-source.zip")
        app = package.read("RNode-V4-PA-R2-3c2ec00.application.bin")
        manifest = json.loads(package.read("manifest.json"))
        licence = package.read("LICENSE")
    check(sha256(src).hexdigest() == lock["source_sha256"], "Source ZIP mismatch")
    expected = lock["expected"]
    check(len(app) == expected["length"] and sha256(app).hexdigest() == expected["sha256"],
          "Application mismatch")
    check(sha256(app[:-32]).digest() == app[-32:] and app[-32:].hex() == expected["runtime"],
          "Embedded application digest mismatch")
    for key in ("revision", "fqbn", "flags", "source_sha256"):
        check(manifest[key] == lock[key], f"Manifest mismatch in {key}")
    with ZipFile(io.BytesIO(src)) as archive:
        check(archive.comment.decode("ascii") == lock["revision"], "Source revision mismatch")
        check(archive.read("LICENSE") == licence, "License mismatch")
        check(sha256(archive.read(CONSOLE)).hexdigest() == CONSOLE_SHA, "Console mismatch")
        files = [i for i in archive.infolist() if not i.is_dir() and i.filename != CONSOLE]
        check(len(files) == len({i.filename for i in files}) == 129, "Unexpected source list")
        check(CHANGED <= {i.filename for i in files}, "Changed-file list names a file outside the archive")
        for item in files:
            local = ROOT / "RNode_Firmware" / item.filename
            same = local.read_bytes() == archive.read(item)
            check(same != (item.filename in CHANGED), f"Source {'unchanged' if same else 'mismatch'} in {item.filename}")
    return lock["revision"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Original 3c2ec00 application review ZIP")
    try:
        revision = verify(parser.parse_args().archive)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Verification failed: {error}\n")
    print(f"Matched {revision} archive, GPL notice and application digests. "
          f"{129 - len(CHANGED)} repository files are unchanged and the {len(CHANGED)} listed files changed since.")
    print(f"Archive-only upstream asset: {CONSOLE}. Extra local files are not checked.")
