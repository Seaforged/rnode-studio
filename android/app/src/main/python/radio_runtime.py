"""Opt-in single RNode interface for the Android client, pinned to RNS 1.6.2.

Java provides a bonded BLE UART with notifications already enabled. Direct
Wi-Fi uses a raw KISS TCP connection on a private LAN. On Android each Wi-Fi
socket is bound to the one network connection the user approved. Neither
transport is a Reticulum TCPServerInterface. No persistent radio
configuration is written.
"""
import hashlib
import ipaddress
import json
import re
import socket
import threading
import time
import weakref
from pathlib import Path

import messenger
import RNS
from RNS.Interfaces.Interface import Interface

DATA, FREQ, BW, POWER, SF, CR, STATE = range(7)
DETECT, LEAVE, BOARD, VERSION, ERROR = 8, 10, 0x47, 0x50, 0x90
STAT_RSSI, STAT_SNR = 0x23, 0x24
DEVICE_HASH = 0x56
BONDED = object()  # Reopen only the original Java-selected bonded device.
# Some V4 builds have a zero-initialised MAC in this digest. Do not pin
# blank signature slots. This is a mix-up check, not authentication.
BLANK_HASHES = (bytes(32), b"\xff"*32) + tuple(
    hashlib.sha256(bytes(6) + bytes([n])*128).digest() for n in (0, 255))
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
        self._signal = None

    def feed(self, chunk):
        for kind, payload, _ in self.tagged(chunk):
            yield kind, payload

    def tagged(self, chunk):
        """Flag DATA immediately preceded by valid RSSI and SNR reports.

        A pair describes modem framing only. Never infer the sender or drop
        packets based on these optional reports. Retain no signal values.
        """
        for value in chunk:
            if value == FEND:
                if not self.active or self.escaped:
                    self._signal = None
                result = (self.buf[0], bytes(self.buf[1:])) if self.active and self.buf and not self.escaped else None
                self.buf.clear()
                self.escaped, self.active = False, True
                if result:
                    kind, data = result
                    paired = kind == DATA and self._signal == STAT_SNR
                    if len(data) == 1 and kind == STAT_RSSI:
                        self._signal = STAT_RSSI
                    elif len(data) == 1 and kind == STAT_SNR and self._signal == STAT_RSSI:
                        self._signal = STAT_SNR
                    else:
                        self._signal = None
                    yield kind, data, paired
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


class Unrouted(OSError):
    """No socket was connected: the approved Wi-Fi connection is missing or gone."""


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

    def __init__(self, host, route=None, *, retry_until=None, wake_grant=0):
        addr = self.address(host)
        if route is None:
            # Host tools and tests only. The Android host always passes itself.
            # A private address alone says nothing about which network answers.
            if RNS.vendor.platformutils.is_android():
                raise Unrouted("No approved Wi-Fi network.")
            self.sock = socket.create_connection((addr, 7633), timeout=5)
        else:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                # Android routes a socket by the network bound before connect.
                # A lost or replaced network binds nothing, so nothing is dialed.
                if not route.bindWifi(sock.fileno()):
                    raise Unrouted("The approved Wi-Fi network is not connected.")
                timeout = 5
                if retry_until is not None:
                    # Binding and permission checks can cross the deadline or
                    # a foreground Stop. Never start a fresh five-second wait.
                    if not route.canReconnect() or (wake_grant and not route.canWakeWifi(wake_grant)):
                        raise Unrouted("Wi-Fi retry no longer allowed.")
                    timeout = min(timeout, retry_until - route.elapsedSeconds())
                    if timeout <= 0:
                        raise TimeoutError("Wi-Fi retry expired during network binding.")
                sock.settimeout(timeout)
                sock.connect((addr, 7633))
                if retry_until is not None and route.elapsedSeconds() >= retry_until:
                    raise TimeoutError("Wi-Fi retry expired while connecting.")
            except BaseException:
                sock.close()
                raise
            self.sock = sock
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


def _ble_probe_denial(port, radio):
    """Only report a matching write callback before any radio settings on this link."""
    if isinstance(port, Ble) and radio is not None and not radio.claimed:
        try:
            if port.bridge.writeNotPermitted() is True:
                return ("Bluetooth connected, but the board check was denied (status 3). "
                        "Check the selected RNode and its pairing.")
        except Exception:
            pass  # Missing or unavailable bridge detail. Never infer bond state from an exception.
    return None


