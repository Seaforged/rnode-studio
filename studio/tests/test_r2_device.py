"""Fabricated devices only. No hardware dependencies, serial enumeration or network."""
import contextlib
import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import r2_device as d
finally:
    sys.path.pop(0)
r = d.r


def fake_image(tag):
    header = bytearray(24)
    header[0], header[12], header[23] = 0xe9, 9, 1
    data = bytes(header) + tag.encode() * 256
    data += hashlib.sha256(data).digest()
    return data, r.Image(r.sha(tag.encode())[:40], len(data), r.sha(data), data[-32:].hex())


class Wire:
    def __init__(self):
        self.commands = []
        self.opens = self.flushes = 0

    def open(self):
        assert not self.dtr and not self.rts
        self.opens += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.opens -= 1

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.commands.append(data)
        return len(data)

    def flush(self):
        self.flushes += 1


@pytest.fixture
def device(monkeypatch):
    serial = hashlib.sha256(b"fixture EEPROM identifier").digest()[:4]
    mac = hashlib.sha256(b"fixture USB identity").digest()[:6]
    eeprom = bytes(3) + serial + bytes(193)
    app, new = fake_image("next")
    old, sender = fake_image("previous")
    monkeypatch.setattr(r, "SENDER", sender)
    monkeypatch.setattr(r, "NEW", new)
    wire = Wire()
    port = SimpleNamespace(device="COM999", vid=0x303a, pid=0x1001, serial_number=mac.hex(":").upper())
    binding = dict(serial=serial.hex().upper(), silicon=r.sha(mac.hex(":").encode()), eeprom=r.sha(eeprom))
    f = SimpleNamespace(board=d.Device(port.device, serial.hex()), wire=wire, serial=serial, mac=mac, port=port,
                        binding=binding, stored=sender.runtime, running=sender.runtime, replies={}, queries=[],
                        old=old, app=app, tick=0)
    monkeypatch.setattr(d, "_serial", lambda: (lambda *a, **kw: wire, lambda: [port]))
    monkeypatch.setattr(d, "_commands", lambda: pytest.fail("Unexpected loader access"))
    monkeypatch.setattr(d, "time", SimpleNamespace(sleep=lambda _: None))
    responses = {8: b"F", 0x48: b"\x80", 0x47: b"?", 0x50: b"\1\x56", 0x51: eeprom, 6: b"\0",
                 0x6d: bytes(256), 0x66: bytes(1024)}

    def ask(handle, op, arg=0):
        assert handle is wire and handle.opens == 1
        f.queries.append((op, arg))
        if op in f.replies:
            return f.replies[op]
        if op == 0x60:
            return bytes([arg]) + bytes.fromhex(f.stored if arg == 1 else f.running)
        if op == 0x77:
            assert f.stored == f.running and arg[5:9] and arg[9:] == serial
            return arg.ljust(117 if arg[:4] == b"BGS1" else 71, b"\0")
        if op == 0x76:
            if arg == 6:
                return b"RID\1" + serial + r.sha(mac)[:4].upper().encode()
            if arg == 2:
                return b"SKY\1" + bytes(8)
            f.tick += 1
            return b"GPS\1\1" + bytes(26) + bytes([f.tick])
        return responses[op]

    monkeypatch.setattr(d, "_ask", ask)
    return f


def test_inspect_no_flash_no_location(device):
    f = device
    info = f.board.inspect()
    assert info == dict(f.binding, stored=f.stored, running=f.running)
    assert not any(op == 0x76 for op, _ in f.queries)
    assert not f.wire.commands and not f.wire.opens


@pytest.mark.parametrize("fault", ["vid", "pid", "duplicate", "missing", "no_serial", "usb_change"])
def test_usb_binding_before_mutation(device, monkeypatch, fault):
    f = device
    if fault == "vid":
        f.port.vid = None
    if fault == "pid":
        f.port.pid = None
    if fault == "no_serial":
        f.port.serial_number = None
    if fault == "usb_change":
        f.port.serial_number = f.mac[::-1].hex(":")
    if fault in ("duplicate", "missing"):
        ports = [f.port, f.port] if fault == "duplicate" else []
        monkeypatch.setattr(d, "_serial", lambda: (None, lambda: ports))
    with pytest.raises(r.Rejected):
        with f.board.chip(f.binding):
            pytest.fail("Device reached loader")
    with pytest.raises(r.Rejected):
        f.board.stamp(f.binding, r.SENDER, r.NEW)
    assert not f.wire.commands and not f.wire.opens


