"""One admitted USB RNode for a foreground Transport session. MIT.

USB metadata, EEPROM integrity and image admission bind a device operationally;
they are not cryptographic authentication. No port opens at import or snapshot.
Class hooks stay installed for the context; owned instances never reopen later.
The watchdog closes a stalled startup handle, not a universal hard CPU deadline.
"""
from dataclasses import dataclass
from functools import partial
import hashlib
import os
import re
import secrets
import threading
import time

STARTUP_READ_SECONDS = 5.0
READBACK_SECONDS = 2.0
OFF_SECONDS = 2.0
STARTUP_SECONDS = 45.0
WRITE_SECONDS = 1.0
IMAGES = frozenset((
    "f312de7d8ec431fe1b80a84067cb01932cdeeaa7cb24f69e1b499f11c0e61d12",
    "9ee98534e1eb75db791674ecd4cb934311146c935d28e578d59fbe35a58ba966",
))
CANDIDATE = "9ee98534e1eb75db791674ecd4cb934311146c935d28e578d59fbe35a58ba966"
_HOOK_LOCK = threading.Lock()
_now, _sleep = time.monotonic, time.sleep
_FIELDS = (("frequency", "frequency", "r_frequency"), ("bandwidth", "bandwidth", "r_bandwidth"),
           ("txpower", "txpower", "r_txpower"), ("spreadingfactor", "sf", "r_sf"),
           ("codingrate", "cr", "r_cr"))
_AIRTIME = (("airtime_limit_short", "st_alock", "r_st_alock"),
            ("airtime_limit_long", "lt_alock", "r_lt_alock"))


class GuardError(Exception):
    """A sanitized refusal, containing no device identifier or response bytes."""


@dataclass(frozen=True)
class USBBinding:
    port: str
    device: str
    vid: int
    pid: int
    serial_number: str
    location: object
    interface: object


def _port_name(port):
    if not isinstance(port, str):
        raise GuardError("Select one local USB serial port.")
    if re.fullmatch(r"COM[1-9][0-9]{0,2}", port, re.I):
        return port.upper()
    if (re.fullmatch(r"/dev/[A-Za-z0-9._:+/-]{1,200}", port)
            and all(p not in ("", ".", "..") for p in port.split("/")[2:])):
        return os.path.realpath(port)
    raise GuardError("Select one local USB serial port.")


def snapshot(port):
    """Immutable enumeration-only binding. Does not open a serial port."""
    try:
        import serial
        from serial.tools import list_ports
        if serial.__version__ != "3.5":
            raise GuardError("The radio guard requires pyserial 3.5.")
        selected = _port_name(port)
        found = [p for p in list_ports.comports() if _port_name(p.device) == selected]
        if len(found) != 1:
            raise GuardError("The selected USB device is absent or ambiguous.")
        entry = found[0]
        if (type(entry.vid) is not int or not 0 < entry.vid <= 65535
                or type(entry.pid) is not int or not 0 < entry.pid <= 65535
                or not isinstance(entry.serial_number, str) or not 1 <= len(entry.serial_number) <= 256):
            raise GuardError("The selected port has no complete USB identity.")
        location, interface = getattr(entry, "location", None), getattr(entry, "interface", None)
        if any(v is not None and (not isinstance(v, str) or len(v) > 256) for v in (location, interface)):
            raise GuardError("The selected port has invalid USB metadata.")
        return USBBinding(port, selected, entry.vid, entry.pid, entry.serial_number, location, interface)
    except GuardError:
        raise
    except Exception:
        raise GuardError("The selected USB device could not be identified.") from None


def _dependencies():
    try:
        import RNS
        import serial
        from RNS.Interfaces.RNodeInterface import RNodeInterface
        if RNS.__version__ != "1.6.2" or serial.__version__ != "3.5":
            raise GuardError("The radio guard requires rns 1.6.2 and pyserial 3.5.")
        return RNS, serial, RNodeInterface
    except GuardError:
        raise
    except ImportError:
        raise GuardError("The radio guard requires rns 1.6.2 and pyserial 3.5.") from None


def _kiss(op, body):
    return b"\xc0" + bytes((op,)) + body.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"