class _DirectAttempt:
    """One submitted Direct packet. Retain no body, peer, packet or socket."""
    def __init__(self, radio):
        self.radio = radio
        self.generation = radio.reconnects
        self.ident = None
        self.packet_ref = None
        self.settled = self.lost = False

    def interrupted(self):
        # Called under the inbox lock. Never acquire the radio lock from a
        # router callback: recovery obtains these locks in the other order.
        if not self.radio.online or self.radio.reconnects != self.generation:
            self.lost = True
        return self.lost

    def submitted(self, inbox, msg, ident):
        # Called only after a successful handoff, under messenger._actions.
        # A resource has its own transfer threads. Do not broaden recovery
        # to that case or to multiple concurrent sends.
        kind = inbox.L.LXMessage
        with messenger._lock:
            self.radio.attempt = None
            if (msg.method == kind.DIRECT and msg.representation == kind.PACKET
                    and msg.signature_validated and msg.source_hash == inbox.dest.hash
                    and msg.hash.hex() == ident and not msg.defer_stamp
                    and not any(row["state"] == "queued" and row["id"] != ident for row in inbox.rows)):
                self.ident = ident
                self.packet_ref = weakref.ref(msg)
                self.radio.attempt = self

    def matches_path_request(self, raw):
        """Recognize only RNS 1.6.2's local stamped lookup for this Direct send.

        Called by the writer under the radio lock. Never wait on the inbox
        or the router here. Recovery rechecks the live queue before dialing.
        """
        radio, transport = self.radio, RNS.Transport
        try:
            if (len(raw) != 3 + RNS.Identity.TRUNCATED_HASHLENGTH // 8 + transport.PR_STAMPED_LENGTH
                    or raw[0] != (RNS.Destination.PLAIN << 2 | RNS.Packet.DATA) or raw[1] != 0
                    or radio.attempt is not self or radio.reconnects != self.generation
                    or self.settled or self.lost or radio.uncertain_send or radio.detached
                    or transport.USE_OUTBOUND_QUEUE or list(transport.interfaces) != [radio]
                    or radio.ifac_identity is not None):
                return False
            msg = self.packet_ref()
            if (msg is None or msg.state != msg.OUTBOUND or msg.method != msg.DIRECT
                    or msg.representation != msg.PACKET or msg.resource_representation is not None
                    or not msg.signature_validated or msg.defer_stamp
                    or msg.message_id != msg.hash or msg.hash.hex() != self.ident):
                return False
            packet = RNS.Packet(None, raw)
            if (not packet.unpack() or packet.context != RNS.Packet.NONE
                    or packet.destination_hash != transport.pr_destination_hash):
                return False
            target, origin, _, extension = transport.parse_path_request(packet.data)
            return (target == msg.destination_hash and origin == transport.identity.hash
                    and extension.startswith(bytes([RNS.Identity.EXTPAYLOADMARKER, 0])))
        except Exception:
            return False  # Unknown layouts and incomplete state use ordinary DATA rules.

    def cancel_offline_retry(self, inbox, packet):
        """End only our own undeliverable BLE retry, never a live transfer."""
        radio, router, kind = self.radio, inbox.router, inbox.L.LXMessage
        if (radio.reconnect_target is not BONDED or radio.online or radio.detached
                or radio.attempt is not self or radio.reconnects != self.generation
                or self.settled or radio.retry_cancelled or self.packet_ref() is not packet
                or RNS.Transport.USE_OUTBOUND_QUEUE or list(RNS.Transport.interfaces) != [radio]
                or packet.state != kind.OUTBOUND or packet.method != kind.DIRECT
                or packet.representation != kind.PACKET or packet.resource_representation is not None
                or not packet.signature_validated or packet.source_hash != inbox.dest.hash
                or packet.defer_stamp or packet.message_id != packet.hash):
            return
        # A packet waiting for a proof stays SENDING. On timeout LXMF tears
        # its link down before returning it to OUTBOUND. A subsequent attempt
        # may already be establishing another link. Never interrupt either.
        for links in (router.direct_links.copy().values(), router.backchannel_links.copy().values(),
                      list(RNS.Transport.pending_links), list(RNS.Transport.active_links)):
            if any(getattr(link, "status", None) != RNS.Link.CLOSED for link in links):
                return
        # LXMF 0.9.4 sees outbound_processing_lock held and defers removal
        # and the failure callback until its next sweep. Never pop the queue
        # here or take a cancellation request as permission to dial.
        if packet.state == kind.OUTBOUND:
            router.cancel_outbound(packet.message_id)
            radio.retry_cancelled = packet.state == kind.CANCELLED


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
        # The receive worker publishes a single immutable snapshot. Keep no
        # packet contents or identities. TX runs on a separate writer.
        self._rx = (0, 0, 0, 0, 0, 0, (), 0, 0)
        self.local_destination = None
        self.announce_writes = 0
        self.reconnect_target = self.fingerprint = self.foreground = self.route = None
        self.reconnects = self.retry_until = self.next_try = self.attempts = 0
        self.loss_detected = 0
        self.first_dial_ms = 0
        self.retry_cancelled = False
        self.last_recovery = (0, 0)  # session only, elapsed time including suspend
        self.reconnect_error = ""
        self.recovering = False
        self.wake_grant = 0
        self.late_attempt = 0
        self.wake_used = False
        self.uncertain_send = False
        self.ble_skipped_frame = False
        self.ble_lookup_loss = False
        self.wait_for_packet = False
        self.attempt = None
        self.params = ()
        # When the newest answered local request was written, and the time
        # that passed in gaps of six seconds or more between such requests.
        self.heard = self.unchecked = 0.0

    def __str__(self):
        return "Messenger[RNode]"

    def expect(self, cmd, data, expected, timeout=4, *, until=None):
        if until is not None and self.recovering and not self._allowed():
            raise messenger.UserError("Reconnect interrupted. Check radio standby.")
        if until is not None and time.monotonic() >= until:
            raise messenger.UserError("Radio setup timed out. Check the connection.")
        self.port.write(frame(cmd, data))
        deadline = time.monotonic() + timeout
        if until is not None:
            deadline = min(deadline, until)
        while time.monotonic() < deadline:
            matched = False
            for kind, result, paired in self.decoder.tagged(self.port.poll()):
                if kind == ERROR:
                    raise messenger.UserError("RNode reported a radio error. Check the board.")
                if kind == STATE and cmd != STATE and self.changed and result != b"\x01":
                    raise messenger.UserError("Radio stopped during configuration. Check the board.")
                if kind == DATA and self.changed and result and len(self.early) < 8:
                    self.early.append((result, paired))
                if kind == cmd:
                    if cmd == DEVICE_HASH and expected is None:
                        if len(result) != 32 or result in BLANK_HASHES:
                            raise messenger.UserError("No usable board fingerprint. Connect without automatic recovery.")
                        expected = result
                    if result != expected:
                        if cmd == DEVICE_HASH:
                            raise messenger.UserError("Different RNode detected. No radio settings sent.")
                        if cmd == STATE and data == b"\xff" and result == b"\x01":
                            raise messenger.UserError("Radio already active. Stop its current session and verify standby before reconnecting.")
                        raise messenger.UserError("Unexpected board, firmware or radio readback. Check the target and settings.")
                    matched = True
            if matched and (until is None or time.monotonic() < until):
                return expected
        if until is not None and time.monotonic() >= until:
            raise messenger.UserError("Radio setup timed out. Check the connection.")
        raise messenger.UserError("RNode did not reply. Check the connection and radio state.")

    def configure(self, params, reconnect_target=None):
        # Detect and confirm an idle Heltec V4 1.86 before any state changes.
        # Share one budget across all steps. A write already in progress
        # has its own transport timeout. Standby gets an independent attempt.
        until = time.monotonic() + 30
        if self.recovering:
            until = time.monotonic() + min(12, self.retry_until - self._elapsed())
        self.expect(DETECT, b"\x73", b"\x46", until=until)
        self.expect(BOARD, b"\x00", b"\x3f", until=until)
        self.expect(VERSION, b"\x00", b"\x01\x56", until=until)
        self.expect(STATE, b"\xff", b"\x00", until=until)
        if reconnect_target is not None:
            self.fingerprint = self.expect(DEVICE_HASH, b"\x01", self.fingerprint, until=until)
            self.reconnect_target, self.params = reconnect_target, tuple(params)
        if self.recovering and not self._allowed():
            raise messenger.UserError("Reconnect interrupted.")
        self.claimed = True
        for cmd, arg in params:
            self.expect(cmd, arg, arg, until=until)
        self.changed = True
        self.expect(STATE, b"\x01", b"\x01", until=until)
        # The modem applies PA mapping and bandwidth at startup. Ask for all
        # five values again. These are firmware reports, not RF measurements.
        asked = self._elapsed()
        for cmd, arg in params:
            query = bytes(4) if cmd in (FREQ, BW) else b"\xff"
            self.expect(cmd, query, arg, until=until)
        self._checked(asked)
        self.online = True

    def _checked(self, asked):
        # A local reply proves the link no later than its request. Android's
        # elapsed clock counts sleep, so a reply read after waking stays old.
        # A gap says only that nothing was checked. It counts no messages.
        if self.heard and asked - self.heard >= 6:
            self.unchecked += asked - self.heard
        self.heard = asked

    def final_init(self):
        threading.Thread(target=self.receive, daemon=True, name="RNode receive").start()

    def _inbound(self, payload, paired=False):
        # RNS 1.6.2 updates rxb or frxb synchronously. Never increment either
        # here or attribute unrelated changes to the current frame.
        size = len(payload)
        before = self.rxb, self.frxb
        try:
            self.owner.inbound(payload, self)
        finally:
            total, frames, accepted, filtered, short, short_bytes, recent, signals, short_signals = self._rx
            delta = self.rxb - before[0], self.frxb - before[1]
            if delta == (size, 0):
                accepted += size
            elif delta == (0, size):
                filtered += size
            if size < RNS.Reticulum.HEADER_MINSIZE:
                short += 1
                short_bytes += size
                short_signals += paired
            self._rx = (total + size, frames + 1, accepted, filtered, short, short_bytes,
                        recent[-11:] + (size,), signals + paired, short_signals)

    def traffic(self):
        total, frames, accepted, filtered, short, short_bytes, recent, signals, short_signals = self._rx
        restored, duration = self.last_recovery
        return dict(tx_bytes=self.txb, rx_bytes=total, rx_frames=frames, rx_lengths=recent,
                    restored_at_ms=restored, recovery_ms=duration,
                    rx_accepted=accepted, rx_filtered=filtered, rx_unclassified=total-accepted-filtered,
                    short_frames=short, short_bytes=short_bytes,
                    rx_with_signal=signals, short_with_signal=short_signals,
                    reconnecting=bool(self.retry_until), reconnects=self.reconnects,
                    reconnect_attempts=self.attempts,
                    first_dial_ms=self.first_dial_ms, retry_cancelled=self.retry_cancelled,
                    reconnect_error=self.reconnect_error, ble_skipped_frame=self.ble_skipped_frame,
                    ble_lookup_loss=self.ble_lookup_loss,
                    wifi_wake_attempt=self.wake_used,
                    link_heard_ms=round(self.heard * 1000), link_gap_ms=round(self.unchecked * 1000))

    def receive(self):
        last_poll = time.monotonic()
        # Heartbeats not yet answered, oldest first: when each was written, on
        # this loop's clock and on the one that counts sleep.
        pending = []
        transient = False
        missed_reply = False
        reason = ""
        try:
            for payload, paired in self.early:
                if self.online:
                    self._inbound(payload, paired)
            self.early.clear()
            while self.online:
                # DETECT is local to the modem. An open GATT handle alone
                # cannot prove its UART is still responding. The Wi-Fi host
                # also needs activity within Remote.h's 6.5 s idle limit.
                now = time.monotonic()
                if pending and now - pending[0][0] >= 6:
                    missed_reply = True
                    transient = True
                    return
                if isinstance(self.port, (Ble, Wifi)) and now - last_poll >= 2:
                    with self.lock:
                        if not self.online:
                            return
                        before = self._elapsed()
                        try:
                            self.port.write(frame(DETECT, b"\x73"))
                        except Exception:
                            # A GATT loss can first surface on a local heartbeat.
                            # Failed message writes always take the terminal path.
                            transient = True
                            return
                        last_poll = time.monotonic()
                        pending.append((last_poll, before))
                with self.read_lock:
                    if not self.online:
                        return
                    try:
                        chunk = self.port.poll()
                    except (EOFError, OSError):
                        transient = True
                        return
                    except Exception:
                        if isinstance(self.port, Ble):
                            reason = "Bluetooth read failed."
                        return
                    packets = list(self.decoder.tagged(chunk))
                for kind, payload, paired in packets:
                    if kind == DETECT and payload == b"\x46" and pending:
                        # DETECT replies carry no number. Assume one ordered reply per request.
                        # One closes the oldest open heartbeat only. A reply left in
                        # a buffer through a sleep then belongs to the earlier check.
                        self._checked(pending.pop(0)[1])
                    if kind == ERROR or (kind == STATE and payload != b"\x01"):
                        if isinstance(self.port, Ble):
                            reason = "The radio reported an error." if kind == ERROR else "The radio left its active state."
                        return
                    if kind == DATA and payload and self.online:
                        self._inbound(payload, paired)
        except Exception:
            # A disconnected bridge may throw on any read. End the session
            # without passing platform exception details to the Android log.
            pass
        finally:
            with self.lock:
                if transient and self.online and self.reconnect_target is BONDED:
                    # A confirmed loss or an unanswered local DETECT can allow a retry.
                    # A closed port alone (including overflow) is insufficient.
                    transient = False
                    try:
                        if missed_reply:
                            self.port.bridge.noteMissingHeartbeat()
                        transient = self.port.bridge.canRecoverLink()
                        if not transient:
                            # Fixed local messages only. Never expose exception details.
                            self.reconnect_error = str(self.port.bridge.failureReason())
                    except Exception:
                        self.reconnect_error = "Could not verify Bluetooth link state."
                if transient and self.reconnect_target and self.online:
                    now = self._elapsed()
                    self.loss_detected = now
                    self.first_dial_ms, self.retry_cancelled = 0, False
                    self.retry_until, self.next_try, self.attempts = now + 120, now + 8, 0
                    self.wake_grant = self._wake_grant()
                    self._close_port()
                else:
                    if reason and self.online:
                        self.reconnect_error = reason
                    self.detach()

    def process_outgoing(self, data):
        port = self.port
        if not self.online:
            return  # Do not let a caller wait through recovery and write to the new socket.
        with self.lock:
            if not self.online or self.port is not port or not 0 < len(data) <= MTU:
                return
            lookup = False
            try:
                encoded = frame(DATA, data)
                if self.wait_for_packet and self.reconnect_target is BONDED and isinstance(port, Ble):
                    attempt = self.attempt
                    lookup = attempt is not None and attempt.matches_path_request(data)
                    accepted = (port.bridge.writePathRequestIfConnected(encoded) if lookup
                                else port.bridge.writeDataIfConnected(encoded))
                    if accepted is False:
                        # Drop the control request or wholly unsubmitted DATA.
                        # Only receive may arm recovery after the same loss.
                        if lookup:
                            self.ble_lookup_loss = True
                        else:
                            self.ble_skipped_frame = True
                        return
                    if accepted is not True:
                        raise OSError("Missing Bluetooth write result.")
                else:
                    port.write(encoded)
                self.txb += len(data)
            except Exception:
                if isinstance(port, Ble):
                    self.reconnect_error = ("Bluetooth route lookup failed. Check delivery before resending."
                                            if lookup else "Bluetooth data write failed. Check delivery before resending.")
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
            self.detached, self.retry_until = True, 0
            self._close_port()

    def _close_port(self):
        self.online = False
        if self.port is not None:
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
                self.port = None

    def _wake_grant(self):
        # Only an opted-in Android Wi-Fi session can carry its original
        # grant across a suspension. BLE and the host tools have no grant.
        if self.route is not None and not self.wake_used and not self.uncertain_send:
            try:
                return self.route.wifiWakeGrant()
            except Exception:
                pass
        return 0

    def _allowed(self):
        if self.late_attempt:
            # canWakeWifi includes the network check and revalidates the exact
            # grant after it. A plain foreground check could outlive that grant.
            permitted = self.foreground.canWakeWifi(self.late_attempt)
        else:
            permitted = self.foreground is None or self.foreground.canReconnect()
        return permitted and self._elapsed() < self.retry_until

    def _elapsed(self):
        # Android's elapsedRealtime also counts time spent suspended.
        return self.foreground.elapsedSeconds() if self.foreground is not None else time.monotonic()

    @staticmethod
    def _idle(attempt=None):
        """True if idle, None for bounded polling, False if unsafe.

        Only True permits a dial, configuration or adoption. Never terminate a
        Reticulum link or treat stale links as closed to expedite recovery.
        """
        # Called under messenger._actions. The UI's unconfirmed label alone
        # does not drain LXMF. Fail closed even between stamp and dispatch.
        inbox = messenger._active()
        router = inbox.router
        if not router.stamp_gen_lock.acquire(False):
            return None if attempt is not None else False
        try:
            if not router.outbound_processing_lock.acquire(False):
                return None if attempt is not None else False
            try:
                with messenger._lock:
                    if inbox.storage_error or inbox.held or router.pending_deferred_stamps:
                        return False
                    if attempt is not None and (not attempt.settled or router.pending_outbound):
                        # Never remove or resubmit an LXMF message ourselves.
                        # The display copy becomes unconfirmed *before* the
                        # router has stopped using the original packet. After
                        # settlement and drain, history may rotate out normally.
                        row = next((x for x in inbox.rows if x["id"] == attempt.ident and x["outgoing"]), None)
                        if (row is None or any(x["state"] == "queued" and x is not row for x in inbox.rows)
                                or len(router.pending_outbound) != 1
                                or router.pending_outbound[0].hash.hex() != attempt.ident):
                            return False
                        states = ("delivered", "unconfirmed", "failed") if attempt.settled else ("queued",)
                        if row["state"] not in states:
                            return False
                        # Even an early proof can precede queue removal.
                        attempt.lost = True
                        attempt.cancel_offline_retry(inbox, router.pending_outbound[0])
                        return None
                    if any(row["state"] == "queued" for row in inbox.rows) or router.pending_outbound:
                        return False
                    # Closed references can survive until another dispatch.
                    for link in list(router.direct_links.copy().values()) + list(RNS.Transport.pending_links):
                        if getattr(link, "status", None) != RNS.Link.CLOSED:
                            return False
                    waiting = False
                    for link in list(router.backchannel_links.copy().values()) + list(RNS.Transport.active_links):
                        state = getattr(link, "status", None)
                        if state == RNS.Link.CLOSED:
                            continue
                        if (state not in (RNS.Link.ACTIVE, RNS.Link.STALE)
                                or getattr(link, "initiator", None) is not False
                                or getattr(link, "owner", None) is not inbox.dest
                                or link.incoming_resources or link.outgoing_resources or link.pending_requests):
                            return False
                        waiting = True
                    return None if waiting else True
            finally:
                router.outbound_processing_lock.release()
        finally:
            router.stamp_gen_lock.release()

    def _retry_permitted(self, pending_grant):
        if self._allowed():
            return True
        if self.late_attempt:
            raise messenger.UserError("Wi-Fi wake attempt cancelled.")
        # Android can block access during either capability query before the
        # first dial. Only that restriction can preserve the original grant.
        # A different session, opt-out or an unavailable route alone cannot.
        if pending_grant and pending_grant == self._wake_grant() and self.route.wifiBlocked():
            self.wake_grant = pending_grant
        return False

    def _recover(self):
        # The Activity or an explicitly opted-in service may drive status.
        # Recheck permission as setup proceeds, including after bridge open.
        # Keep this interface registered so learned paths stay valid.
        with messenger._actions, self.lock:
            if not self.retry_until or self.detached or self.online:
                return
            now = self._elapsed()
            pending_grant = 0
            if now >= self.next_try and not self.attempts and self.wake_grant:
                # A delayed first poll or a continuous Android access block
                # can consume the whole window without one eligible dial.
                # Any ordinary opportunity permanently ends this exception.
                grant = self.wake_grant
                try:
                    if grant == self._wake_grant():
                        if self.route.wifiBlocked():
                            return
                        if now < self.retry_until:
                            pending_grant = grant
                        elif self.route.deferWifiWake(grant):
                            # Preserve the original grant through late Android maintenance polls.
                            return
                        elif self.route.canWakeWifi(grant):
                            # Reserve this window. Only entering the adapter counts as an attempt.
                            self.late_attempt = grant
                            self.retry_until = now + 12
                        elif (self.route.wifiBlocked() or self.route.deferWifiWake(grant)) and grant == self._wake_grant():
                            # Access or visibility changed inside the slow eligibility query.
                            # Keep the original expiry until an eligible poll.
                            return
                except Exception:
                    pass  # No extension if the host cannot verify the grant.
                self.wake_grant = 0
            if now >= self.retry_until or self.attempts >= 6:
                # Android may not schedule a single eligible poll during sleep.
                # Count calls to the adapter, excluding skipped polls.
                if not self.attempts:
                    self.reconnect_error = "Reconnect window expired before any attempt."
                else:
                    unit = "attempt" if self.attempts == 1 else "attempts"
                    self.reconnect_error = f"Reconnect ended after {self.attempts} unsuccessful {unit}."
                self.detach()
                return
            port = candidate = None
            stage = "checking the session"
            try:
                if now < self.next_try or not self._retry_permitted(pending_grant):
                    return
                if self.wait_for_packet and self.uncertain_send:
                    raise messenger.UserError("Send handoff unconfirmed. Check delivery before resending.")
                attempt = self.attempt if self.wait_for_packet else None
                idle = self._idle(attempt) if attempt is not None else self._idle()
                if idle is None and (self.reconnect_target is not BONDED or attempt is not None) and not self.uncertain_send:
                    # A submitted packet or quiet inbound link is still draining.
                    # Poll without dialing or extending the original deadline.
                    return
                if not idle:
                    raise messenger.UserError("Session was busy. Check delivery before resending.")
                if not self._retry_permitted(pending_grant):
                    return
                stage = "opening the radio link"
                if not self.attempts:
                    self.first_dial_ms = round((now - self.loss_detected) * 1000)
                if self.late_attempt:
                    self.wake_used = True
                self.attempts += 1
                self.next_try = now + min(24, 4 << self.attempts)
                if self.reconnect_target is BONDED:
                    # Same elapsedRealtime clock as _elapsed(). Carry the original
                    # deadline through GATT setup, including time spent asleep.
                    until_ms = round(self.retry_until * 1000)
                    bridge = self.foreground.reopenBonded(until_ms)
                    if bridge is None:
                        if round(self._elapsed() * 1000) >= until_ms:
                            raise messenger.UserError("Reconnect window expired during Bluetooth setup.")
                        return
                    port = Ble(bridge)
                else:
                    try:
                        target, route = self.reconnect_target, self.route
                        port = Wifi(target) if route is None else Wifi(
                            target, route, retry_until=self.retry_until, wake_grant=self.late_attempt)
                    except OSError:
                        if self.late_attempt:
                            raise messenger.UserError("Wi-Fi wake attempt failed. Check the connection.") from None
                        if self._elapsed() >= self.retry_until:
                            raise messenger.UserError("Reconnect window expired during Wi-Fi setup.") from None
                        return  # Only retry an unavailable socket, never a failed configuration.
                stage = "checking the board"
                candidate = Radio(port, self.bitrate)
                candidate.recovering = True
                candidate.retry_until = self.retry_until
                candidate.late_attempt = self.late_attempt
                candidate.fingerprint, candidate.foreground = self.fingerprint, self.foreground
                candidate.configure(self.params, self.reconnect_target)
                stage = "restoring the session"
                if not self._idle() or not self._allowed():
                    raise messenger.UserError("Session changed during recovery.")
                restored = self._elapsed()
                if restored >= self.retry_until:
                    raise messenger.UserError("Reconnect window expired during setup.")
                self.port, candidate.port = candidate.port, None
                self.decoder, self.early = candidate.decoder, candidate.early
                self.standby, self.online = False, True
                self._checked(candidate.heard)
                self.final_init()
                self.retry_until = self.late_attempt = 0
                self.last_recovery = (round(restored * 1000), round((restored - self.loss_detected) * 1000))
                self.reconnects += 1
                self.attempt = None
                return
            except messenger.UserError as exc:
                self.reconnect_error = str(exc)
            except Exception:
                # Report only fixed stages. Socket errors can contain private network details.
                if candidate is not None and candidate.claimed and not candidate.online:
                    stage = "configuring the board"
                self.reconnect_error = _ble_probe_denial(port, candidate) or f"Reconnect failed while {stage}."
            if candidate is not None:
                candidate.detach()
                self.standby = candidate.standby
            elif port is not None:
                port.close()
            self.detach()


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
        if self.thread.is_alive():
            raise TimeoutError("Stamp worker still active after cancellation")

    def report(self, radio):
        now = time.monotonic()
        state, end = self.result or ("working", now)
        fields = dict(stamp=state, stamp_seconds=int(end-self.started), offline=radio is None)
        if radio is not None:
            writes = radio.announce_writes
            pending = self.request is not None and self.request[0] == writes
            fields.update(radio.traffic(), announce_writes=writes,
                          awaiting_write=pending and now-self.request[1] < 15,
                          write_unconfirmed=pending and now-self.request[1] >= 15)
        return fields


