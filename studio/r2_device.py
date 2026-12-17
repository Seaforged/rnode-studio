"""Heltec V4 PA R2 bench adapter. Call only from the single-owner transaction runner."""
import contextlib
import hashlib
import os
import re
import secrets
import time

import r2_recovery as r


def _serial():
    import serial
    from serial.tools.list_ports import comports

    r.require(serial.__version__ == "3.5", "Expected pyserial 3.5.")
    return serial.Serial, comports


def _commands():
    import esptool
    from esptool import cmds

    r.require(esptool.__version__ == "5.4.0", "Expected esptool 5.4.0.")
    return cmds


@contextlib.contextmanager
def _loader(cmds, port):
    # Close the loader handle before waiting. Automatic rollback must never
    # race Windows re-enumeration, even if the write, readback or reset failed.
    try:
        with cmds.detect_chip(port) as rom:
            yield rom
    finally:
        time.sleep(5)


def _silicon(mac):
    r.require(len(mac) == 6 and mac not in (bytes(6), b"\xff" * 6), "Invalid silicon identifier.")
    return r.sha(mac.hex(":").encode("ascii"))


def _send(wire, op, data):
    escaped = data.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc")
    frame = bytes([0xc0, op]) + escaped + b"\xc0"
    r.require(wire.write(frame) == len(frame), "Short USB write.")


def _ask(wire, op, arg=0):
    _send(wire, op, bytes([arg]) if isinstance(arg, int) else arg)
    end = time.monotonic() + 5
    buf, escaped = None, False
    for _ in range(4096):
        if time.monotonic() >= end:
            break
        data = wire.read(1)
        if not data:
            continue
        c = data[0]
        if c == 0xc0:
            r.require(not escaped, "Incomplete USB escape.")
            if buf:
                if buf[0] == op:
                    return bytes(buf[1:])
                r.require(0x21 <= buf[0] <= 0x29, "Unexpected USB response.")
            buf = bytearray()
        elif buf is not None:
            if escaped:
                r.require(c in (0xdc, 0xdd), "Invalid USB escape.")
                c, escaped = (0xc0 if c == 0xdc else 0xdb), False
            elif c == 0xdb:
                escaped = True
                continue
            r.require(len(buf) < 1025, "Oversize USB response.")
            buf.append(c)
    raise r.Rejected("USB query timed out or exceeded its byte limit.")


def _hashes(wire):
    result = []
    for index in (1, 2):
        reply = _ask(wire, 0x60, index)
        r.require(len(reply) == 33 and reply[0] == index, "Missing firmware digest.")
        digest = reply[1:].hex()
        r.require(digest in (r.SENDER.runtime, r.NEW.runtime), "Unsupported firmware digest.")
        result.append(digest)
    return tuple(result)


def _idle(wire, serial, running, clean):
    # The two counter fields survive a finished session until reboot.
    checks = [(b"BGS1", 117, slice(19, 21))]
    if running == r.NEW.runtime:
        checks.append((b"BRL1", 71, slice(17, 21)))
    for magic, size, counters in checks:
        query = magic + b"\x01" + secrets.token_bytes(4) + serial
        reply = bytearray(_ask(wire, 0x77, query))
        r.require(len(reply) == size and reply[:13] == query, "Invalid role status reply.")
        if not clean:
            reply[counters] = bytes(counters.stop - counters.start)
        r.require(not any(reply[13:]), "Board has an active or uncleared session.")
    if running == r.NEW.runtime:
        rid = _ask(wire, 0x76, 6)
        r.require(rid[:8] == b"RID\x01" + serial and re.fullmatch(rb"[0-9A-F]{4}", rid[8:]),
                  "Board name response does not match serial.")