class _Serial:
    """All owned writes share the same lock, including writes made by the driver."""
    def __init__(self, guard, raw):
        self.guard, self.raw = guard, raw

    def __getattr__(self, name):
        try:
            return getattr(self.raw, name)
        except Exception:
            self.guard._port_lost()
            raise GuardError("The USB serial port was lost.") from None

    def read(self, size=1):
        try:
            return self.raw.read(size)
        except Exception:
            self.guard._port_lost()
            raise GuardError("The USB serial port was lost.") from None

    def write(self, data):
        guard = self.guard
        if not guard._writes.acquire(timeout=WRITE_SECONDS + 0.1):
            guard._fail("A radio write did not finish in time.")
            raise GuardError("A radio write did not finish in time.")
        try:
            if (guard._closed or guard._closing or guard.lost.is_set()) and not getattr(guard._local, "cleanup", False):
                raise GuardError("The radio session is stopping.")
            try:
                written = self.raw.write(data)
            except Exception:
                guard._write_failed()
                raise GuardError("A radio write failed; its outcome is unconfirmed.") from None
            if written != len(data):
                guard._fail("A radio write was incomplete.")
                raise GuardError("A radio write was incomplete.")
            return written
        finally:
            guard._writes.release()

    def close(self):
        self.raw.close()


