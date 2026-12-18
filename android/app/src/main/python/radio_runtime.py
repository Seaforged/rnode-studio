"""Opt-in single RNode interface for the Android client, pinned to RNS 1.6.2.

Java provides a bonded BLE UART with notifications already enabled. Direct
Wi-Fi uses a raw KISS TCP connection on a private LAN. Neither transport is
a Reticulum TCPServerInterface. No persistent radio configuration is written.
"""
import ipaddress
import json
import socket
import threading
import time
from pathlib import Path

import messenger
import RNS
from RNS.Interfaces.Interface import Interface

DATA, FREQ, BW, POWER, SF, CR, STATE = range(7)
DETECT, LEAVE, BOARD, VERSION, ERROR = 8, 10, 0x47, 0x50, 0x90
FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD
MTU = 508
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
CONFIG = b"[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n"
_radio = None
_prep = None


def frame(cmd, data):
    payload = bytes(data).replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc")
    return bytes((FEND, cmd)) + payload + bytes((FEND,))


class Decoder:
    """Drop incomplete escapes, damaged frames and overflow until the next delimiter."""

    def __init__(self):
        self.buf, self.escaped, self.active = bytearray(), False, False

    def feed(self, chunk):
        for value in chunk:
            if value == FEND:
                result = (self.buf[0], bytes(self.buf[1:])) if self.active and self.buf and not self.escaped else None
                self.buf.clear()
                self.escaped, self.active = False, True
                if result:
                    yield result
            elif self.active:
                if self.escaped:
                    self.escaped = False
                    if value not in (TFEND, TFESC):
                        self.active = False
                        continue
                    value = FEND if value == TFEND else FESC
                elif value == FESC:
                    self.escaped = True
                    continue
                if len(self.buf) >= MTU + 1:
                    self.active = False
                else:
                    self.buf.append(value)


def radio_params(freq, bandwidth, sf, cr, power):
    if (not all(type(n) is int for n in (freq, bandwidth, sf, cr, power))
            or not (863000000 <= freq <= 870000000 or 902000000 <= freq <= 928000000)
            or bandwidth not in (125000, 250000, 500000)
            or not (7 <= sf <= 12 and 5 <= cr <= 8 and 13 <= power <= 14)):
        raise messenger.UserError("Check frequency, bandwidth, SF, coding rate and TX power.")
    return [(FREQ, freq.to_bytes(4, "big")), (BW, bandwidth.to_bytes(4, "big")),
            (POWER, bytes([power])), (SF, bytes([sf])), (CR, bytes([cr]))]


class Wifi:
    @staticmethod
    def address(host):
        try:
            addr = ipaddress.IPv4Address(host)
            if not any(addr in net for net in LAN):
                raise ValueError
        except ValueError:
            raise messenger.UserError("Use your RNode's private Wi-Fi IPv4 address.") from None
        return str(addr)

    def __init__(self, host):
        self.sock = socket.create_connection((self.address(host), 7633), timeout=5)
        self.sock.settimeout(2)

    def poll(self):
        import select
        if not select.select([self.sock], [], [], 0.05)[0]:
            return b""
        chunk = self.sock.recv(2048)
        if not chunk:
            raise EOFError
        return chunk

    def write(self, data):
        self.sock.sendall(data)

    def close(self):
        self.sock.close()


class Ble:
    def __init__(self, bridge):
        self.bridge = bridge

    def poll(self):
        if not self.bridge.isOpen():
            raise EOFError
        count = self.bridge.available()
        if count <= 0:
            time.sleep(0.015)
            return b""
        return bytes(self.bridge.read(min(2048, count)))

    def write(self, data):
        self.bridge.write(data)

    def close(self):
        self.bridge.close()


