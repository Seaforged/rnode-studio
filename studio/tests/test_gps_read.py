"""Synthetic USB tests. Never enumerate or open real hardware."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gps_read as reader

FIX = bytes.fromhex("475053 01 7f 09 01 00 00000019 0a0dc0db bfc01234 fffffc18 0064 6553f100 000a")
HEADER = bytes.fromhex("c3 c8 01 00000004 c0 db 00 00")
ROM = HEADER + hashlib.md5(HEADER, usedforsecurity=False).digest() + bytes(128) + b"\x73" + bytes(44)
TARGET = SimpleNamespace(device="COM11", vid=1, pid=2, serial_number="test-only")
COMMANDS = [bytes.fromhex(v) for v in ("c00873c0", "c04800c0", "c04700c0", "c05000c0", "c05100c0", "c07601c0")]


def packet(op, data):
    return b"\xc0" + bytes([op]) + data.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"


class Fake:
    def __init__(self, chunk=256):
        self.rx = bytearray()
        self.writes = []
        self.chunk = chunk
        self.closed = False
        self.opened = None
        self.replies = {op: packet(op, data) for op, data in (
            (8, b"F"), (0x48, b"\x80"), (0x47, b"?"), (0x50, b"\x01\x56"), (0x51, ROM), (0x76, FIX))}

    def __call__(self, **kwargs):
        self.opened = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    @property
    def in_waiting(self):
        return len(self.rx)

    def read(self, n):
        n = min(n, self.chunk)
        data = bytes(self.rx[:n])
        del self.rx[:n]
        return data

    def write(self, data):
        self.writes.append(data)
        self.rx.extend(self.replies[data[1]])
        return len(data)


def read(usb, ports=lambda: [TARGET]):
    return reader.read_fix("COM11", "00000004", usb, ports)


@pytest.mark.parametrize("chunk", [1, 2, 31, 256])
def test_exact_queries_and_escaped_replies(chunk):
    usb = Fake(chunk)
    usb.rx.extend(b"noise" + packet(0x27, b"\x02\x28"))
    for op in usb.replies:
        usb.replies[op] = packet(0x22, b"\xdb\xc0") + usb.replies[op] + packet(0x29, b"\x05")
    assert read(usb)[0] == FIX
    assert usb.opened == dict(port="COM11", baudrate=115200, timeout=.1, write_timeout=1)
    assert usb.closed and usb.writes == COMMANDS


@pytest.mark.parametrize("port,serial", [
    ("COM0", "00000004"), ("COM11 ", "00000004"), ("rfc2217://x", "00000004"),
    ("COM11", "4"), ("COM11", "00000000"), ("COM11", "FFFFFFFF"), ("COM11", "0000000z")])
def test_explicit_identity_required_before_enumeration(port, serial):
    with pytest.raises(reader.gps.Refused):
        reader.read_fix(port, serial, Fake(), lambda: pytest.fail("enumerated"))


@pytest.mark.parametrize("ports", [
    [], [TARGET, TARGET], [SimpleNamespace(device="COM1")],
    [SimpleNamespace(device="COM11", vid=None, pid=None, serial_number=None)],
    [SimpleNamespace(device="COM11", vid=1, pid=2, serial_number="00:00:00:00")],
    [SimpleNamespace(device="COM11", vid=1, pid=2, serial_number="")]])
def test_usb_identity_required_before_open(ports):
    usb = Fake()
    with pytest.raises(reader.gps.Refused, match="usb"):
        read(usb, lambda: ports)
    assert usb.opened is None


@pytest.mark.parametrize("first_same,requests", [(1, 0), (2, 5), (3, 6)])
def test_replug_aborts(first_same, requests):
    usb = Fake()
    other = SimpleNamespace(device="COM11", vid=1, pid=2, serial_number="changed")
    snapshots = iter([[TARGET]] * first_same + [[other]])
    with pytest.raises(reader.gps.Refused, match="usb_changed"):
        read(usb, lambda: next(snapshots))
    assert usb.closed and usb.writes == COMMANDS[:requests]


@pytest.mark.parametrize("op,bad", [
    (8, b"\x45"), (0x48, b"\x70"), (0x47, b"\x40"), (0x50, b"\x01\x55"), (0x51, ROM[:-1]),
    (0x51, bytes(200)), (0x51, ROM + b"x"), (0x76, FIX[:-1]), (0x76, FIX + b"x"),
    (0x76, FIX[:8] + bytes.fromhex("00001389") + FIX[12:]), (0x76, bytes(32))])
def test_reject_invalid_payload(op, bad):
    usb = Fake()
    usb.replies[op] = packet(op, bad)
    with pytest.raises(reader.gps.Refused):
        read(usb)
    assert usb.closed and usb.writes[-1][1] == op


@pytest.mark.parametrize("extra,error", [
    (packet(0x55, b"\xf8"), "reset"), (packet(0x62, b"private"), "pairing"),
    (packet(0x46, b"\x01"), "pairing"), (packet(0x70, b"\x02"), "pairing"),
    (packet(0x90, b"\x01"), "device_error"), (packet(0x51, ROM), "unexpected_frame"),
    (packet(0x76, FIX), "unexpected_frame"), (b"\xc0\x27\xdb\x02\xc0", "escape"),
    (b"\xc0\x27\xdb\xc0", "escape"), (packet(0x27, bytes(1025)), "oversize"),
    (packet(0x27, b"x") * 1100, "input_limit")])
@pytest.mark.parametrize("after", [0x51, 0x76])
def test_stop_on_untrusted_or_oversized_input(extra, error, after):
    usb = Fake(7)
    usb.replies[after] += extra
    with pytest.raises(reader.gps.Refused, match=error):
        read(usb)
    assert usb.closed and usb.writes[-1][1] == after


def test_pending_reply_before_detect():
    usb = Fake()
    usb.rx.extend(packet(8, b"F"))
    with pytest.raises(reader.gps.Refused, match="unexpected_frame"):
        read(usb)
    assert usb.closed and not usb.writes


def test_no_reply(monkeypatch):
    usb = Fake()
    usb.replies[8] = b""
    ticks = iter(range(10))
    monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(reader.gps.Refused, match="timeout"):
        read(usb)
    assert usb.closed and usb.writes == COMMANDS[:1]


def test_late_reply(monkeypatch):
    usb = Fake()
    ticks = iter([0, 0, 0, reader.TIMEOUT + .01])
    monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(reader.gps.Refused, match="timeout"):
        read(usb)
    assert usb.closed and usb.writes == COMMANDS[:1]


def test_short_write_and_close():
    usb = Fake()
    usb.write = lambda packet: len(packet) - 1
    with pytest.raises(reader.gps.Refused, match="write"):
        read(usb)
    assert usb.closed


@pytest.mark.parametrize("tail", [[], ["--serial", "00000004", "--port", "COM1"],
                                  ["--serial", "00000004", "--serial", "00000005"],
                                  ["--serial", "00000004", "--loop"]])
def test_missing_ambiguous_or_abbreviated_options(monkeypatch, capsys, tail):
    monkeypatch.setattr(reader, "read_fix", lambda *a: pytest.fail("read attempted"))
    monkeypatch.setattr(sys, "argv", ["gps_read.py", "--port", "COM11", *tail])
    assert reader.main() == 1
    out, err = capsys.readouterr()
    assert err == "" and json.loads(out)["ok"] is False and "00000004" not in out


def test_io_error_keeps_exception_private(monkeypatch, capsys):
    pytest.importorskip("serial")

    def failure(*args):
        raise OSError("should never be printed")

    monkeypatch.setattr(reader, "read_fix", failure)
    monkeypatch.setattr(sys, "argv", ["gps_read.py", "--port", "COM11", "--serial", "00000004"])
    assert reader.main() == 1
    out, err = capsys.readouterr()
    assert err == "" and json.loads(out) == dict(ok=False, error="usb_io")


@pytest.mark.parametrize("proof", [True, False])
def test_private_output_and_pipe(monkeypatch, capsys, proof):
    serial = pytest.importorskip("serial")
    from serial.tools import list_ports
    usb = Fake()
    monkeypatch.setattr(serial, "Serial", usb)
    monkeypatch.setattr(list_ports, "comports", lambda: [TARGET])
    args = ["gps_read.py", "--port", "com11", "--serial", "00000004"]
    monkeypatch.setattr(sys, "argv", args + (["--loopback"] if proof else []))
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        assert cmd == [sys.executable, "-I", str(reader.ROOT / "gps_share.py"), "loopback"]
        assert usb.closed
        assert kwargs["input"] == FIX and kwargs["stderr"] == reader.subprocess.DEVNULL
        reply = dict(ok=True, bytes=32, mode="loopback", authenticated=True, ack_verified=True,
                     private="discard")
        return SimpleNamespace(returncode=0, stdout=json.dumps(reply).encode())

    monkeypatch.setattr(reader.subprocess, "run", run)
    assert reader.main() == 0
    assert len(calls) == int(proof)
    out, err = capsys.readouterr()
    assert err == ""
    status = json.loads(out)
    assert status.pop("elapsed_ms") >= 0
    assert status == dict(ok=True, serial_verified=True, bytes=32, fresh=True, quality=1,
                          satellites=9, device_age_ms=25, mode="loopback" if proof else "status",
                          authenticated=proof, ack_verified=proof)


@pytest.mark.parametrize("changes", [{"ack_verified": False}, {"authenticated": False},
                                      {"mode": "send"}, {"bytes": 31}, {"ok": False}, {}])
def test_bad_ack_or_stale_result(monkeypatch, changes):
    reply = dict(ok=True, bytes=32, mode="loopback", authenticated=True, ack_verified=True)
    reply.update(changes)
    result = SimpleNamespace(returncode=0, stdout=json.dumps(reply).encode())
    monkeypatch.setattr(reader.subprocess, "run", lambda *a, **kw: result)
    age = iter([0, 5100])
    monkeypatch.setattr(reader, "elapsed", lambda started: next(age))
    with pytest.raises(reader.gps.Refused, match="loopback" if changes else "stale"):
        reader.local_proof(FIX, 0)


def waiting(flags=0x01, sats=0, count=0):
    return (b"GPS\x01" + bytes([flags, sats, 0, 0]) + b"\xff" * 4 + bytes(18)
            + count.to_bytes(2, "big"))


class PollingFake(Fake):
    def __init__(self, *frames):
        super().__init__()
        self.frames = iter(frames)
        self.times = []

    def write(self, data):
        if data[1] == 0x76:
            self.times.append(reader.time.monotonic())
            self.replies[0x76] = packet(0x76, next(self.frames))
        return super().write(data)


class Clock:
    now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, delay):
        self.now += delay


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(reader, "time", fake)
    return fake


def poll(usb, seconds=120, ports=lambda: [TARGET]):
    return reader.read_fix("COM11", "00000004", usb, ports, seconds)


def test_poll_until_fresh_without_reopening(clock):
    usb = PollingFake(waiting(), waiting(3, count=1), waiting(0x43, 0, 2), waiting(0x43, 4, 3),
                      waiting(0x43, 7, 4), waiting(0x43, 9, 5), FIX)
    assert poll(usb) == (FIX, 6)
    assert usb.times == list(range(7))
    assert usb.closed and usb.writes == COMMANDS[:4] + COMMANDS[4:] * 7


@pytest.mark.parametrize("seconds,attempts", [(0, 1), (1, 1), (3, 3), (300, 300)])
def test_poll_limit(clock, seconds, attempts):
    usb = PollingFake(*([waiting()] * attempts))
    with pytest.raises(reader.gps.Refused, match="no_fix"):
        poll(usb, seconds)
    assert usb.closed and len(usb.times) == attempts
    assert clock.now == seconds


@pytest.mark.parametrize("seconds", [-1, 301, 0.5, True])
def test_wait_bounds_before_usb(seconds):
    with pytest.raises(reader.gps.Refused, match="wait_seconds"):
        poll(Fake(), seconds, lambda: pytest.fail("enumerated"))


@pytest.mark.parametrize("bad", [
    waiting(0), waiting(0x41), waiting(0x43, 100), waiting(3, 1), waiting(1, 1),
    waiting(0x83), waiting(0x0b), waiting()[:-1], waiting() + b"x",
    b"GPS\x02" + waiting()[4:], waiting()[:8] + bytes(24),
    waiting()[:6] + b"\x01" + waiting()[7:], waiting()[:29] + b"\x01\0\0",
    FIX[:8] + bytes.fromhex("00001389") + FIX[12:]])
def test_wait_does_not_mask_invalid_data(clock, bad):
    usb = PollingFake(bad, FIX)
    with pytest.raises(reader.gps.Refused):
        poll(usb)
    assert usb.closed and usb.times == [0] and clock.now == 0


@pytest.mark.parametrize("event,reason", [
    ("reset", "reset"), ("pairing", "pairing"), ("identity", "identity"),
    ("replaced", "usb_changed"), ("removed", "usb_port")])
def test_change_between_polls(clock, event, reason, monkeypatch):
    usb = PollingFake(waiting(), FIX)
    ports = [TARGET]

    def change(delay):
        clock.now += delay
        if event == "reset":
            usb.rx.extend(packet(0x55, b"\xf8"))
        elif event == "pairing":
            usb.rx.extend(packet(0x62, b"secret"))
        elif event == "identity":
            usb.replies[0x51] = packet(0x51, bytes(200))
        elif event == "removed":
            ports.clear()
        else:
            ports[0] = SimpleNamespace(device="COM11", vid=1, pid=2, serial_number="other")

    monkeypatch.setattr(clock, "sleep", change)
    with pytest.raises(reader.gps.Refused, match=reason):
        poll(usb, ports=lambda: ports)
    assert usb.closed and usb.times == [0]


def test_counter_wrap_and_reset(clock):
    assert poll(PollingFake(waiting(3, count=65535), waiting(3, count=0), FIX))[0] == FIX
    with pytest.raises(reader.gps.Refused, match="reset"):
        poll(PollingFake(waiting(3, count=500), FIX))


def test_poll_cli_wait_reaches_real_reader_with_fake_usb(clock, monkeypatch, capsys):
    serial = pytest.importorskip("serial")
    from serial.tools import list_ports
    usb = PollingFake(waiting(), FIX)
    monkeypatch.setattr(serial, "Serial", usb)
    monkeypatch.setattr(list_ports, "comports", lambda: [TARGET])
    monkeypatch.setattr(sys, "argv", ["gps_read.py", "--port", "COM11", "--serial", "00000004",
                                      "--wait-seconds", "120"])
    assert reader.main() == 0
    out, err = capsys.readouterr()
    assert not err and json.loads(out)["ok"] and usb.times == [0, 1]


@pytest.mark.parametrize("offset,bad", [(0, 0), (1, 0), (2, 0), (2, 255), (6, 12), (11, 0), (155, 0)])
def test_matching_serial_does_not_excuse_invalid_identity(offset, bad):
    changed = bytearray(ROM)
    changed[offset] = bad
    if offset < 11:
        changed[11:27] = hashlib.md5(changed[:11], usedforsecurity=False).digest()
    assert bytes(changed) != ROM
    usb = Fake()
    usb.replies[0x51] = packet(0x51, changed)
    with pytest.raises(reader.gps.Refused, match="identity"):
        read(usb)
    assert usb.closed and usb.writes == COMMANDS[:-1]


def test_same_serial_changed_signature_stops_polling(clock, monkeypatch):
    usb = PollingFake(waiting(), FIX)

    def change(seconds):
        clock.now += seconds
        usb.replies[0x51] = packet(0x51, ROM[:27] + b"\x01" + ROM[28:])

    monkeypatch.setattr(clock, "sleep", change)
    with pytest.raises(reader.gps.Refused, match="identity"):
        poll(usb)
    assert usb.closed and usb.times == [0]


def test_link_deadline_includes_handshake_and_no_late_query(clock):
    usb = Fake()
    write = usb.write

    def slow(data):
        clock.now += .5
        return write(data)

    usb.write = slow
    with pytest.raises(reader.gps.Refused, match="timeout"):
        reader.read_fix("COM11", "00000004", usb, lambda: [TARGET], 30, deadline=1)
    assert usb.closed and usb.writes == COMMANDS[:2] and clock.now == 1
    assert usb.write_timeout == .5


def test_expired_deadline_and_changed_adapter_stop_before_open(clock):
    usb = Fake()
    with pytest.raises(reader.gps.Refused, match="timeout"):
        reader.read_fix("COM11", "00000004", usb, lambda: pytest.fail("enumerated"), deadline=0)
    binding = reader.Binding()
    binding.check_adapter((1, 2, "other"))
    with pytest.raises(reader.gps.Refused, match="usb_changed"):
        reader.read_fix("COM11", "00000004", usb, lambda: [TARGET], binding=binding)
    assert usb.opened is None


def test_changed_signature_between_successful_reads():
    binding = reader.Binding()
    reader.read_fix("COM11", "00000004", Fake(), lambda: [TARGET], binding=binding)
    second = Fake()
    second.replies[0x51] = packet(0x51, ROM[:27] + b"\x01" + ROM[28:])
    with pytest.raises(reader.gps.Refused, match="identity"):
        reader.read_fix("COM11", "00000004", second, lambda: [TARGET], binding=binding)
    assert second.closed and second.writes == COMMANDS[:-1]
