"""Local R2 bench service. Only 1105919 -> 3c2ec00 and its verified rollback.

Windows USB, Heltec V4 PA R2, single application slot. Read docs/r2-service.md
before use. Keep a separate copy of the SHA-256 printed by prepare.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from r2_recovery import (FLASH, SLOT, TABLE, TABLE_LENGTH, TABLE_SHA256, NEW,
                         SENDER, Parser, Rejected, parse_record, read_file,
                         require, sha, verify_image, verify_package, write_extent)


def _directory(path):
    require(not str(path).startswith(("\\\\", "//")), "Use a private local folder.")
    path = path.absolute()
    require(".." not in path.parts and not path.is_relative_to(ROOT)
            and not path.resolve().is_relative_to(ROOT), "Keep backups outside Studio.")
    for p in (path, *path.parents):
        try:
            info = p.lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT, "Use a local folder without links.")
    return path


def _save(path, data):
    # A short write must never leave a torn completion marker. Publish once,
    # without replacing a file that appeared while the device rebooted.
    fd, staged = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            require(f.write(data) == len(data), "Short file write.")
            f.flush()
            os.fsync(f.fileno())
        require(read_file(Path(staged), len(data), "staging file") == data, "Staging readback mismatch.")
        if os.name == "nt":
            os.rename(staged, path)  # Windows fails when the destination exists
        else:
            os.link(staged, path)
    finally:
        Path(staged).unlink(missing_ok=True)
    require(read_file(path, len(data), "transaction file") == data, "Disk readback mismatch.")


def _identity(record):
    serial = record.get("serial")
    require(isinstance(serial, str) and re.fullmatch("[0-9A-F]{8}", serial), "Invalid serial.")
    for key in ("silicon", "eeprom"):
        value = record.get(key)
        require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Invalid binding.")
    return {key: record[key] for key in ("serial", "silicon", "eeprom")}


def _matched(state, image):
    require(state.get("stored") == state.get("running") == image.runtime,
            "Expected matching stored and running application digests.")


def _receipt(binding, snapshot, nonce):
    require(isinstance(nonce, str) and re.fullmatch("[0-9a-f]{32}", nonce), "Invalid transaction ID.")
    fields = dict(schema="r2-service-1", nonce=nonce, **binding, snapshot=sha(snapshot),
                  length=FLASH, partition=TABLE_SHA256, source=SENDER._asdict(), target=NEW._asdict())
    return (json.dumps(fields, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _check_snapshot(snapshot, rollback):
    require(len(snapshot) == FLASH and sha(snapshot[TABLE:TABLE + TABLE_LENGTH]) == TABLE_SHA256,
            "Backup size or partition mismatch.")
    verify_image(rollback, SENDER)
    extent = write_extent(SENDER, NEW)
    require(snapshot[SLOT:SLOT + extent] == rollback.ljust(extent, b"\xff"),
            "Backup differs from rollback or contains data after the application.")


def _check_chip(chip, image):
    require(sha(chip.read(TABLE, TABLE_LENGTH)) == TABLE_SHA256, "Unexpected partition table.")
    extent = write_extent(SENDER, NEW)
    data = chip.read(SLOT, extent)
    verify_image(data[:image.length], image)
    require(len(data) == extent and data[image.length:] == b"\xff" * (extent - image.length),
            "Unexpected data after the application in the affected sectors.")


def _load(folder, firmware_zip, pin, *, restoring):
    require(isinstance(pin, str) and re.fullmatch("[0-9a-fA-F]{64}", pin), "Invalid receipt pin.")
    receipt = read_file(folder / "receipt.json", 4096, "receipt")
    require(sha(receipt) == pin.lower(), "Wrong receipt SHA-256.")
    fields = parse_record(receipt)
    binding = _identity(fields)
    snapshot = read_file(folder / "before.bin", FLASH, "backup")
    rollback = read_file(folder / "rollback.application.bin", SENDER.length, "rollback")
    _check_snapshot(snapshot, rollback)
    require(receipt == _receipt(binding, snapshot, fields.get("nonce")), "Inconsistent recovery files.")
    target = verify_package(firmware_zip)
    verify_image(target, NEW)
    found = set()
    for name in ("begun", "installed", "restored"):
        marker = folder / (name + ".json")
        try:
            marker.lstat()
        except FileNotFoundError:
            continue
        require(read_file(marker, 4096, "transaction marker") == receipt, "Invalid transaction marker.")
        found.add(name)
    require("begun" in found if restoring else not found, "Wrong transaction phase.")
    return binding, receipt, rollback, target, "restored" in found


def prepare(device, directory, firmware_zip):
    folder = _directory(directory)
    verify_image(verify_package(firmware_zip), NEW)
    folder.mkdir(mode=0o700)
    state = device.inspect()
    _matched(state, SENDER)
    binding = _identity(state)
    with device.chip(binding) as chip:
        snapshot = chip.snapshot()
        rollback = snapshot[SLOT:SLOT + SENDER.length]
        _check_snapshot(snapshot, rollback)
        _check_chip(chip, SENDER)
    _save(folder / "before.bin", snapshot)
    _save(folder / "rollback.application.bin", rollback)
    device.verify(binding, SENDER)
    receipt = _receipt(binding, snapshot, secrets.token_hex(16))
    _save(folder / "receipt.json", receipt)
    pin = sha(receipt)
    _load(folder, firmware_zip, pin, restoring=False)
    return pin


def install(device, directory, firmware_zip, receipt_sha256):
    folder = _directory(directory)
    binding, receipt, _, image, _ = _load(folder, firmware_zip, receipt_sha256, restoring=False)
    state = device.inspect()
    require(_identity(state) == binding, "Device differs from backup.")
    _matched(state, SENDER)
    begun = False
    try:
        with device.chip(binding) as chip:
            _check_chip(chip, SENDER)
            _load(folder, firmware_zip, receipt_sha256, restoring=False)
            _save(folder / "begun.json", receipt)
            begun = True
            chip.write_application(image)
            _check_chip(chip, NEW)
        device.stamp(binding, SENDER, NEW)
        device.verify(binding, NEW)
        _save(folder / "installed.json", receipt)
    except (Exception, KeyboardInterrupt) as failure:
        if not begun:
            raise
        try:
            restore(device, folder, firmware_zip, receipt_sha256)
        except (Exception, KeyboardInterrupt) as recovery:
            raise Rejected("Install failed. Rollback unverified. Stop and preserve the backup.") from recovery
        raise Rejected("Install failed. Original application restored and verified.") from failure


def restore(device, directory, firmware_zip, receipt_sha256):
    folder = _directory(directory)
    binding, receipt, original, _, done = _load(folder, firmware_zip, receipt_sha256, restoring=True)
    state = device.inspect()
    require(_identity(state) == binding, "Device differs from backup.")
    known = {profile.runtime: profile for profile in (SENDER, NEW)}
    stored, running = known.get(state.get("stored")), known.get(state.get("running"))
    require(stored and running, "Unknown recovery state.")
    if done:
        _matched(state, SENDER)
    with device.chip(binding) as chip:
        _check_chip(chip, running)
        if running == NEW:
            _load(folder, firmware_zip, receipt_sha256, restoring=True)
            chip.write_application(original)
            _check_chip(chip, SENDER)
    if stored == NEW:
        device.stamp(binding, NEW, SENDER)
    device.verify(binding, SENDER)
    if not done:
        _save(folder / "restored.json", receipt)


@contextlib.contextmanager
def _owner(port):
    # USB ownership alone lapses on every reset. Hold a process-scoped Windows
    # handle across all transitions, including automatic rollback.
    require(os.name == "nt", "This helper supports Windows only.")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    handle = create(None, False, "Local\\Studio-R2-" + port)
    error = ctypes.get_last_error()
    require(handle, "Cannot reserve USB port.")
    try:
        require(error == 0, "Another service operation is in progress.")
        yield
    finally:
        close(handle)


def main(argv=None):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("inspect", "prepare", "install", "restore"))
    parser.add_argument("--port", required=True, help="Local Windows COM port")
    parser.add_argument("--serial", required=True, help="Eight hexadecimal EEPROM digits")
    parser.add_argument("--transaction-dir", type=Path, help="Private folder. Must be new for prepare")
    parser.add_argument("--firmware-zip", type=Path, help="Pinned 3c2ec00 review ZIP")
    parser.add_argument("--expected-receipt-sha256", help="Independent pin from prepare")
    parser.add_argument("--confirm", help="SERIAL:1105919:3c2ec00 for install, SERIAL:restore:1105919 for restore")
    args = parser.parse_args(argv)
    op = args.operation
    try:
        from r2_device import Device
        device = Device(args.port, args.serial)
        folder, package = args.transaction_dir, args.firmware_zip
        pin, confirm = args.expected_receipt_sha256, args.confirm
        if op == "inspect":
            require(folder is package is None, "Inspection needs only port and serial.")
        else:
            require(folder and package, "Supply the transaction folder and firmware ZIP.")
        if op in ("install", "restore"):
            suffix = ":1105919:3c2ec00" if op == "install" else ":restore:1105919"
            require(pin and confirm == device.serial + suffix, "Supply the receipt pin and exact confirmation.")
        else:
            require(pin is confirm is None, "Unexpected write options.")
        with _owner(device.port):
            result = dict(operation=op, ok=True)
            if op == "inspect":
                state = device.inspect()
                profile = SENDER if state["running"] == SENDER.runtime else NEW
                _matched(state, profile)
                result.update(revision=profile.revision, standby=True)
            elif op == "prepare":
                result["receipt_sha256"] = prepare(device, folder, package)
            elif op == "install":
                install(device, folder, package, pin)
            else:
                restore(device, folder, package, pin)
        print(json.dumps(result), flush=True)
        return 0
    except (Exception, KeyboardInterrupt) as failure:
        message = str(failure) if isinstance(failure, Rejected) else "Service stopped. Check power, USB, dependencies and storage."
        print(json.dumps(dict(operation=op, ok=False, message=message)), file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
