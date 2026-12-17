"""Synthetic R2 transaction tests. No USB, device files, RF, Reticulum or real images."""
import contextlib
import hashlib
import json
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    with patch.dict(sys.modules, {"serial": None, "esptool": None}):
        import r2_recovery as r
        import r2_service as s
finally:
    sys.path.pop(0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def image(tag, size, profile):
    header = bytearray(24)
    header[0:2] = b"\xe9\x01"
    header[12] = 9
    header[23] = 1
    data = bytes(header) + bytes(4) + size.to_bytes(4, "little") + bytes([tag]) * size + bytes(15) + b"\xef"
    data += hashlib.sha256(data).digest()
    return data, profile._replace(length=len(data), sha256=digest(data), runtime=data[-32:].hex())


OLD, OLD_INFO = image(1, 1024, s.SENDER)
NEW, NEW_INFO = image(2, 2048, s.NEW)
PARTS = b"T" * 3072
IDENTITY = dict(serial="00000005", silicon=digest(b"synthetic silicon"), eeprom=digest(bytes(200)))


class FakeDevice:
    """The flash bytes, running digest and stored digest can fail independently."""

    def __init__(self, root):
        self.folder = root / "transaction"
        self.zip = root / "fake.zip"
        self.zip.write_bytes(b"synthetic package")
        self.flash = bytearray(b"\xff") * 16_777_216
        self.flash[0x8000:0x8000 + len(PARTS)] = PARTS
        self.flash[0x10000:0x10000 + len(OLD)] = OLD
        self.flash[-1] = 123  # sentinel beyond the application and partition table
        self.identity = IDENTITY.copy()
        self.silicon = self.identity["silicon"]
        self.running = self.stored = OLD_INFO.runtime
        self.in_loader = False
        self.writes, self.stamps, self.verified = [], [], []
        self.failures = {}

    def point(self, event):
        exc = self.failures.pop(event, None)
        if exc is not None:
            raise exc

    def inspect(self):
        assert not self.in_loader
        return dict(self.identity, stored=self.stored, running=self.running)

    def bound(self, binding):
        if binding != self.identity or self.silicon != binding["silicon"]:
            raise s.Rejected("Wrong binding")

    @contextlib.contextmanager
    def chip(self, binding):
        self.bound(binding)
        assert not self.in_loader
        self.in_loader = True
        try:
            yield self
        finally:
            self.in_loader = False

    def snapshot(self):
        assert self.in_loader
        self.point("snapshot")
        return bytes(self.flash)

    def read(self, address, length):
        assert self.in_loader and 0 <= address < address + length <= len(self.flash)
        return bytes(self.flash[address:address + length])

    def write_application(self, data):
        assert self.in_loader and data in (NEW, OLD)
        receipt = (self.folder / "receipt.json").read_bytes()
        assert (self.folder / "begun.json").read_bytes() == receipt
        assert digest(receipt) == self.pin
        self.point("before_write")
        self.writes.append(data)
        self.flash[0x10000:0x11000] = data.ljust(4096, b"\xff")
        self.running = data[-32:].hex()
        self.point("after_write")

    def stamp(self, binding, source, target):
        self.bound(binding)
        assert not self.in_loader and source != target
        assert (source.runtime, target.runtime) == (self.stored, self.running)
        self.point("before_stamp")
        self.stamps.append(target)
        self.stored = target.runtime
        self.point("after_stamp")

    def verify(self, binding, target):
        self.bound(binding)
        assert not self.in_loader
        if target == NEW_INFO:
            self.point("verify")
        if self.stored != target.runtime or self.running != target.runtime:
            raise s.Rejected("Digest mismatch")
        self.verified.append(target)

    def prepare(self):
        self.pin = s.prepare(self, self.folder, self.zip)
        return self

    def install(self):
        s.install(self, self.folder, self.zip, self.pin)

    def restore(self):
        s.restore(self, self.folder, self.zip, self.pin)

    def assert_old(self):
        assert self.running == self.stored == OLD_INFO.runtime
        assert self.flash[0x10000:0x10000+len(OLD)] == OLD
        assert self.flash[0x8000:0x8000+len(PARTS)] == PARTS and self.flash[-1] == 123
        assert self.verified[-1] == OLD_INFO
        assert (self.folder / "restored.json").is_file()


@pytest.fixture
def device(monkeypatch):
    def package(path):
        if path.read_bytes() != b"synthetic package":
            raise s.Rejected("Wrong package")
        return NEW

    for module in (r, s):
        monkeypatch.setattr(module, "TABLE_SHA256", digest(PARTS))
        monkeypatch.setattr(module, "NEW", NEW_INFO)
    monkeypatch.setattr(s, "SENDER", OLD_INFO)
    monkeypatch.setattr(s, "verify_package", package)
    with tempfile.TemporaryDirectory() as root:
        yield FakeDevice(Path(root))


def test_complete_transaction_and_verified_restore(device):
    assert (s.FLASH, s.SLOT, s.TABLE, s.TABLE_LENGTH) == (16_777_216, 0x10000, 0x8000, 3072)
    d = device.prepare()
    assert {f.name for f in d.folder.iterdir()} == {"before.bin", "rollback.application.bin", "receipt.json"}
    assert (d.folder / "before.bin").read_bytes() == d.flash
    assert (d.folder / "rollback.application.bin").read_bytes() == OLD
    receipt = (d.folder / "receipt.json").read_bytes()
    assert digest(receipt) == d.pin
    assert json.loads(receipt)
    assert not d.writes and not d.stamps
    with pytest.raises((s.Rejected, FileExistsError)):
        d.prepare()
    d.install()
    assert d.writes == [NEW] and d.stamps == [NEW_INFO] and d.verified[-1] == NEW_INFO
    assert d.running == d.stored == NEW_INFO.runtime
    assert (d.folder / "installed.json").read_bytes() == receipt
    with pytest.raises((s.Rejected, FileExistsError)):
        d.install()
    d.restore()
    d.restore()
    d.assert_old()
    assert d.writes == [NEW, OLD] and d.stamps == [NEW_INFO, OLD_INFO]
    with pytest.raises((s.Rejected, FileExistsError)):
        d.install()
    assert d.writes == [NEW, OLD]


def test_private_directory_rules(tmp_path, monkeypatch):
    # Check the path guard in isolation. Never create a backup in Studio.
    assert s._directory(tmp_path / "unused") == tmp_path / "unused"
    for unsafe in (s.ROOT, s.ROOT / "private", tmp_path / ".." / "outside",
                   Path(r"\\invalid\share\transaction"), Path(__file__)):
        with pytest.raises(s.Rejected):
            s._directory(unsafe)
    parent = tmp_path / "redirect"
    parent.mkdir()
    original = Path.lstat

    def reparse(path):
        if path == parent:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return original(path)

    monkeypatch.setattr(Path, "lstat", reparse)
    with pytest.raises(s.Rejected):
        s._directory(parent / "unused")


def test_receipt_bound_to_one_capture_even_if_flash_unchanged(device):
    d = device.prepare()
    previous = d.pin
    d.folder = d.folder.with_name("next-transaction")
    d.prepare()
    assert d.pin != previous
    with pytest.raises(s.Rejected):
        s.install(d, d.folder, d.zip, previous)
    assert not d.writes and not d.stamps


@pytest.mark.parametrize("problem", ["wrong_chip", "unknown_stored", "wrong_running", "table", "prior",
                                    "short_dump", "package", "read_interrupted"])
def test_prepare_rejects_invalid_evidence(device, problem, monkeypatch):
    d = device
    if problem == "wrong_chip":
        d.silicon = digest(b"another chip")
    elif problem == "unknown_stored":
        d.stored = "d" * 64
    elif problem == "wrong_running":
        d.running = NEW_INFO.runtime
    elif problem == "table":
        d.flash[0x8001] ^= 1
    elif problem == "prior":
        d.flash[0x10030] ^= 1
    elif problem == "short_dump":
        monkeypatch.setattr(d, "snapshot", lambda: bytes(200))
    elif problem == "package":
        d.zip.write_bytes(b"other")
    else:
        d.failures["snapshot"] = OSError("interrupted")
    with pytest.raises((s.Rejected, OSError)):
        d.prepare()
    assert not d.writes and not d.stamps
    assert not (d.folder / "receipt.json").exists() and not (d.folder / "begun.json").exists()


def test_disk_sync_failure_cannot_authorize_install(device, monkeypatch):
    def full(_fd):
        raise OSError("synthetic storage full")

    with monkeypatch.context() as m:
        m.setattr("os.fsync", full)
        with pytest.raises((s.Rejected, OSError)):
            device.prepare()
    assert not (device.folder / "receipt.json").exists() and not device.writes


@pytest.mark.parametrize("problem", ["serial", "silicon", "eeprom", "loader_swap", "stored", "table",
                                    "prior", "package", "receipt", "wrong_pin", "rollback", "snapshot"])
def test_changed_since_prepare_never_writes(device, problem):
    d = device.prepare()
    if problem in d.identity:
        d.identity[problem] = "00000004" if problem == "serial" else digest(b"unrelated")
        d.silicon = d.identity["silicon"]
    elif problem == "loader_swap":
        d.silicon = digest(b"different chip on same port")
    elif problem == "stored":
        d.stored = NEW_INFO.runtime
    elif problem == "table":
        d.flash[0x8000] ^= 1
    elif problem == "prior":
        d.flash[0x10030] ^= 1
    elif problem == "package":
        d.zip.write_bytes(b"replaced")
    elif problem == "receipt":
        (d.folder / "receipt.json").write_bytes(b"{}")
    elif problem == "wrong_pin":
        d.pin = "d" * 64
    elif problem == "rollback":
        (d.folder / "rollback.application.bin").write_bytes(b"!" + OLD[1:])
    else:
        with (d.folder / "before.bin").open("r+b") as f:
            f.seek(-1, 2)
            f.write(b"!")
    with pytest.raises(s.Rejected):
        d.install()
    assert not d.writes and not d.stamps and not (d.folder / "installed.json").exists()


@pytest.mark.parametrize("stage", ["prepare", "install", "restored"])
def test_unexpected_data_beyond_application_refused(device, stage):
    if stage != "prepare":
        device.prepare()
    if stage == "restored":
        device.install()
        device.restore()
    previous = list(device.writes)
    device.flash[0x10fff] = 0
    with pytest.raises(s.Rejected):
        {"prepare": device.prepare, "install": device.install, "restored": device.restore}[stage]()
    assert device.writes == previous


def test_receipt_without_transaction_is_not_a_restore(device):
    d = device.prepare()
    with pytest.raises(s.Rejected):
        d.restore()
    assert not d.writes and not d.stamps and not (d.folder / "restored.json").exists()


def test_failed_begin_sync_never_starts_a_write(device, monkeypatch):
    d = device.prepare()

    def full(_fd):
        raise OSError("synthetic storage full")

    with monkeypatch.context() as m:
        m.setattr("os.fsync", full)
        with pytest.raises((s.Rejected, OSError)):
            d.install()
    assert not d.writes and not d.stamps and not (d.folder / "installed.json").exists()


def test_install_marker_sync_error_still_restores(device, monkeypatch):
    import os
    d = device.prepare()
    sync = os.fsync
    calls = []

    def intermittent(fd):
        calls.append(fd)
        if len(calls) == 2:
            raise OSError("lost marker")
        sync(fd)

    monkeypatch.setattr(os, "fsync", intermittent)
    with pytest.raises(s.Rejected, match="restored and verified"):
        d.install()
    d.assert_old()
    assert len(calls) == 3 and not (d.folder / "installed.json").exists()


def test_publish_never_replaces_existing_file(tmp_path):
    marker = tmp_path / "immutable.json"
    marker.write_bytes(b"first")
    with pytest.raises(FileExistsError):
        s._save(marker, b"second")
    assert list(tmp_path.iterdir()) == [marker] and marker.read_bytes() == b"first"


def test_cli_blocks_unconfirmed_writes_before_access(monkeypatch, capsys):
    def blocked(port):
        pytest.fail("Tried to open the port")

    monkeypatch.setattr(s, "_owner", blocked)
    args = ["--port", "COM77", "--serial", "00000005",
            "--transaction-dir", "private-name", "--firmware-zip", "private-file",
            "--expected-receipt-sha256", "f"*64]
    for operation, value in (("install", "00000004:1105919:3c2ec00"),
                             ("restore", "00000005:1105919:3c2ec00")):
        assert s.main([operation, *args]) == 1
        assert s.main([operation, *args, "--confirm", value]) == 1
    out, err = capsys.readouterr()
    assert not out and "private-" not in err and "f"*64 not in err


def test_service_port_ownership_is_exclusive():
    if sys.platform != "win32":
        with pytest.raises(s.Rejected):
            with s._owner("COM9999"):
                pytest.fail("Expected Windows only")
        return
    with s._owner("COM9999"):
        with pytest.raises(s.Rejected, match="in progress"):
            with s._owner("COM9999"):
                pytest.fail("Expected conflict")
    with s._owner("COM9999"):
        pass


def test_torn_slot_with_stale_running_digest_never_stamped(device, monkeypatch):
    d = device.prepare()
    write = d.write_application

    def tear(data):
        write(data)
        d.flash[0x10030] ^= 1

    monkeypatch.setattr(d, "write_application", tear)
    with pytest.raises(s.Rejected):
        d.install()
    assert d.writes == [NEW] and not d.stamps
    assert not (d.folder / "installed.json").exists() and not (d.folder / "restored.json").exists()


def test_previous_success_marker_cannot_certify_changed_flash(device):
    d = device.prepare()
    d.install()
    d.restore()
    d.flash[0x10030] ^= 1
    with pytest.raises(s.Rejected):
        d.restore()
    assert d.writes == [NEW, OLD] and d.stamps == [NEW_INFO, OLD_INFO]


@pytest.mark.parametrize("event", ["before_write", "after_write", "before_stamp", "after_stamp", "verify"])
def test_interrupted_install_can_restore_known_images(device, event):
    d = device.prepare()
    d.failures[event] = SystemExit("power cut")
    with pytest.raises(SystemExit):
        d.install()
    assert (d.folder / "begun.json").exists() and not (d.folder / "installed.json").exists()
    assert d.writes == ([] if event == "before_write" else [NEW])
    with pytest.raises((s.Rejected, FileExistsError)):
        d.install()
    d.restore()
    d.assert_old()
    assert d.writes == ([] if event == "before_write" else [NEW, OLD])
    assert d.stamps == ([NEW_INFO, OLD_INFO] if event in ("after_stamp", "verify") else [])


@pytest.mark.parametrize("event", ["after_write", "before_stamp", "after_stamp", "verify"])
def test_failure_triggers_verified_restore_and_exits_as_failure(device, event):
    d = device.prepare()
    d.failures[event] = OSError("injected failure")
    with pytest.raises((s.Rejected, OSError)):
        d.install()
    d.assert_old()
    assert d.writes == [NEW, OLD] and not (d.folder / "installed.json").exists()


def test_keyboard_interrupt_during_install_restores(device):
    d = device.prepare()
    d.failures["before_stamp"] = KeyboardInterrupt()
    with pytest.raises(s.Rejected, match="restored and verified"):
        d.install()
    d.assert_old()
    assert d.writes == [NEW, OLD] and not d.stamps


def test_rollback_verification_failure_cannot_report_success(device, monkeypatch):
    d = device.prepare()
    d.failures["after_stamp"] = OSError("lost acknowledgement")

    def failed_reopen(binding, target):
        assert target == OLD_INFO
        raise OSError("reopen failed")

    monkeypatch.setattr(d, "verify", failed_reopen)
    with pytest.raises(s.Rejected, match="Rollback unverified"):
        d.install()
    assert d.writes == [NEW, OLD] and d.stamps == [NEW_INFO, OLD_INFO]
    assert not (d.folder / "restored.json").exists()


def test_interrupted_restore_resumes_stamp_only(device):
    d = device.prepare()
    d.install()
    d.failures["after_write"] = SystemExit("power cut")
    with pytest.raises(SystemExit):
        d.restore()
    assert d.stored == NEW_INFO.runtime and d.running == OLD_INFO.runtime
    assert not (d.folder / "restored.json").exists()
    d.restore()
    d.assert_old()
    assert d.writes == [NEW, OLD] and d.stamps == [NEW_INFO, OLD_INFO]


@pytest.mark.parametrize("problem", ["torn_app", "unknown_run", "unknown_stored", "marker", "rollback", "other_chip"])
def test_refuse_uncertain_restore(device, problem):
    d = device.prepare()
    d.install()
    if problem == "torn_app":
        d.flash[0x10030] ^= 1
    elif problem == "unknown_run":
        d.running = "a" * 64
    elif problem == "unknown_stored":
        d.stored = "a" * 64
    elif problem == "marker":
        (d.folder / "begun.json").write_bytes(b"{}")
    elif problem == "rollback":
        (d.folder / "rollback.application.bin").write_bytes(NEW)
    else:
        d.silicon = digest(b"replacement")
    with pytest.raises(s.Rejected):
        d.restore()
    assert d.writes == [NEW] and d.stamps == [NEW_INFO]
    assert not (d.folder / "restored.json").exists()