def test_bad_arguments_before_open(device):
    with pytest.raises(r.Rejected):
        d.Device("COM9:extra", device.board.serial)
    with pytest.raises(r.Rejected):
        d.Device(device.port.device, device.board.serial + ":")


def test_changed_pair_between_checks(device, monkeypatch):
    f = device
    f.running = r.NEW.runtime
    normal = d._ask

    def ask(wire, op, arg=0):
        reply = normal(wire, op, arg)
        if op == 0x60 and arg == 2:
            f.stored = f.running
        return reply

    monkeypatch.setattr(d, "_ask", ask)
    with pytest.raises(r.Rejected):
        f.board.stamp(f.binding, r.SENDER, r.NEW)
    assert not f.wire.commands


def test_unknown_running_image(device):
    device.running = r.sha(b"unknown image")
    with pytest.raises(r.Rejected):
        device.board.inspect()
    assert not device.wire.commands


def test_new_name_and_both_statuses(device):
    f = device
    f.stored = f.running = r.NEW.runtime
    f.board.inspect()
    assert (0x76, 6) in f.queries
    assert [arg[:4] for op, arg in f.queries if op == 0x77] == [b"BGS1", b"BRL1"]
    for suffix in (b"zzzz", b"123", b"00000"):
        f.replies[0x76] = b"RID\1" + f.serial + suffix
        with pytest.raises(r.Rejected):
            f.board.inspect()
    f.replies[0x76] = b"RID\1" + f.serial[::-1] + b"ABCD"
    with pytest.raises(r.Rejected):
        f.board.inspect()


@pytest.mark.parametrize("op,bad", [(8,b""), (0x47,b"!"), (0x48,b"\0"), (0x50,b"\1\1"),
                                    (0x51,bytes(200)), (6,b"\1"), (0x6d,b"\1"+bytes(255)),
                                    (0x6d,bytes(74)), (0x60,bytes(33)), (0x77,bytes(117))])
def test_bad_profile(device, op, bad):
    device.replies[op] = bad
    with pytest.raises(r.Rejected):
        device.board.inspect()
    assert not device.wire.opens and not device.wire.commands


@pytest.mark.parametrize("marker", [b"BGS1", b"BRL1"])
def test_status_activity_and_counter_rules(device, monkeypatch, marker):
    f = device
    f.running = f.stored = r.NEW.runtime
    normal = d._ask
    field = 14

    def ask(wire, op, arg=0):
        reply = bytearray(normal(wire, op, arg))
        if op == 0x77 and arg[:4] == marker:
            reply[field] = 1
        return bytes(reply)
    monkeypatch.setattr(d, "_ask", ask)
    with pytest.raises(r.Rejected):
        f.board.inspect()
    field = 19
    f.board.inspect()
    with pytest.raises(r.Rejected):
        f.board.verify(f.binding, r.NEW)


def test_stamp_mismatch_only_once_then_reopen(device):
    f = device
    f.running = r.NEW.runtime
    f.board.stamp(f.binding, r.SENDER, r.NEW)
    assert f.wire.flushes == 1 and len(f.wire.commands) == 1
    assert f.wire.commands[0][:2] == b"\xc0\x58"
    assert all(op not in (0x77, 0x76) for op, arg in f.queries)
    f.stored = f.running
    f.board.stamp(f.binding, r.NEW, r.NEW)
    assert len(f.wire.commands) == 1
    f.queries.clear()
    f.board.verify(f.binding, r.NEW)
    assert f.queries.count((8, 0x73)) == 2 and f.tick == 2
    assert not f.wire.opens


def test_stamp_rejects_drift(device):
    f = device
    for binding in [f.binding, dict(f.binding, eeprom=r.sha(b"other")),
                    dict(f.binding, serial=""), dict(f.binding, silicon=r.sha(b"other silicon"))]:
        with pytest.raises(r.Rejected):
            f.board.stamp(binding, r.SENDER, r.NEW)
    assert not f.wire.commands


def test_gps_stopped(device):
    device.replies[0x76] = b"GPS\1\1" + bytes(27)
    with pytest.raises(r.Rejected):
        device.board.verify(device.binding, r.SENDER)


