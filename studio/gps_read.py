"""Read one Studio GPS v1 fix over a selected RNode USB port. See gps_share.md."""
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
try:
    import gps_share as gps
finally:
    sys.path.pop(0)

FEND, FESC = 0xC0, 0xDB
ESCAPES = {0xDC: FEND, 0xDD: FESC}
TELEMETRY = range(0x21, 0x2A)
LIMIT = 4096
TIMEOUT = 2.5
REQUESTS = ((0x08, 0x73, b'\x46'), (0x48, 0, b'\x80'),
            (0x47, 0, b'\x3f'), (0x50, 0, b'\x01\x56'))


def remaining(deadline):
    if deadline == float("inf"):
        return deadline
    seconds = deadline - time.monotonic()
    gps.require(seconds > 0, "timeout")
    return seconds


class Reader:
    """Stateful KISS decoder. A damaged or out-of-sequence reply invalidates the run."""

    def __init__(self, stream, deadline=float("inf")):
        self.stream = stream
        self.frame = None
        self.escape = False
        self.expires = deadline

    def feed(self, chunk):
        for byte in chunk:
            if byte == FEND:
                gps.require(not self.escape, "escape")
                packet, self.frame = self.frame, bytearray()
                if packet:
                    yield packet[0], bytes(packet[1:])
            elif self.frame is not None:
                if self.escape:
                    gps.require(byte in ESCAPES, "escape")
                    byte = ESCAPES[byte]
                    self.escape = False
                elif byte == FESC:
                    self.escape = True
                    continue
                gps.require(len(self.frame) < 1025, "oversize")
                self.frame.append(byte)

    def receive(self, expected=None):
        # Also inspect pending bytes before each request and after the last
        # response. A queued reply must never satisfy a later request.
        answer = None
        deadline, budget = min(time.monotonic() + TIMEOUT, self.expires), LIMIT
        while True:
            waiting = self.stream.in_waiting
            if not waiting and (expected is None or answer is not None):
                if self.frame:
                    self.check_opcode(self.frame[0], None)
                gps.require(not self.escape or self.frame, "escape")
                return answer
            left = remaining(deadline)
            gps.require(budget > 0, "input_limit")
            if left < .1:
                self.stream.timeout = left
            chunk = self.stream.read(min(waiting or 1, 256, budget))
            gps.require(time.monotonic() < deadline, "timeout")
            budget -= len(chunk)
            for op, data in self.feed(chunk):
                self.check_opcode(op, expected if answer is None else None)
                if op == expected:
                    answer = data

    @staticmethod
    def check_opcode(op, expected):
        gps.require(op != 0x55, "reset")
        gps.require(op not in (0x46, 0x62, 0x70), "pairing")
        gps.require(op != 0x90, "device_error")
        gps.require(op in TELEMETRY or op == expected, "unexpected_frame")

    def query(self, op, arg):
        remaining(self.expires)
        self.receive()
        left = remaining(self.expires)
        if left < 1:
            self.stream.write_timeout = left
        packet = bytes((FEND, op, arg, FEND))
        gps.require(self.stream.write(packet) == len(packet), "write")
        remaining(self.expires)
        return self.receive(op)


def usb_id(port, enumerate_ports):
    matches = [p for p in enumerate_ports() if p.device.upper() == port]
    gps.require(len(matches) == 1, "usb_port")
    entry = matches[0]
    gps.require(entry.vid and entry.pid and entry.serial_number
                and entry.serial_number.strip(" 0:-"), "usb_id")
    return entry.vid, entry.pid, entry.serial_number


class Binding:
    """Keep the first adapter and signed identity bytes for the entire run."""
    adapter = None
    identity = None

    def check_adapter(self, target):
        gps.require(self.adapter is None or self.adapter == target, "usb_changed")
        self.adapter = target

    def check_rom(self, rom, number):
        # MD5 is the legacy header checksum, not proof of unique ownership.
        gps.require(len(rom) == 200 and rom[3:7] == number and rom[:2] == b'\xc3\xc8'
                    and rom[2] not in (0, 255) and rom[0x9B] == 0x73
                    and hashlib.md5(rom[:11], usedforsecurity=False).digest() == rom[11:27]
                    and self.identity in (None, rom[:155]), "identity")
        self.identity = rom[:155]


def awaiting_fix(frame):
    """Only StudioGPS.h snapshot() states with GPS enabled and no fix may repeat."""
    return (len(frame) == 32 and frame[:4] == b"GPS\x01"
            and frame[4] in (0x01, 0x03, 0x43)
            and (frame[5] <= 99 if frame[4] == 0x43 else frame[5] == 0)
            and frame[6:30] == b"\0\0" + b"\xff" * 4 + bytes(18))