class Radio(Interface):
    FIXED_MTU = True
    AUTOCONFIGURE_MTU = False

    def __init__(self, port, bitrate):
        super().__init__()
        self.name = "RNode"
        self.owner, self.port = RNS.Transport, port
        self.HW_MTU, self.bitrate, self.shared_medium = MTU, bitrate, True
        self.decoder = Decoder()
        self.lock = threading.RLock()
        self.read_lock = threading.Lock()
        self.claimed = False
        self.changed = False
        self.standby = False
        self.early = []
        # Transport.inbound owns rxb (accepted) and frxb (filtered). Keep the
        # byte count of all DATA payloads presented to it separate from both.
        self.data_received = 0
        self.local_destination = None
        self.announce_writes = 0

    def __str__(self):
        return "Messenger[RNode]"

    def expect(self, cmd, data, expected, timeout=4):
        self.port.write(frame(cmd, data))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            matched = False
            for kind, result in self.decoder.feed(self.port.poll()):
                if kind == ERROR:
                    raise messenger.UserError("RNode reported a radio error. Check the board.")
                if kind == STATE and cmd != STATE and self.changed and result != b"\x01":
                    raise messenger.UserError("Radio stopped during configuration. Check the board.")
                if kind == DATA and self.changed and result and len(self.early) < 8:
                    self.early.append(result)
                if kind == cmd:
                    if result != expected:
                        raise messenger.UserError("Unexpected board, firmware or radio readback. Check the target and settings.")
                    matched = True
            if matched:
                return
        raise messenger.UserError("RNode did not reply. Check the connection and radio state.")

    def configure(self, params):
        # Detect and confirm an idle Heltec V4 1.86 before any state changes.
        self.expect(DETECT, b"\x73", b"\x46")
        self.expect(BOARD, b"\x00", b"\x3f")
        self.expect(VERSION, b"\x00", b"\x01\x56")
        self.expect(STATE, b"\xff", b"\x00")
        self.claimed = True
        for cmd, arg in params:
            self.expect(cmd, arg, arg)
        self.changed = True
        self.expect(STATE, b"\x01", b"\x01")
        # The modem applies PA mapping and bandwidth at startup. Ask for all
        # five values again. These are firmware reports, not RF measurements.
        for cmd, arg in params:
            query = bytes(4) if cmd in (FREQ, BW) else b"\xff"
            self.expect(cmd, query, arg)
        self.online = True

    def final_init(self):
        threading.Thread(target=self.receive, daemon=True, name="RNode receive").start()

    def receive(self):
        last_reply = last_poll = time.monotonic()
        try:
            for payload in self.early:
                if self.online:
                    self.data_received += len(payload)
                    self.owner.inbound(payload, self)
            self.early.clear()
            while self.online:
                # Remote.h drops Wi-Fi clients after 6.5 s without input.
                now = time.monotonic()
                if isinstance(self.port, Wifi) and now - last_poll >= 2:
                    if now - last_reply > 6:
                        return
                    with self.lock:
                        if not self.online:
                            return
                        self.port.write(frame(DETECT, b"\x73"))
                        last_poll = now
                with self.read_lock:
                    if not self.online:
                        return
                    packets = list(self.decoder.feed(self.port.poll()))
                for kind, payload in packets:
                    if kind == DETECT and payload == b"\x46":
                        last_reply = time.monotonic()
                    if kind == ERROR or (kind == STATE and payload != b"\x01"):
                        return
                    if kind == DATA and payload and self.online:
                        self.data_received += len(payload)
                        self.owner.inbound(payload, self)
        except Exception:
            # A disconnected bridge may throw on any read. End the session
            # without passing platform exception details to the Android log.
            pass
        finally:
            self.detach()

    def process_outgoing(self, data):
        with self.lock:
            if not self.online or not 0 < len(data) <= MTU:
                return
            try:
                self.port.write(frame(DATA, data))
                self.txb += len(data)
            except Exception:
                self.detach()
                return
            # Reticulum's packet_sent also runs on some failed writes.
            # Count only successful local adapter writes of our own ordinary
            # announcements. Neither a path response nor a modem TX receipt.
            if self.local_destination is not None:
                try:
                    packet = RNS.Packet(None, data)
                    if (packet.unpack() and packet.packet_type == RNS.Packet.ANNOUNCE
                            and packet.context == RNS.Packet.NONE
                            and packet.destination_hash == self.local_destination):
                        self.announce_writes += 1
                except Exception:
                    pass  # Diagnostics must never change delivery.

    def detach(self):
        with self.lock:
            if self.detached:
                return
            self.online, self.detached = False, True
            try:
                with self.read_lock:
                    if self.changed:
                        self.expect(STATE, b"\x00", b"\x00", timeout=2.0)
                        self.standby = True
                    if self.claimed:
                        self.port.write(frame(LEAVE, b"\xff"))
            except Exception:
                pass  # Disconnection may prevent standby. It must be checked on-device.
            finally:
                try:
                    self.port.close()
                except Exception:
                    # A lost bridge can throw during close. Preserve the
                    # result of the explicit standby check for the UI.
                    pass