@pytest.fixture
def loader(device, monkeypatch):
    f = device
    monkeypatch.setattr(r, "FLASH", 2 * r.SLOT)
    table = bytes(r.TABLE_LENGTH)
    monkeypatch.setattr(r, "TABLE_SHA256", r.sha(table))
    f.raw = bytearray(r.FLASH)
    f.raw[r.SLOT:r.SLOT+len(f.old)] = f.old
    f.esp = Mock(CHIP_NAME="ESP32-S3", secure_download_mode=False)
    f.esp.read_mac.return_value = f.mac
    f.esp.get_chip_features.return_value = ["Embedded PSRAM 2MB (fixture)"]
    f.esp.get_secure_boot_enabled.return_value = 0
    f.esp.get_flash_encryption_enabled.return_value = False
    f.esp.get_baud.return_value = 921600
    f.esp.flash_md5sum.return_value = hashlib.md5(f.raw, usedforsecurity=False).hexdigest()
    f.cmd = Mock()
    f.cmd.detect_chip.side_effect = lambda port: contextlib.nullcontext(f.esp)
    f.cmd.run_stub.return_value = f.esp
    f.cmd.detect_flash_size.return_value = "16MB"

    def read(esp, address, size, no_progress):
        assert esp is f.esp and no_progress
        return bytes(f.raw[address:address + size])

    def write(esp, sections, compress):
        assert esp is f.esp and compress
        [(offset, image)] = sections
        assert offset == r.SLOT
        f.raw[offset:offset+len(image)] = image

    f.cmd.read_flash.side_effect = read
    f.cmd.write_flash.side_effect = write
    monkeypatch.setattr(d, "_commands", lambda: f.cmd)
    return f


def test_application_write(loader):
    f = loader
    with f.board.chip(f.binding) as chip:
        assert chip.snapshot() == bytes(f.raw)
        with pytest.raises(r.Rejected):
            chip.write_application(f.app[:-1])
        chip.write_application(f.app)
        assert chip.read(r.SLOT, len(f.app)) == f.app
        with pytest.raises(r.Rejected):
            chip.write_application(f.old)
    with pytest.raises(r.Rejected):
        chip.read(0, 1)
    f.cmd.write_flash.assert_called_once_with(f.esp, [(r.SLOT, f.app.ljust(4096, b"\xff"))], compress=True)
    f.cmd.reset_chip.assert_called_once_with(f.esp)


@pytest.mark.parametrize("change", ["table", "silicon"])
def test_change_after_snapshot_before_write(loader, change):
    f = loader
    with f.board.chip(f.binding) as chip:
        chip.snapshot()
        if change == "table":
            f.raw[r.TABLE] ^= 1
        else:
            f.esp.read_mac.return_value = f.mac[::-1]
        with pytest.raises(r.Rejected):
            chip.write_application(f.app)
    f.cmd.write_flash.assert_not_called()


def test_write_interrupted_not_repeated(loader):
    f = loader
    f.cmd.write_flash.side_effect = OSError("mock cable failure")
    with f.board.chip(f.binding) as chip:
        with pytest.raises(OSError):
            chip.write_application(f.app)
        with pytest.raises(r.Rejected):
            chip.write_application(f.app)
    f.cmd.write_flash.assert_called_once()
    f.cmd.reset_chip.assert_called_once()


@pytest.mark.parametrize("fault", ["none", "readback", "reset", "interrupt"])
def test_loader_releases_before_recovery_delay(loader, monkeypatch, fault):
    f = loader
    order = []

    @contextlib.contextmanager
    def detect(port):
        try:
            yield f.esp
        finally:
            order.append("close")

    def reset(esp):
        order.append("reset")
        if fault == "reset":
            raise OSError("mock reset error")

    f.cmd.detect_chip.side_effect = detect
    f.cmd.reset_chip.side_effect = reset
    monkeypatch.setattr(d.time, "sleep", order.append)
    expected = {"readback": r.Rejected, "reset": OSError, "interrupt": KeyboardInterrupt}
    with pytest.raises(expected[fault]) if fault in expected else contextlib.nullcontext():
        with f.board.chip(f.binding) as chip:
            if fault == "interrupt":
                raise KeyboardInterrupt
            if fault == "readback":
                f.cmd.write_flash.side_effect = None
            chip.write_application(f.app)
    assert order == ["reset", "close", 5]