def _history_rows(result):
    """Check the whole map against the engine view before any display changes."""
    evidence = result["history_rows"]
    messages = result.get("messages")
    if (result.get("history") != "unsaved" or type(result.get("ok")) is not bool
            or (result["ok"] and not (isinstance(result.get("warning"), str) and result["warning"]))
            or not isinstance(messages, list) or len(messages) > messenger.MAX_HISTORY
            or not isinstance(evidence, dict) or evidence.keys() != {"version", "by_id"}
            or type(evidence["version"]) is not int or evidence["version"] != 1):
        return None
    by_id = evidence["by_id"]
    if not isinstance(by_id, dict) or len(by_id) > len(messages):
        return None
    states = {}
    for row in messages:
        if not isinstance(row, dict) or type(row.get("outgoing")) is not bool:
            return None
        ident = row.get("id")
        allowed = ("queued", "delivered", "failed", "unconfirmed") if row["outgoing"] else ("received",)
        if (not isinstance(ident, str) or not re.fullmatch("[0-9a-f]{64}", ident)
                or ident in states or row.get("state") not in allowed):
            return None
        states[ident] = row["state"]
    for ident, entry in by_id.items():
        if (ident not in states or not isinstance(entry, dict) or entry.keys() != {"state", "storage"}
                or entry["state"] != states[ident]
                or entry["storage"] not in ("matched", "different", "absent", "unknown")):
            return None
    return by_id