class Device:
    def __init__(self, port, serial):
        r.require(isinstance(port, str) and re.fullmatch(r"COM[1-9][0-9]{0,3}", port.upper()),
                  "Expected a local Windows COM port.")
        r.require(isinstance(serial, str) and re.fullmatch("[0-9a-fA-F]{8}", serial),
                  "Expected an eight-digit hexadecimal EEPROM serial.")
        self.port, self.serial = port.upper(), serial.upper()

    def _usb(self):
        _, ports = _serial()
        matches = [p for p in ports() if p.device.upper() == self.port]
        r.require(len(matches) == 1 and (matches[0].vid, matches[0].pid) == (0x303a, 0x1001),
                  "Expected a unique native ESP32-S3 USB port.")
        identifier = matches[0].serial_number
        r.require(isinstance(identifier, str) and
                  re.fullmatch(r"(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}|[a-fA-F0-9]{12}", identifier),
                  "Missing USB silicon identifier.")
        return _silicon(bytes.fromhex(identifier.replace(":", "")))

    def _bound(self, binding):
        r.require(isinstance(binding, dict) and binding.keys() == {"serial", "silicon", "eeprom"}
                  and binding["serial"] == self.serial
                  and all(isinstance(binding[k], str) and re.fullmatch("[a-f0-9]{64}", binding[k])
                          for k in ("silicon", "eeprom")), "Invalid device binding.")
        r.require(self._usb() == binding["silicon"], "USB device changed.")

    @contextlib.contextmanager
    def _wire(self, binding=None, clean=False):
        if binding is not None:
            self._bound(binding)
        silicon = self._usb()
        serial, _ = _serial()
        wire = serial(None, 115200, timeout=.08, write_timeout=1)
        wire.port, wire.dtr, wire.rts = self.port, False, False
        wire.open()
        with wire:
            time.sleep(1.5)
            r.require(self._usb() == silicon, "USB device changed on open.")
            wire.reset_input_buffer()
            for op, arg, expected in ((8, 0x73, b"F"), (0x48, 0, b"\x80"),
                                      (0x47, 0, b"?"), (0x50, 0, b"\x01\x56")):
                r.require(_ask(wire, op, arg) == expected, "Unexpected board or firmware profile.")
            rom = _ask(wire, 0x51)
            number = bytes.fromhex(self.serial)
            r.require(len(rom) == 200 and rom[3:7] == number, "EEPROM serial mismatch.")
            identity = dict(serial=self.serial, silicon=silicon, eeprom=r.sha(rom))
            r.require(binding is None or identity == binding, "Device binding changed.")
            r.require(_ask(wire, 6, 255) == b"\0", "Radio must be in standby.")
            cfg = _ask(wire, 0x6d)
            r.require(len(cfg) == 256 and not any(cfg[:74]), "Wi-Fi must be cleared and off.")
            del cfg
            stored, running = _hashes(wire)
            # StudioBeacon::reply is disabled between the verified slot write
            # and digest commit. Only matching digests can qualify as ready.
            if stored == running:
                _idle(wire, number, running, clean)
            r.require(self._usb() == silicon, "USB device changed during inspection.")
            yield wire, dict(identity, stored=stored, running=running)

    def inspect(self):
        with self._wire() as (_, state):
            return state

    def stamp(self, binding, source, target):
        r.require(type(source) is type(target) is r.Image and
                  source in (r.SENDER, r.NEW) and target in (r.SENDER, r.NEW),
                  "Unrecognized digest transition.")
        with self._wire(binding) as (wire, state):
            pair = (source.runtime, target.runtime)
            r.require((state["stored"], state["running"]) == pair and _hashes(wire) == pair,
                      "Unexpected state before digest update.")
            if source == target:
                return
            _send(wire, 0x58, bytes.fromhex(target.runtime))
            wire.flush()
            time.sleep(8)
        time.sleep(5)

    def verify(self, binding, target):
        r.require(type(target) is r.Image and target in (r.SENDER, r.NEW), "Unsupported verification target.")
        for check_screen in (True, False):
            with self._wire(binding, clean=True) as (wire, state):
                r.require(state["stored"] == state["running"] == target.runtime,
                          "Unexpected digest after restart.")
                if check_screen:
                    r.require(len(_ask(wire, 0x66, 1)) == 1024, "Missing screen response.")
                    first, sky = _ask(wire, 0x76, 1), _ask(wire, 0x76, 2)
                    r.require(len(sky) == 12 and sky[:4] == b"SKY\x01", "Missing sky response.")
                    time.sleep(5)
                    second = _ask(wire, 0x76, 1)
                    r.require(all(len(x) == 32 and x[:4] == b"GPS\x01" and x[4] & 1
                                  for x in (first, second)) and first[-2:] != second[-2:],
                              "Missing GPS progress.")
                    r.require(_ask(wire, 6, 255) == b"\0" and r.sha(_ask(wire, 81)) == binding["eeprom"],
                              "Standby or EEPROM changed.")

    @contextlib.contextmanager
    def chip(self, binding):
        self._bound(binding)
        silicon = binding["silicon"]
        # esptool prints chip-specific identifiers. This runner owns the process.
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            c = _commands()
            with _loader(c, self.port) as rom:
                esp = rom
                try:
                    r.require(esp.CHIP_NAME == "ESP32-S3" and not esp.secure_download_mode,
                              "Unsupported chip or secure download mode.")
                    r.require(_silicon(bytes(esp.read_mac())) == silicon, "Silicon mismatch.")
                    r.require(esp.get_secure_boot_enabled() == 0 and esp.get_flash_encryption_enabled() is False,
                              "Protected flash is unsupported.")
                    r.require(any(re.fullmatch(r"Embedded PSRAM 2MB(?: \([^)]*\))?", f)
                                  for f in esp.get_chip_features()), "Expected R2 embedded PSRAM.")
                    esp = c.run_stub(esp)
                    esp.change_baud(921600)
                    r.require(esp.get_baud() == 921600, "Loader baud mismatch.")
                    c.attach_flash(esp)
                    r.require(c.detect_flash_size(esp) == "16MB", "Wrong flash capacity.")
                    flash = _Flash(c, esp, silicon)
                    flash.check()
                    try:
                        yield flash
                    finally:
                        flash.closed = True
                finally:
                    c.reset_chip(esp)


