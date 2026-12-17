"""Offline rollback file check for 5653, Heltec V4 PA R2, 419e1f5 to 3c2ec00 only.

No device access or recovery operations. See docs/r2-recovery.md.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import sys
from typing import NamedTuple
import zipfile


class Image(NamedTuple):
    revision: str
    length: int
    sha256: str
    runtime: str


SENDER = Image("1105919305b37f84b2dc37e9cddce0fc4b0f9d55", 1_480_464,
               "58e9893c5090a0e994621ace2afeb3d2f33033d6e278b6f879509f1a514b1abb",
               "d07c5b47365d008dfade858ae7d155f0198739a04ad57773187b75aff188ef6b")
OLD = Image("419e1f5de5d11f21d11332f4cd25b8f78adf46b5", 1_482_896,
            "7ead3e8276af800463d2a457d8e7d2f40b407fb1eeb69316bb2b9d69d454a2e3",
            "e0cdfcee9eb8430c80c2a41b53a6dc99a57b57b72f50f2dfc7da2e0f4358ebc6")
NEW = Image("3c2ec00b6a6d7c0d265f4761c26c75c5981aa3ca", 1_483_088,
            "159378ff2fef8f238998d1870192de7312f6ea9fd580d822eb44ebe5bdc54051",
            "6765bf1c0db19865dcabeba7f580043f4e8632e20f11e48180ae637d7833aced")
ZIP_SHA256 = "4307793a4e25a874e1c5284e599b0b899ac246ff47b44cb268a3bf14262f014d"
SOURCE_SHA256 = "4c89e9c3adb7970205a46566b49d2edc6dc9a5dccc8e345db1dfae709923a297"
TABLE_SHA256 = "6a88d59601a83a16a19a08114b59d338324b8dec267d8b43e5d61ad56ec92102"
FLASH = 0x1000000
SLOT = 0x10000
TABLE = 0x8000
TABLE_LENGTH = 3072
APP_NAME = "RNode-V4-PA-R2-3c2ec00.application.bin"
FLAGS = ("-DBOARD_MODEL=0x3F -DSTUDIO_GNSS_HELTEC_V4_R2=1 "
         "-DSTUDIO_BATTERY_GPS=1 -DSTUDIO_RELAY=1")


class Rejected(ValueError):
    """Messages are fixed strings. Never echo a private path or record."""


def require(test, message):
    if not test:
        raise Rejected(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, limit, label):
    require(not str(path).startswith(("\\\\", "//")), "Use a local file path.")
    try:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit,
                label + " must be a regular file within the size limit.")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        require(len(data) == info.st_size, label + " changed size while reading.")
        return data
    except OSError:
        raise Rejected("Cannot read " + label + ".") from None


def parse_record(data):
    def unique(items):
        result = dict(items)
        require(len(result) == len(items), "Duplicate metadata field.")
        return result

    try:
        obj = json.loads(data.decode("utf8"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise Rejected("Unreadable JSON metadata.") from None
    require(isinstance(obj, dict), "Expected a JSON object.")
    return obj


def verify_image(data, expected):
    # Whole-image pins identify the exact reviewed files. The device reports
    # the embedded SHA-256, which excludes its own trailing 32 bytes.
    require(len(data) == expected.length <= 0x200000 and sha(data) == expected.sha256,
            "Unexpected application length or file digest.")
    require(data[0] == 0xe9 and data[12:14] == b"\x09\x00" and data[23] == 1,
            "Unexpected ESP32-S3 application header.")
    require(data[-32:].hex() == expected.runtime == sha(data[:-32]),
            "Application runtime digest mismatch.")


def write_extent(source, target):
    # esptool 5.4.0 ESP32S3ROM.FLASH_SECTOR_SIZE. The two applications end
    # in different sectors. Both directions must cover the same footprint.
    length = (max(source.length, target.length) + 4095) & ~4095
    require(0 < length <= 0x200000, "Write exceeds the application partition.")
    return length


def verify_package(path):
    data = read_file(path, 16 * 1024 * 1024, "firmware ZIP")
    require(sha(data) == ZIP_SHA256, "Expected the exact 3c2ec00 local review ZIP.")
    # Only parse the pinned archive. Never execute or extract its members.
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        meta = parse_record(archive.read("manifest.json"))
        require(meta.get("application_only") is True and meta.get("revision") == NEW.revision
                and meta.get("partition") == "no_ota" and meta.get("partition_sha256") == TABLE_SHA256
                and meta.get("flags") == FLAGS and meta.get("core") == "esp32 2.0.17"
                and meta.get("fqbn") == "esp32:esp32:esp32s3:CDCOnBoot=cdc"
                and meta.get("length") == NEW.length and meta.get("sha256") == NEW.sha256
                and meta.get("runtime") == NEW.runtime, "Firmware manifest does not match the R2 profile.")
        require(meta.get("source_sha256") == SOURCE_SHA256 == sha(archive.read("RNode_Firmware-source.zip")),
                "Firmware source archive mismatch.")
        image = archive.read(APP_NAME)
        verify_image(image, NEW)
        return image


def verify(directory, firmware_zip, expected_receipt_sha256):
    require(re.fullmatch("[0-9a-fA-F]{64}", expected_receipt_sha256),
            "Supply a trusted 64-digit hexadecimal receipt SHA-256.")
    receipt = read_file(directory / "receipt.json", 4096, "receipt")
    require(sha(receipt) == expected_receipt_sha256.lower(), "Receipt differs from the trusted SHA-256.")
    require(read_file(directory / "begun.json", 4096, "transaction marker") == receipt,
            "Transaction marker differs from the receipt.")
    record = parse_record(receipt)
    fixed = dict(board="5653", length=FLASH, partition=TABLE_SHA256,
                 old=OLD.revision, new=NEW.revision, old_app=OLD.sha256, new_app=NEW.sha256,
                 old_run=OLD.runtime, new_run=NEW.runtime)
    private = {"snapshot", "silicon_binding", "eeprom"}
    require(record.keys() == fixed.keys() | private and type(record["length"]) is int
            and all(record[k] == v for k, v in fixed.items()),
            "Expected the 5653 receipt for 419e1f5 to 3c2ec00.")
    require(all(isinstance(record[k], str) and re.fullmatch("[0-9a-f]{64}", record[k])
                for k in private), "Incomplete backup or device binding digests.")
    verify_package(firmware_zip)
    rollback = read_file(directory / "rollback.application.bin", OLD.length, "rollback application")
    verify_image(rollback, OLD)
    flash = read_file(directory / "before.bin", FLASH, "full flash backup")
    require(len(flash) == FLASH and sha(flash) == record["snapshot"], "Full flash size or digest mismatch.")
    require(sha(flash[TABLE:TABLE + TABLE_LENGTH]) == TABLE_SHA256, "Backup partition table mismatch.")
    require(flash[SLOT:SLOT + OLD.length] == rollback, "Backup application differs from rollback file.")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unrecognized options, including file paths.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid arguments. Use --help for required inputs.\n")


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--transaction-dir", type=Path, required=True, help="Private started transaction folder")
    parser.add_argument("--firmware-zip", type=Path, required=True, help="Exact 3c2ec00 R2 local review ZIP")
    parser.add_argument("--expected-receipt-sha256", required=True,
                        help="SHA-256 of receipt.json from a trusted independent record")
    args = parser.parse_args(argv)
    try:
        verify(args.transaction_dir, args.firmware_zip, args.expected_receipt_sha256)
    except Rejected as exc:
        print("File check refused.", exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        print("File check refused. Unreadable input or inconsistent archive.", file=sys.stderr)
        return 1
    print("5653 rollback files match the pinned 419e1f5 to 3c2ec00 transaction.")
    print("Device state unknown. Installation and restore disabled.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