def _radio_reply(result):
    # Never requeue a send. Only a late LXMF receipt can update history.
    # A link can drop after traffic() sampled the old retry flag. Use the same
    # observation for both fields so a transient loss cannot retire the service.
    # A fallback reply without radio counters must remain a partial status.
    retrying = bool(getattr(_radio, "retry_until", 0))
    detached = getattr(_radio, "detached", False)
    result = result.copy()
    by_id = None
    if "history_rows" in result:
        by_id = _history_rows(result)
        if by_id is None:
            del result["history_rows"]
    if (result.get("ok") or result.get("history") == "unsaved") and (detached or retrying):
        result["connected"] = False
        if "reconnecting" in result:
            result["reconnecting"] = retrying and not detached
        if by_id is not None:
            by_id = by_id.copy()
            result["history_rows"] = dict(version=1, by_id=by_id)
        messages = result.get("messages")
        if isinstance(messages, list):
            result["messages"] = messages.copy()
            for index, row in enumerate(messages):
                if isinstance(row, dict) and row.get("outgoing") is True and row.get("state") == "queued":
                    result["messages"][index] = dict(row, state="unconfirmed")
                    # A radio observation says nothing about what reached disk.
                    if by_id is not None and row["id"] in by_id:
                        by_id[row["id"]] = dict(state="unconfirmed", storage="unknown")
    return messenger._reply(**result)