class _Flash:
    def __init__(self, cmds, esp, silicon):
        self.cmds, self.esp, self.silicon = cmds, esp, silicon
        self.closed = self.written = False

    def read(self, address, length):
        r.require(not self.closed and type(address) is type(length) is int
                  and address >= 0 and length > 0 and address + length <= r.FLASH,
                  "Invalid flash read.")
        raw = self.cmds.read_flash(self.esp, address, length, no_progress=True)
        r.require(isinstance(raw, bytes) and len(raw) == length, "Incomplete flash read.")
        return raw

    def check(self):
        r.require(not self.closed and _silicon(bytes(self.esp.read_mac())) == self.silicon,
                  "Silicon changed.")
        r.require(r.sha(self.read(r.TABLE, r.TABLE_LENGTH)) == r.TABLE_SHA256,
                  "Unexpected R2 partition table.")

    def snapshot(self):
        self.check()
        data = self.read(0, r.FLASH)
        r.require(hashlib.md5(data, usedforsecurity=False).hexdigest() == self.esp.flash_md5sum(0, r.FLASH),
                  "Full flash readback checksum mismatch.")
        return data

    def write_application(self, image):
        r.require(type(image) is bytes and not self.closed and not self.written, "Write refused.")
        digest = r.sha(image)
        target = next((i for i in (r.SENDER, r.NEW) if i.sha256 == digest), None)
        r.require(target is not None, "Unsupported application.")
        r.verify_image(image, target)
        payload = image.ljust(r.write_extent(r.SENDER, r.NEW), b"\xff")
        self.check()
        self.written = True
        self.cmds.write_flash(self.esp, [(r.SLOT, payload)], compress=True)
        r.require(self.read(r.SLOT, len(payload)) == payload, "Application sector readback mismatch.")
        self.check()