def _start_inbox(storageDir, displayName):
    folder = Path(storageDir)
    if not folder.is_absolute() or folder.is_symlink():
        raise messenger.UserError("Use a private application folder.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    cfg = folder / "reticulum"
    cfg.mkdir(mode=0o700, exist_ok=True)
    path = cfg / "config"
    if cfg.is_symlink() or path.is_symlink() or (path.exists() and path.read_bytes() != CONFIG):
        raise messenger.UserError("Unexpected radio profile. Preserve your identity and check the configuration.")
    if not path.exists():
        messenger._write(path, CONFIG)
    return messenger.start(str(folder), "", 0, displayName)


class _Preparation:
    """Single-process Android worker. Never request an announce from this thread."""
    def __init__(self, dest):
        self.dest = dest
        self.started = time.monotonic()
        self.cancel = threading.Event()
        self.result = None
        self.request = None
        self.thread = threading.Thread(target=self._run, name="Destination stamp", daemon=True)
        try:
            self.thread.start()
        except RuntimeError:
            # Preserve the session so Stop can still close the RNS singleton.
            self.result = ("failed", time.monotonic())

    def _run(self):
        state = "failed"
        try:
            d = self.dest
            if not self.cancel.is_set() and d._await_stamp() and d.stamp is not None:
                cached = RNS.Stamps.load_destination_stamp(d.hash, d.stamp_material(), d.target_value)
                state = "ready" if cached and cached[0] == d.stamp else "unsaved"
        except Exception:
            pass  # No profile data or upstream exception text in UI or logs.
        finally:
            if not self.cancel.is_set():
                self.result = (state, time.monotonic())

    def stop(self):
        self.cancel.set()
        deadline = time.monotonic() + 1.5
        # Stop may win the race with registration in the upstream worker.
        while self.thread.is_alive() and time.monotonic() < deadline:
            RNS.Stamps.cancel_work(self.dest.stamp_material())
            self.thread.join(.05)

    def report(self, radio):
        now = time.monotonic()
        state, end = self.result or ("working", now)
        fields = dict(stamp=state, stamp_seconds=int(end-self.started), offline=radio is None)
        if radio is not None:
            writes = radio.announce_writes
            pending = self.request is not None and self.request[0] == writes
            fields.update(announce_writes=writes, tx_bytes=radio.txb, rx_bytes=radio.data_received,
                          awaiting_write=pending and now-self.request[1] < 15,
                          write_unconfirmed=pending and now-self.request[1] >= 15)
        return fields


def _report(raw):
    result = json.loads(raw)
    if result.get("ok") and _prep is not None:
        result.update(_prep.report(_radio))
    return messenger._reply(**result)


def prepare(storageDir, displayName):
    """Start a radio profile with the exact empty interface configuration."""
    def begin():
        global _prep
        result = _start_inbox(storageDir, displayName)
        if not json.loads(result)["ok"]:
            return result
        if RNS.Transport.interfaces or _radio is not None:
            messenger.shutdown()
            raise messenger.UserError("Offline preparation requires an empty interface list.")
        _prep = _Preparation(messenger._active().dest)
        return _report(result)
    return messenger._call(begin)


def status():
    return _report(messenger.status())


def announce():
    if _radio is None or not _radio.online or _prep is None:
        return messenger._reply(ok=False, error="Radio offline.")
    state = _prep.report(_radio)
    if state["stamp"] not in ("ready", "unsaved") or state["awaiting_write"]:
        return messenger._reply(ok=False, error="Wait for preparation or the pending announcement.")
    _prep.request = (_radio.announce_writes, time.monotonic())
    return _report(messenger.announce())


def send(destination, body):
    if _radio is None or not _radio.online:
        return messenger._reply(ok=False, error="Radio offline.")
    return _report(messenger.send(destination, body))


def start_radio(storageDir, displayName, transport, freqHz, bandwidthHz, spreadingFactor, codingRate, txPower,
                prepare_stamp=False):
    def connect():
        global _radio, _prep
        if isinstance(transport, str):
            Wifi.address(transport)
        params = radio_params(freqHz, bandwidthHz, spreadingFactor, codingRate, txPower)
        result = _start_inbox(storageDir, displayName)
        if not json.loads(result)["ok"]:
            return result
        radio = port = None
        try:
            rate = spreadingFactor * (4.0 / codingRate) * bandwidthHz / (2 ** spreadingFactor)
            port = Wifi(transport) if isinstance(transport, str) else Ble(transport)
            radio = Radio(port, rate)
            radio.configure(params)
            messenger._active().rns._add_interface(radio)
            if not radio.online or radio not in RNS.Transport.interfaces:
                raise messenger.UserError("Radio connection lost during startup. Check the board and restart.")
            # A failed status can be a JSON error, without a Python exception.
            # Do not leave an enabled radio behind a failed setup screen.
            status = messenger.status()
            if json.loads(status).get("ok") is not True:
                raise messenger.UserError("Could not read Messenger status. Check storage and restart.")
            if prepare_stamp:
                dest = messenger._active().dest
                radio.local_destination = dest.hash
                _prep = _Preparation(dest)
            _radio = radio
            return _report(status) if prepare_stamp else status
        except Exception as e:
            if radio is not None:
                radio.detach()
            elif port is not None:
                port.close()
            messenger.shutdown()
            if radio is not None and radio.changed and not radio.standby:
                raise messenger.UserError("Radio off not confirmed. Check the board before restarting the app.") from None
            if isinstance(e, messenger.UserError):
                raise
            raise messenger.UserError("Could not connect to the RNode. Check the link and restart the app.") from None
    return messenger._call(connect)


def shutdown():
    if _prep is not None:
        _prep.stop()
    result = json.loads(messenger.shutdown())
    if _radio is not None:
        _radio.detach()
        result["standby_confirmed"] = _radio.standby
    return messenger._reply(**result)