def _report(raw):
    result = json.loads(raw)
    if result.get("ok") and _prep is not None:
        result.update(_prep.report(_radio))
    return _radio_reply(result)


def _startup(raw, *, direct=False, radio=None):
    """The shared engine is single-use once RNS initialization has begun."""
    result = json.loads(raw)
    if result.get("ok"):
        return raw
    result["restart_required"] = messenger._started
    if direct:
        if radio is None or not radio.claimed:
            result["error"] += " No radio settings were sent."
        elif not radio.changed:
            result["error"] += " No radio start command was sent."
        else:
            result["standby_confirmed"] = radio.standby is True
            if result["standby_confirmed"]:
                result["error"] += " Radio standby confirmed."
            else:
                result["error"] += " Radio off not confirmed. Check standby on the board."
    return messenger._reply(**result)


def start(storageDir, host, port, displayName):
    return _startup(messenger.start(storageDir, host, port, displayName))


def _stop_engine():
    try:
        result = json.loads(messenger.shutdown())
        if isinstance(result, dict) and type(result.get("ok")) is bool:
            return result
    except Exception:
        pass
    return dict(ok=False, cleanup="failed", error=_INCOMPLETE)


_INCOMPLETE = "Shutdown incomplete. Check message history after reopening."


def _failed_start(reason, close_failed=False):
    # Preserve the connection diagnosis. The setup UI reads error, so
    # surface separate shutdown facts there as well as on the wire.
    stop = _stop_engine()
    result = dict(ok=False)
    history = stop.get("history")
    if history in ("unsaved", "unverified"):
        result["history"] = history
        reason += f" Stopped with {history} history. Check storage before restarting."
    if close_failed or stop.get("cleanup") == "failed" or (not stop["ok"] and "history" not in result):
        result["cleanup"] = "failed"
        reason += " " + _INCOMPLETE
    return messenger._reply(error=reason, **result)