class Guard:
    def __init__(self, radio_config, binding):
        if not isinstance(binding, USBBinding):
            raise GuardError("A reviewed USB binding is required.")
        try:
            if _port_name(radio_config["port"]) != binding.device:
                raise GuardError("The radio configuration names another USB port.")
            self.config = {key: radio_config[key] for key, _, _ in _FIELDS}
            if any(type(v) is not int for v in self.config.values()):
                raise ValueError
            if (not (863000000 <= self.config["frequency"] <= 870000000
                     or 902000000 <= self.config["frequency"] <= 928000000)
                    or self.config["bandwidth"] not in (125000, 250000, 500000)
                    or self.config["txpower"] not in (13, 14)
                    or not 7 <= self.config["spreadingfactor"] <= 12
                    or not 5 <= self.config["codingrate"] <= 8):
                raise ValueError
            self.airtime = {}
            for key, _, _ in _AIRTIME:
                if key in radio_config:
                    text = str(radio_config[key])
                    if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3})?", text):
                        raise ValueError
                    value = float(text)
                    if not 0 <= value <= 100 or int(value * 100) / 100 != value:
                        raise ValueError
                    self.airtime[key] = value
        except GuardError:
            raise
        except (KeyError, TypeError, ValueError):
            raise GuardError("The reviewed radio configuration is invalid.") from None
        self.binding = binding
        self.lost = threading.Event()
        self.cleanup = "not_opened"
        self._radio = self._raw = self._serial = self._timer = None
        self._original = {}
        self._entered = self._closed = self._closing = False
        self._retiring_handle = False
        self._opened = self._identity_ok = self._admitted = self._validated = False
        self._configured = self._on_requested = self._port_failed = False
        self._failure = None
        self._writes = threading.RLock()
        self._closing_lock = threading.Lock()
        self._reader_running = threading.Event()
        self._local = threading.local()
        self._rom_digest = self._image = None  # RAM only; never printed

    @property
    def radios(self):
        return () if self._radio is None else (self._radio,)

    def _fail(self, message):
        self._failure = self._failure or message
        self.lost.set()
        if self._radio is not None:
            self._radio.online = self._radio.interface_ready = False
            self._radio.detached = True

    def _port_lost(self):
        if self._retiring_handle or self._closed:
            return  # expected reader errors from the intentional final close are not a new loss
        self._port_failed = True
        self._fail("The USB serial port or its binding was lost.")
        if self._opened:
            self.cleanup = "port_lost"

    def _write_failed(self):
        # A timeout can follow a partial or complete write on the same live handle.
        # End the session, but retain the opportunity for one bounded OFF request.
        try:
            if self._raw is None or not self._raw.is_open:
                raise GuardError("The USB serial port closed.")
            self._same_usb()
        except Exception:
            self._port_lost()
        else:
            self._fail("A radio write failed; its outcome is unconfirmed.")

    def _same_usb(self):
        if snapshot(self.binding.port) != self.binding:
            raise GuardError("The USB device changed after review.")

    def _selected(self, radio):
        return (not getattr(radio, "use_tcp", False) and not getattr(radio, "use_ble", False)
                and getattr(radio, "port", None) == self.binding.port)

    def __enter__(self):
        if self._entered or self._closed or not _HOOK_LOCK.acquire(blocking=False):
            raise GuardError("Another radio guard is active or this guard has ended.")
        try:
            self._rns, self._serial_module, self._driver = _dependencies()
            methods = ("open_port", "configure_device", "validateRadioState", "setRadioState",
                       "reconnect_port", "detach", "readLoop", "process_incoming", "process_outgoing")
            self._original = {name: getattr(self._driver, name) for name in methods}
            for name in methods:
                def wrapper(radio, *args, _name=name, **kwargs):
                    if not self._selected(radio) and radio is not self._radio:
                        return self._original[_name](radio, *args, **kwargs)
                    return getattr(self, "_" + _name)(radio, *args, **kwargs)
                setattr(self._driver, name, wrapper)
            self._entered = True
            return self
        except BaseException:
            for name, original in self._original.items():
                setattr(self._driver, name, original)
            _HOOK_LOCK.release()
            raise

    def __exit__(self, *_):
        try:
            self.close()
        finally:
            for name, original in self._original.items():
                setattr(self._driver, name, original)
            self._entered = False
            _HOOK_LOCK.release()

    def _watchdog(self):
        if not self._validated and not self._closed:
            self._fail("Radio startup did not finish in time.")
            self.close()

    def _open_port(self, radio):
        if self._radio is not None or self._closed or self.lost.is_set():
            raise GuardError("This radio session cannot open another port.")
        self._radio = radio
        radio.reconnect_port = partial(self._reconnect_port, radio)
        radio.detach = self.close
        radio.open_port = self._never_open
        self._timer = threading.Timer(STARTUP_SECONDS, self._watchdog)
        self._timer.daemon = True
        self._timer.start()
        try:
            self._same_usb()
            if any(getattr(radio, attr, None) != self.config[key] for key, attr, _ in _FIELDS):
                raise GuardError("The driver configuration differs from the review.")
            if any(getattr(radio, attr, None) != self.airtime[key]
                   for key, attr, _ in _AIRTIME if key in self.airtime):
                raise GuardError("The driver airtime limits differ from the review.")
            raw = self._raw = self._serial_module.Serial(
                None, 115200, timeout=0.05, write_timeout=WRITE_SECONDS,
                xonxoff=False, rtscts=False, dsrdtr=False)
            raw.port, raw.dtr, raw.rts = self.binding.port, False, False
            if os.name != "nt":
                raw.exclusive = True
            if self._closed or self.lost.is_set():
                raise GuardError("Radio startup was cancelled.")
            raw.open()
            with self._closing_lock:
                self._opened = True
                self.cleanup = "off_unconfirmed"
                if self._closed or self._closing or self.lost.is_set():
                    # close() may have run while native open() was pending. Retire
                    # this late handle directly; idempotent close() has already ended.
                    self._retiring_handle = True
                    try:
                        raw.close()
                    except Exception:
                        self.cleanup = "port_lost"
                    raise GuardError("Radio startup was cancelled.")
                self._serial = radio.serial = _Serial(self, raw)
            self._same_usb()
            self._preflight(_now() + STARTUP_READ_SECONDS)
            raw.timeout = 0  # the pinned driver owns the nonblocking read loop from here
        except Exception as error:
            self._fail(str(error) if isinstance(error, GuardError) else "The USB radio could not be opened.")
            self.close()
            raise GuardError(self._failure) from None

    def _never_open(self, *_, **__):
        raise GuardError("This radio session never reopens a serial port.")

    def _query(self, op, body, length, deadline):
        self._serial.write(_kiss(op, body))
        frame, escaped, used = None, False, 0
        while _now() < deadline and used < 8192:
            data = self._serial.read(1)
            if not data:
                _sleep(0.005)
                continue
            used += 1
            byte = data[0]
            if byte == 0xc0:
                if escaped:
                    raise GuardError("The radio returned malformed framing.")
                if frame:
                    cmd, payload = frame[0], bytes(frame[1:])
                    if cmd == op:
                        if len(payload) != length:
                            raise GuardError("The radio returned an invalid reply length.")
                        return payload
                    if cmd in (0x55, 0x90):
                        raise GuardError("The radio restarted or reported an error.")
                    if cmd not in (0, 0x0f, *range(0x21, 0x2a)):
                        raise GuardError("The radio returned an unexpected reply.")
                frame, escaped = bytearray(), False
            elif frame is not None:
                if escaped:
                    if byte not in (0xdc, 0xdd):
                        raise GuardError("The radio returned malformed framing.")
                    byte, escaped = (0xc0 if byte == 0xdc else 0xdb), False
                elif byte == 0xdb:
                    escaped = True
                    continue
                if len(frame) >= 1025:
                    raise GuardError("The radio reply exceeded its bound.")
                frame.append(byte)
        raise GuardError("The radio did not answer within the startup or shutdown bound.")

    def _preflight(self, deadline):
        for op, body, expected in ((8, b"\x73", b"F"), (0x50, b"\0", b"\x01\x56"),
                                   (0x48, b"\0", b"\x80"), (0x47, b"\0", b"\x3f")):
            if self._query(op, body, len(expected), deadline) != expected:
                raise GuardError("The device is not an admitted RNode target.")
        rom = self._query(0x51, b"\0", 200, deadline)
        if (rom[:2] != b"\xc3\xc8" or rom[2] in (0, 255) or rom[3:7] in (bytes(4), b"\xff" * 4)
                or rom[0x9b] != 0x73 or hashlib.md5(rom[:11]).digest() != rom[11:27]):
            raise GuardError("The board's EEPROM identity is invalid.")
        self._rom_digest = hashlib.sha256(rom).digest()
        images = []
        for index in (1, 2):
            reply = self._query(0x60, bytes((index,)), 33, deadline)
            if reply[0] != index:
                raise GuardError("The board's firmware identity reply is invalid.")
            images.append(reply[1:].hex())
        if images[0] != images[1] or images[0] not in IMAGES:
            raise GuardError("The stored and running firmware are not admitted.")
        self._image, self._identity_ok = images[0], True
        if self._query(6, b"\xff", 1, deadline) != b"\0":
            raise GuardError("The radio is already online; nothing was configured.")
        if self._image == CANDIDATE:
            for magic, size in ((b"BGS1", 117), (b"BRL1", 71)):
                query = magic + b"\x01" + secrets.token_bytes(4) + rom[3:7]
                reply = self._query(0x77, query, size, deadline)
                if reply[:13] != query or reply[13] or reply[14]:
                    raise GuardError("An existing board role must be cleared by its owner.")
        self._same_usb()
        self._admitted = True

    def _configure_device(self, radio):
        if radio is not self._radio or not self._admitted or self._configured or self._closing:
            raise GuardError("The radio is not admitted for one startup.")
        self._configured = True
        for _, _, readback in _FIELDS:
            setattr(radio, readback, None)
        for key, _, readback in _AIRTIME:
            if key in self.airtime:
                setattr(radio, readback, None)
        radio.r_state = None
        return self._original["configure_device"](radio)

    def _matches_readback(self, radio):
        return (all(type(getattr(radio, readback, None)) is int
                    and getattr(radio, readback) == self.config[key] for key, _, readback in _FIELDS)
                and all(type(getattr(radio, readback, None)) in (int, float)
                        and getattr(radio, readback) == self.airtime[key]
                        and int(getattr(radio, readback) * 100) == int(self.airtime[key] * 100)
                        for key, _, readback in _AIRTIME if key in self.airtime)
                and type(radio.r_state) is int and radio.r_state == 1 and radio.state == 1)

    def _validateRadioState(self, radio):
        end = _now() + READBACK_SECONDS
        while _now() < end and not self.lost.is_set() and not self._closing:
            if self._matches_readback(radio):
                radio.validcfg = self._validated = True
                if self._timer is not None:
                    self._timer.cancel()
                return True
            _sleep(0.01)
        radio.validcfg = False
        self._fail("The radio did not confirm every reviewed setting and online state.")
        self.close()
        return False

    def _setRadioState(self, radio, state):
        if state == 1:
            if not self._admitted or self._closing or self.lost.is_set():
                raise GuardError("The radio is not admitted for startup.")
            self._on_requested = True
            radio.online = True  # the driver's reset-frame check must cover the ON write itself
        return self._original["setRadioState"](radio, state)

    def _reconnect_port(self, radio):
        if self._failure is None:
            self._port_lost()
        else:
            self.lost.set()
        radio.detached = True
        radio.online = radio.interface_ready = False
        radio.open_port = self._never_open

    def _detach(self, radio):
        return self.close()

    def _readLoop(self, radio):
        self._reader_running.set()
        try:
            return self._original["readLoop"](radio)
        finally:
            self._reader_running.clear()
            if not self._closing:
                self._port_lost()

    def _process_incoming(self, radio, data):
        if self._rns.Transport.ready and not self._closing and not self.lost.is_set():
            return self._original["process_incoming"](radio, data)

    def _process_outgoing(self, radio, data):
        if (self._validated and self._rns.Transport.ready and not self._closing
                and not self._closed and not self.lost.is_set()):
            return self._original["process_outgoing"](radio, data)

    def check(self):
        if self._failure or self.lost.is_set():
            raise GuardError(self._failure or "The USB radio was lost.")
        if self._closing or self._closed:
            raise GuardError("The radio session is closed.")
        try:
            self._same_usb()
        except GuardError:
            self._port_lost()
            raise GuardError("The USB device changed after review.") from None
        radio = self._radio
        if (radio is None or not self._admitted or not self._validated
                or not self._matches_readback(radio) or not radio.online or radio.detached
                or self._raw is None or not self._raw.is_open):
            raise GuardError("The USB radio has not completed its admitted startup.")
        return True

    def close(self):
        if not self._closing_lock.acquire(timeout=OFF_SECONDS + WRITE_SECONDS + 0.5):
            self._fail("Radio shutdown did not finish in time.")
            return
        if self._closed:
            self._closing_lock.release()
            return
        try:
            self._closing = True
            if self._timer is not None:
                self._timer.cancel()
            if self._radio is not None:
                self._radio.online = self._radio.interface_ready = False
                self._radio.detached = True
            if not self._opened:
                self.cleanup = "not_opened"
                return
            self.cleanup = "port_lost" if self._port_failed else "off_unconfirmed"
            if not self._admitted or self._port_failed or self._raw is None or not self._raw.is_open:
                return  # never reconfigure or stop a pre-existing/unadmitted role
            try:
                self._same_usb()
            except GuardError:
                self._port_lost()
                return
            if not self._writes.acquire(timeout=WRITE_SECONDS + 0.1):
                self._fail("A radio write did not finish before shutdown.")
                return
            try:
                self._local.cleanup = True
                self._radio.r_state = None
                end = _now() + OFF_SECONDS
                if self._reader_running.is_set():
                    self._original["setRadioState"](self._radio, 0)  # OFF is the first cleanup write
                    while _now() < end and not self._port_failed:
                        _sleep(0.01)  # allow all reports: an older OFF can precede a queued ON
                    confirmed = type(self._radio.r_state) is int and self._radio.r_state == 0
                else:
                    confirmed = (self._query(6, b"\0", 1, end) == b"\0"
                                 and self._query(6, b"\xff", 1, end) == b"\0")
                if confirmed and not self._port_failed:
                    self.cleanup = "off_confirmed"
            except Exception:
                self.cleanup = "port_lost" if self._port_failed else "off_unconfirmed"
            finally:
                self._local.cleanup = False
                self._writes.release()
        finally:
            self._retiring_handle = True
            if self._raw is not None:
                try:
                    self._raw.close()
                except Exception:
                    if self._opened:
                        self.cleanup = "port_lost"
            self._closed = True
            self._closing_lock.release()