def test_rollback_and_reverse_stamp(loader):
    f = loader
    f.raw[r.SLOT:r.SLOT+len(f.app)] = f.app
    with f.board.chip(f.binding) as chip:
        chip.write_application(f.old)
    f.cmd.write_flash.assert_called_once_with(f.esp, [(r.SLOT, f.old.ljust(4096, b"\xff"))], compress=True)
    f.stored = r.NEW.runtime
    f.board.stamp(f.binding, r.NEW, r.SENDER)
    assert f.wire.flushes == 1
    f.stored = r.SENDER.runtime
    f.board.verify(f.binding, r.SENDER)


def test_rollback_covers_additional_sector(loader, monkeypatch):
    f = loader
    monkeypatch.setattr(r, "NEW", r.NEW._replace(length=4097))
    f.raw[r.SLOT+4096:r.SLOT+8193] = b"x"*4097
    with f.board.chip(f.binding) as chip:
        chip.write_application(f.old)
    assert f.raw[r.SLOT:r.SLOT+8192] == f.old.ljust(8192, b"\xff")
    assert f.raw[r.SLOT+8192] == ord("x")


@pytest.mark.parametrize("failure", ["r8","secure","crypt","chip","download","baud","size","silicon","table"])
def test_wrong_loader_before_yield(loader, failure):
    f = loader
    if failure == "r8": f.esp.get_chip_features.return_value = ["Embedded PSRAM 8MB"]
    if failure == "secure": f.esp.get_secure_boot_enabled.return_value = 1
    if failure == "crypt": f.esp.get_flash_encryption_enabled.return_value = True
    if failure == "chip": f.esp.CHIP_NAME = "ESP32"
    if failure == "download": f.esp.secure_download_mode = True
    if failure == "baud": f.esp.get_baud.return_value = 115200
    if failure == "size": f.cmd.detect_flash_size.return_value = "8MB"
    if failure == "silicon": f.esp.read_mac.return_value = f.mac[::-1]
    if failure == "table": f.raw[r.TABLE] ^= 1
    with pytest.raises(r.Rejected):
        with f.board.chip(f.binding):
            pytest.fail("wrong loader was accepted")
    f.cmd.write_flash.assert_not_called()
    f.cmd.reset_chip.assert_called_once()


@pytest.mark.parametrize("failure", ["table","silicon","md5","short","readback"])
def test_failed_transition(loader, failure):
    f = loader
    with pytest.raises(r.Rejected):
        with f.board.chip(f.binding) as chip:
            if failure == "table": f.raw[r.TABLE] ^= 1
            if failure == "silicon": f.esp.read_mac.return_value = f.mac[::-1]
            if failure == "md5": f.esp.flash_md5sum.return_value = ""
            if failure == "short": f.cmd.read_flash.side_effect = lambda *a, **kw: b""
            if failure == "readback": f.cmd.write_flash.side_effect = None
            chip.snapshot()
            chip.write_application(f.app)
    assert f.cmd.write_flash.call_count == int(failure=="readback")
    f.cmd.reset_chip.assert_called_once()


def test_frame_escape_and_unsolicited():
    wire = Wire()
    reply = iter(b"\xc0\x23\x01\xc0\xc0\x60\xdb\xdc\xdb\xdd\xc0")
    wire.read = lambda count: bytes([next(reply)])
    assert d._ask(wire, 0x60, b"\xdb\xc0") == b"\xc0\xdb"
    assert wire.commands == [b"\xc0\x60\xdb\xdd\xdb\xdc\xc0"]


def test_short_command_no_retry():
    wire = Wire()
    wire.write = Mock(return_value=1)
    with pytest.raises(r.Rejected):
        d._ask(wire, 6, 255)
    wire.write.assert_called_once()


@pytest.mark.parametrize("data", [b"\xc0\x60\xdb\xda", b"\xc0\x60\xdb\xc0", b"\xc0\x60"+bytes(1025),
                                  b"\xc0\x09\xc0", b""])
def test_malformed_frame(data):
    wire = Wire()
    reply = iter(data)
    wire.read = lambda count: bytes([next(reply, 0)])
    with pytest.raises(r.Rejected):
        d._ask(wire, 0x60)