def prepare(storageDir, displayName):
    """Start a radio profile with the exact empty interface configuration."""
    def begin():
        global _prep
        result = _start_inbox(storageDir, displayName)
        if not json.loads(result)["ok"]:
            return result
        if RNS.Transport.interfaces or _radio is not None:
            return _failed_start("Offline preparation requires an empty interface list.")
        _prep = _Preparation(messenger._active().dest)
        return _report(result)
    return _startup(messenger._call(begin))


def status():
    if getattr(_radio, "retry_until", 0):
        _radio._recover()
    return _report(messenger.status())


def announce():
    if _radio is None or not _radio.online or _prep is None:
        return messenger._reply(ok=False, error="Radio offline.")
    state = _prep.report(_radio)
    if state["stamp"] not in ("ready", "unsaved") or state["awaiting_write"]:
        return messenger._reply(ok=False, error="Wait for preparation or the pending announcement.")
    _prep.request = (_radio.announce_writes, time.monotonic())
    return _report(messenger.announce())


def send(destination, body, retry_id=None):
    if _radio is None or not _radio.online:
        return messenger._reply(ok=False, error="Radio offline.")
    options = {} if retry_id is None else {"retry_id": retry_id}
    if getattr(_radio, "wait_for_packet", False):
        options["radio_attempt"] = _DirectAttempt(_radio)
    raw = messenger.send(destination, body, **options)
    try:
        if json.loads(raw).get("warning"):
            # LXMF may have taken a message despite a failed handoff.
            _radio.uncertain_send = True
        return _report(raw)
    except Exception:
        # Optional radio counters must never turn a submitted message into a retry.
        result = json.loads(raw)
        if result.get("ok"):
            result.setdefault("warning", "Radio counters unavailable. Check the conversation before resending.")
        return _radio_reply(result)