def read_fix(port, serial_number, usb, enumerate_ports, wait_seconds=0, *,
             deadline=float("inf"), binding=None):
    gps.require(type(wait_seconds) is int and 0 <= wait_seconds <= 300, "wait_seconds")
    gps.require(re.fullmatch(r'COM[1-9][0-9]{0,4}', port), "port")
    gps.require(re.fullmatch(r'[0-9a-fA-F]{8}', serial_number), "serial")
    number = bytes.fromhex(serial_number)
    gps.require(any(number) and number != b'\xff' * 4, "serial")
    remaining(deadline)
    target = usb_id(port, enumerate_ports)
    if binding is None:
        binding = Binding()
    binding.check_adapter(target)
    left = remaining(deadline)
    with usb(port=port, baudrate=115200, timeout=min(.1, left), write_timeout=min(1, left)) as stream:
        remaining(deadline)
        gps.require(usb_id(port, enumerate_ports) == target, "usb_changed")
        reader = Reader(stream, deadline)
        for op, arg, expected in REQUESTS:
            gps.require(reader.query(op, arg) == expected, "unsupported_device")
        last_count = None
        while True:
            rom = reader.query(0x51, 0)
            binding.check_rom(rom, number)
            gps.require(usb_id(port, enumerate_ports) == target, "usb_changed")
            started = time.monotonic()
            if wait_seconds and last_count is None:
                reader.expires = min(deadline, started + wait_seconds)
            frame = reader.query(0x76, 1)
            gps.require(usb_id(port, enumerate_ports) == target, "usb_changed")
            reader.receive()
            if not wait_seconds:
                break
            gps.require(time.monotonic() <= reader.expires, "timeout")
            if len(frame) == 32:
                count = int.from_bytes(frame[30:32], "big")
                # A 16-bit NMEA counter can wrap. A backward jump during
                # this short interval suggests a reset even without CMD_RESET.
                if last_count is not None:
                    gps.require((count - last_count) % 65536 < 32768, "reset")
                last_count = count
            if not awaiting_fix(frame):
                break
            delay = min(started + 1, reader.expires) - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            gps.require(time.monotonic() < reader.expires, "no_fix")
            gps.require(usb_id(port, enumerate_ports) == target, "usb_changed")
    remaining(deadline)
    gps.validate(frame, elapsed(started))
    return frame, started


def elapsed(started):
    return int(1000 * (time.monotonic() - started))


def local_proof(frame, started):
    gps.validate(frame, elapsed(started))
    command = [sys.executable, "-I", str(ROOT / "gps_share.py"), "loopback"]
    try:
        result = subprocess.run(command, input=frame, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=24)
        reply = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise gps.Refused("loopback") from None
    gps.require(result.returncode == 0 and isinstance(reply, dict) and reply.get("ok") is True
                and reply.get("mode") == "loopback" and reply.get("bytes") == 32
                and reply.get("authenticated") is True and reply.get("ack_verified") is True,
                "loopback")
    gps.validate(frame, elapsed(started))


def main():
    parser = gps.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--port", action="append", required=True, help="An explicit Windows USB COM port")
    parser.add_argument("--serial", action="append", required=True, help="RNode serial, eight hexadecimal digits")
    parser.add_argument("--wait-seconds", type=int, default=0, help="Poll for a fix for 0 to 300 seconds (default 0)")
    parser.add_argument("--loopback", action="store_true", help="Verify this fix via local encrypted RNS")
    try:
        args = parser.parse_args()
        gps.require(len(args.port) == len(args.serial) == 1, "arguments")
        import serial
        from serial.tools.list_ports import comports
        frame, started = read_fix(args.port[0].upper(), args.serial[0], serial.Serial, comports,
                                  args.wait_seconds)
        if args.loopback:
            local_proof(frame, started)
        _, _, flags, sats, quality, _, age, *_ = gps.FRAME.unpack(frame)
        duration = elapsed(started)
        gps.validate(frame, duration)
        gps.report(ok=True, serial_verified=True, bytes=32, fresh=True, quality=quality,
                   satellites=sats if flags & 0x40 else None, device_age_ms=age,
                   elapsed_ms=duration, mode="loopback" if args.loopback else "status",
                   authenticated=args.loopback, ack_verified=args.loopback)
        return 0
    except gps.Refused as exc:
        code = str(exc)
    except ImportError:
        code = "dependency"
    except Exception:
        code = "usb_io"
    gps.report(ok=False, error=code)
    return 1


if __name__ == "__main__":
    sys.exit(main())