def set_discovery(enabled):
    """Switch the engine's passive list of heard addresses. Nothing is written to the board."""
    return _report(messenger.set_discovery(enabled))


def request_peer_path(destination, refresh=False):
    """One explicit route lookup. Like Send it needs the radio, and it carries no text."""
    if _radio is None or not _radio.online:
        return messenger._reply(ok=False, error="Radio offline.")
    return _report(messenger.request_peer_path(destination, refresh))


def start_radio(storageDir, displayName, transport, freqHz, bandwidthHz, spreadingFactor, codingRate, txPower,
                prepare_stamp=False, reconnect=False, foreground=None, direct_preview=False):
    radio = None

    def connect():
        global _radio, _prep
        nonlocal radio
        if isinstance(transport, str):
            Wifi.address(transport)
        params = radio_params(freqHz, bandwidthHz, spreadingFactor, codingRate, txPower)
        result = _start_inbox(storageDir, displayName)
        if not json.loads(result)["ok"]:
            return result
        port = None
        try:
            rate = spreadingFactor * (4.0 / codingRate) * bandwidthHz / (2 ** spreadingFactor)
            # The Android host is also the Wi-Fi route. Host tools pass none.
            route = foreground if isinstance(transport, str) else None
            if isinstance(transport, str):
                port = Wifi(transport) if route is None else Wifi(transport, route)
            else:
                port = Ble(transport)
            radio = Radio(port, rate)
            radio.foreground, radio.route = foreground, route
            # Even Connect once needs an honest status on loss. Only the
            # opt-in reconnect_target below can authorize a recovery window.
            radio.wait_for_packet = bool(direct_preview)
            target = transport if isinstance(transport, str) else BONDED
            radio.configure(params, target if reconnect else None)
            messenger._active().rns._add_interface(radio)
            if not radio.online or radio not in RNS.Transport.interfaces:
                raise messenger.UserError("Radio connection lost during startup. Check the board.")
            # A failed status can be a JSON error, without a Python exception.
            # Do not leave an enabled radio behind a failed setup screen.
            status = messenger.status()
            if json.loads(status).get("ok") is not True:
                raise messenger.UserError("Could not read Messenger status. Check storage.")
            if prepare_stamp:
                dest = messenger._active().dest
                radio.local_destination = dest.hash
                _prep = _Preparation(dest)
            _radio = radio
            return _report(status) if prepare_stamp else status
        except Exception as e:
            close_failed = False
            try:
                if radio is not None:
                    radio.detach()
                elif port is not None:
                    port.close()
            except Exception:
                close_failed = True
            if isinstance(e, messenger.UserError):
                reason = str(e)
            elif isinstance(e, Unrouted):
                reason = f"{e} Check Wi-Fi and start again."
            else:
                reason = _ble_probe_denial(port, radio) or "Could not connect to the RNode. Check the link."
            return _failed_start(reason, close_failed)
    return _startup(messenger._call(connect), direct=True, radio=radio)


def shutdown():
    cancelled = True
    try:
        if _prep is not None:
            _prep.stop()
    except Exception:
        cancelled = False
    # The stamp worker, history flush, transport cleanup and board reply
    # are independent. A later failure must not erase an earlier warning.
    detach_failed = False
    try:
        result = _stop_engine()
    finally:
        if _radio is not None:
            try:
                _radio.detach()
            except Exception:
                detach_failed = True
    if _radio is not None:
        result["standby_confirmed"] = not detach_failed and _radio.standby
    if detach_failed:
        result.update(ok=False, cleanup="failed")
        result.setdefault("error", _INCOMPLETE)
    if not cancelled:
        note = "Could not confirm that stamp preparation stopped. Close Messenger."
        prior = result.get("error")
        result.update(ok=False, error=prior + "\n\n" + note if isinstance(prior, str) and prior else note)
    return messenger._reply(**result)
