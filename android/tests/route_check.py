"""Direct Wi-Fi sessions stay on the approved Android network. Loopback only.

The production Wifi and Radio classes dial, probe and recover over real local
sockets. A fake phone stands in for the Android host and for Android's routing:
a socket reaches the board that the network it was bound to has at the RNode
address. An unbound socket follows the default network, as on a phone. No
radio, phone or outside network is used and every board is a local script.

LinkEvidence then checks what a status says about the link after a simulated
suspend. The fake phone clock counts sleep, as Android's elapsedRealtime does,
while the receive loop's own clock is stepped by the test.
"""
import errno
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

android = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(android / "app/src/main/python"), str(android.parent / "messenger")]
os.environ["ANDROID_ROOT"] = "/system"
import android_runtime
android_runtime.engine()
import messenger as m
import radio_runtime as r

HOST = "10.0.0.1"
PARAMS = r.radio_params(915000000, 125000, 7, 5, 13)
PROBES = [(r.DETECT, b"s"), (r.BOARD, b"\0"), (r.VERSION, b"\0"), (r.STATE, b"\xff"), (r.DEVICE_HASH, b"\x01")]
OURS, THEIRS = bytes(range(1, 33)), bytes(range(2, 34))
# The base export has no network scoping. The same checks then record what it dials.
SCOPED = hasattr(r, "Unrouted")


def wait(condition):
    deadline = time.monotonic() + 3
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


class Board:
    """A scripted idle Heltec V4 on 1.86. It records every frame from every connection."""
    def __init__(self, fingerprint, silent=False):
        self.fingerprint, self.silent = fingerprint, silent
        self.frames, self.links, self.ended = [], [], 0
        self.on_frame = None
        self.hold, self.held = False, []  # Replies kept back, as when the phone sleeps before reading them.
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                link = self.listener.accept()[0]
            except OSError:
                return
            self.links.append(link)
            threading.Thread(target=self._serve, args=(link,), daemon=True).start()

    def _serve(self, link):
        decoder, state, values = r.Decoder(), b"\0", {}
        try:
            while True:
                chunk = link.recv(2048)
                if not chunk:
                    break
                for kind, data in decoder.feed(chunk):
                    self.frames.append((kind, data))
                    if self.on_frame is not None:
                        self.on_frame(len(self.frames))
                    if self.silent or kind in (r.DATA, r.LEAVE):
                        continue
                    if kind == r.STATE:
                        state = state if data == b"\xff" else data
                        reply = state
                    elif kind in (r.FREQ, r.BW, r.POWER, r.SF, r.CR):
                        if data not in (bytes(4), b"\xff"):
                            values[kind] = data
                        reply = values[kind]
                    else:
                        reply = {r.DETECT: b"F", r.BOARD: b"?", r.VERSION: b"\x01\x56",
                                 r.DEVICE_HASH: self.fingerprint}[kind]
                    if self.hold:
                        self.held.append((link, r.frame(kind, reply)))
                    else:
                        link.sendall(r.frame(kind, reply))
        except OSError:
            pass
        finally:
            link.close()
            self.ended += 1

    def release(self, count=None):
        """Send the replies kept back, or only the oldest few. The rest stay unread, as in a buffer."""
        if count is None:
            self.hold, count = False, len(self.held)
        for _ in range(count):
            link, reply = self.held.pop(0)
            link.sendall(reply)

    def drop(self):
        for link in self.links:
            try:
                link.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self):
        self.listener.close()
        self.drop()


class Phone:
    """The Android host as Python sees it, and which board each network has at the RNode address."""
    def __init__(self):
        self.now = 1000.0
        self.networks, self.default, self.approved = {}, None, None
        self.visible, self.vanish_before_bind = True, False
        self.grant, self.blocked = 0, False
        self.bound, self.binds, self.dials, self.sockets = {}, [], [], []

    def join(self, handle, board, default=False):
        self.networks[handle] = board
        if default:
            self.default = handle

    def lose(self, handle):
        board = self.networks.pop(handle)
        if isinstance(board, Board):
            board.drop()  # Android destroys the sockets of a network it tears down.

    def wifiWakeGrant(self):
        return self.grant

    def wifiBlocked(self):
        return self.blocked

    hold_until_return = False

    def deferWifiWake(self, grant):
        return self.hold_until_return and grant == self.grant and grant > 0

    def canWakeWifi(self, grant):
        if self.deferWifiWake(grant):
            return False
        # Like the Android host, recheck the same grant after the network query.
        return grant == self.grant and grant > 0 and self.canReconnect() and grant == self.grant

    def canReconnect(self):
        return self.visible and not self.blocked and (not SCOPED or self.approved in self.networks)

    def elapsedSeconds(self):
        return self.now

    def bindWifi(self, fd):
        if self.vanish_before_bind:
            self.lose(self.approved)
        if self.approved not in self.networks:
            return False
        self.bound[fd] = self.approved
        self.binds.append(self.approved)
        return True


PHONE = None


class Routed(socket.socket):
    """Connect where the fake phone routes this socket: its bound network, else the default one."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        PHONE.sockets.append(self)

    def connect(self, address):
        handle = PHONE.bound.pop(self.fileno(), None)
        via = PHONE.default if handle is None else handle
        PHONE.dials.append(("unbound" if handle is None else "bound", via, address))
        board = PHONE.networks.get(via) if address == (HOST, 7633) else None
        if board is None:
            raise OSError(errno.ENETUNREACH, "Network is unreachable")
        if board == "no reply":
            raise TimeoutError("timed out")
        super().connect(("127.0.0.1", board.port))


def create_connection(address, timeout=None):
    sock = Routed(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(address)
    except BaseException:
        sock.close()
        raise
    return sock


class Bridge:
    """The Java Bluetooth UART as Python sees it, carried over loopback to the same scripted board."""
    def __init__(self, board):
        self.sock = socket.create_connection(("127.0.0.1", board.port))
        self.sock.setblocking(False)
        self.data, self.open = b"", True

    def isOpen(self):
        return self.open

    def available(self):
        try:
            chunk = self.sock.recv(2048)
            if not chunk:
                self.open = False
            self.data += chunk
        except BlockingIOError:
            pass
        except OSError:
            self.open = False
        return len(self.data)

    def read(self, count):
        chunk, self.data = self.data[:count], self.data[count:]
        return chunk

    def write(self, data):
        self.sock.sendall(data)

    def close(self):
        self.open = False
        self.sock.close()

    def canRecoverLink(self):
        return True

    def noteMissingHeartbeat(self):
        pass

    def failureReason(self):
        return ""


class Harness(unittest.TestCase):
    def setUp(self):
        global PHONE
        PHONE = self.phone = Phone()
        self.boards = []
        shim = SimpleNamespace(socket=Routed, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM,
                               create_connection=create_connection)

        def init(port):
            port.detached = port.online = False
            port.rxb = port.frxb = port.txb = 0
        for patcher in (patch.object(r, "socket", shim), patch.object(r.Interface, "__init__", init),
                        patch.object(r.Radio, "final_init", lambda radio: None),
                        patch.object(r.Radio, "_idle", staticmethod(lambda: True))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda: [board.close() for board in self.boards])
        self.addCleanup(lambda: [sock.close() for sock in self.phone.sockets])

    def board(self, fingerprint=OURS, **options):
        self.boards.append(Board(fingerprint, **options))
        return self.boards[-1]

    def unbound(self):
        return [dial for dial in self.phone.dials if dial[0] == "unbound"]

    def open_sockets(self):
        return [sock for sock in self.phone.sockets if sock.fileno() != -1]

    def online(self, default="A"):
        """Approved Wi-Fi A has our board at the RNode address."""
        self.ours = self.board()
        self.phone.join("A", self.ours)
        self.phone.default, self.phone.approved = default, "A"
        self.radio = r.Radio(r.Wifi(HOST, self.phone) if SCOPED else r.Wifi(HOST), 5000)
        self.radio.owner = SimpleNamespace(inbound=lambda data, interface: None)
        self.radio.foreground = self.radio.route = self.phone
        self.radio.configure(PARAMS, HOST)
        self.assertTrue(self.radio.online)

    def lose(self, replacement=None):
        """The phone leaves A. Another network with the same RNode address may become the default."""
        self.phone.lose("A")
        if replacement is not None:
            self.phone.join("B", replacement, default=True)
        self.radio.receive()
        self.assertTrue(self.radio.traffic()["reconnecting"])
        self.window = self.radio.retry_until
        self.phone.now += 15


class WifiWake(Harness):
    def loss(self, grant=7):
        self.online()
        self.phone.grant = grant
        self.ours.drop()
        self.radio.receive()
        self.assertTrue(self.radio.retry_until)
        self.assertTrue(wait(lambda: self.ours.ended == 1))
        return len(self.ours.frames)

    def test_expiry_before_first_eligible_poll_gives_one_verified_reopen(self):
        before = self.loss()
        self.phone.now += 3
        self.radio._recover()  # still inside the board's idle delay
        self.phone.now += 130  # Android schedules no more polls until now
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(self.ours.frames[before:before+5], PROBES)
        self.assertFalse(any(cmd == r.DATA for cmd, _ in self.ours.frames[before:]))
        self.assertEqual((self.radio.attempts, self.radio.reconnects), (1, 1))
        self.ours.drop()
        self.radio.receive()
        self.phone.now += 130
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(len(self.phone.dials), 2)

    def test_idle_arriving_during_eligibility_preserves_one_grant(self):
        for at_check in (1, 2):
            with self.subTest(check=at_check):
                before = self.loss()
                dials = len(self.phone.dials)
                self.phone.now += 9
                original = self.phone.canReconnect
                checks = 0

                def check():
                    nonlocal checks
                    checks += 1
                    if checks == at_check:
                        self.phone.blocked = True
                    return original()

                with patch.object(self.phone, "canReconnect", check):
                    self.radio._recover()
                self.assertTrue(self.phone.blocked)
                self.assertEqual(self.ours.frames[before:], [])
                self.assertEqual((self.radio.attempts, len(self.phone.dials)), (0, dials))
                self.phone.now += 130
                self.phone.blocked = False
                self.radio._recover()
                self.assertTrue(self.radio.online and self.radio.traffic()["wifi_wake_attempt"])
                self.assertEqual(self.ours.frames[before:before+5], PROBES)
                self.assertEqual(len(self.phone.dials), dials + 1)
                self.assertFalse(any(cmd == r.DATA for cmd, _ in self.ours.frames[before:]))
                self.radio.detach()

    def test_first_late_query_can_become_blocked_before_a_dial(self):
        before = self.loss()
        self.phone.now += 130
        query = self.phone.canReconnect

        def block():
            self.phone.blocked = True
            return query()

        with patch.object(self.phone, "canReconnect", block):
            self.radio._recover()
        self.assertFalse(self.radio.detached)
        self.assertEqual((self.radio.attempts, self.radio.wake_grant), (0, 7))
        self.assertEqual(self.ours.frames[before:], [])
        self.phone.now += 30
        self.phone.blocked = False
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual((self.radio.attempts, self.radio.reconnects), (1, 1))

    def test_late_recovery_uses_only_the_grant_bound_check(self):
        self.loss()
        self.radio.late_attempt = self.phone.grant
        original = self.phone.canReconnect

        def withdraw():
            # A separate ordinary query could succeed after a grant is revoked.
            self.phone.grant = 0
            return original()

        # Model Java's canWakeWifi, which uses a private route check.
        with patch.object(self.phone, "canWakeWifi", side_effect=lambda token: token == self.phone.grant and original()), \
                patch.object(self.phone, "canReconnect", withdraw):
            self.assertTrue(self.radio._allowed())
            self.assertEqual(self.phone.grant, self.radio.late_attempt)

    def test_grant_withdrawn_during_last_query_in_foreground(self):
        # User returns and disables the retry. A normal reconnect is then
        # permissible in the foreground, but this late attempt is not.
        for stage in ("before settings", "adoption"):
            with self.subTest(stage=stage):
                before = self.loss()
                self.phone.now += 130
                query = self.phone.canReconnect
                checked = 0

                def withdraw():
                    nonlocal checked
                    sent = self.ours.frames[before:]
                    # The readback follows one write per parameter and radio start.
                    total = len(PROBES) + 2 * len(PARAMS) + 1
                    if len(sent) == (len(PROBES) if stage == "before settings" else total):
                        checked += 1
                        # After fingerprint, configure and the first write
                        # both check permission. Adoption has one check.
                        if stage == "adoption" or checked == 2:
                            self.phone.grant = 0
                    return query()

                with patch.object(self.phone, "canReconnect", withdraw):
                    self.radio._recover()
                self.assertEqual(self.phone.grant, 0)
                self.assertTrue(query())
                self.assertTrue(self.radio.detached and not self.open_sockets())
                self.assertEqual(self.radio.reconnects, 0)
                if stage == "before settings":
                    sent = self.ours.frames[before:]
                    self.assertEqual([frame for frame in sent if frame[0] != r.LEAVE], PROBES)

    def test_missing_approval_is_not_an_android_idle_block(self):
        self.loss()
        self.phone.now += 9
        self.phone.visible = False
        self.radio._recover()
        self.phone.now += 130
        self.phone.visible = True
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(len(self.phone.dials), 1)

    def test_blocked_polls_do_not_dial_and_unblock_checks_same_board(self):
        self.loss()
        self.phone.blocked = True
        for _ in range(45):
            self.phone.now += 3
            self.radio._recover()
        self.assertEqual((self.radio.attempts, len(self.phone.dials)), (0, 1))
        self.assertFalse(self.radio.detached)
        self.phone.blocked = False
        self.radio._recover()
        self.assertTrue(self.radio.online)


    def test_long_sleep_maintenance_preserves_one_try_for_return(self):
        before = self.loss()
        self.phone.blocked = True
        self.phone.now += 145
        self.radio._recover()
        self.phone.hold_until_return = True
        self.phone.blocked = False
        for delay in (2018, 1570):
            self.phone.now += delay
            self.radio._recover()
            self.assertFalse(self.radio.detached or self.radio.online or self.radio.wake_used)
            self.assertEqual((self.radio.attempts, len(self.phone.dials)), (0, 1))
            self.assertEqual(self.ours.frames[before:], [])
        self.phone.hold_until_return = False
        self.radio._recover()
        self.assertTrue(self.radio.online and self.radio.wake_used)
        self.assertEqual(self.ours.frames[before:before+5], PROBES)
        self.assertEqual((self.radio.reconnects, self.radio.attempts), (1, 1))
        self.assertFalse(any(cmd == r.DATA for cmd, _ in self.ours.frames[before:]))

    def test_revoke_while_waiting_for_return(self):
        self.loss()
        self.phone.hold_until_return = True
        self.phone.now += 2200
        self.radio._recover()
        self.assertFalse(self.radio.detached)
        self.phone.grant = 0
        self.phone.now += 1800
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(len(self.phone.dials), 1)

    def test_light_idle_covers_full_window_then_restores_once(self):
        before = self.loss()
        self.phone.now += 4  # awake maintenance, still inside board idle delay
        self.radio._recover()
        self.phone.blocked = True
        for delay in (5, 114, 256):
            self.phone.now += delay
            self.radio._recover()
            self.assertEqual(self.ours.frames[before:], [])
            self.assertFalse(self.radio.detached or self.radio.traffic()["wifi_wake_attempt"])
        self.phone.blocked = False
        self.radio._recover()
        self.assertTrue(self.radio.online and self.radio.traffic()["wifi_wake_attempt"])
        self.assertEqual(self.ours.frames[before:before+5], PROBES)
        self.assertEqual((self.radio.reconnects, self.radio.attempts), (1, 1))
        self.assertFalse(any(cmd == r.DATA for cmd, _ in self.ours.frames[before:]))

    def test_reconnect_diagnostics_separate_session_and_board_failures(self):
        for owner, method, message in (
                (r.Radio, "_idle", "Reconnect failed while checking the session."),
                (r.Radio, "configure", "Reconnect failed while checking the board.")):
            with self.subTest(method=method):
                self.loss()
                self.phone.now += 10
                with patch.object(owner, method, side_effect=RuntimeError("PRIVATE")):
                    self.radio._recover()
                self.assertTrue(self.radio.detached and not self.open_sockets())
                self.assertEqual(self.radio.reconnect_error, message)

    def test_changed_grant(self):
        for initial, current in [(0, 0), (7, 0), (7, 8)]:
            with self.subTest(initial=initial, current=current):
                self.loss(initial)
                count = len(self.phone.dials)
                self.phone.now += 135
                self.phone.grant = current
                self.radio._recover()
                self.assertTrue(self.radio.detached)
                self.assertEqual(len(self.phone.dials), count)

    def test_no_extension_after_a_real_dial(self):
        self.loss()
        self.phone.networks["A"] = "no reply"
        self.phone.now += 9
        self.radio._recover()
        self.phone.networks["A"] = self.ours
        self.phone.now += 130
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(len(self.phone.dials), 2)

    def test_late_timeout_is_terminal(self):
        self.loss()
        self.phone.networks["A"] = "no reply"
        self.phone.now += 130
        self.radio._recover()
        self.assertEqual(len(self.phone.dials), 2)
        self.assertTrue(self.radio.detached and not self.open_sockets())


    def test_late_opt_out_during_bind_starts_no_connection(self):
        self.loss()
        self.phone.now += 130
        bind = self.phone.bindWifi

        def revoke(fd):
            result = bind(fd)
            self.phone.grant = 0
            return result

        self.phone.bindWifi = revoke
        self.radio._recover()
        self.assertEqual((len(self.phone.binds), len(self.phone.dials)), (2, 1))
        self.assertTrue(self.radio.detached and not self.open_sockets())

    def test_opt_out_during_probe_stops_before_settings(self):
        before = self.loss()
        self.phone.now += 130
        self.ours.on_frame = lambda count: setattr(self.phone, "grant", 0)
        self.radio._recover()
        self.assertEqual(self.ours.frames[before:], PROBES[:1])
        self.assertTrue(self.radio.detached and not self.open_sockets())

    def test_quiet_link_does_not_count_as_a_wake_attempt(self):
        self.loss()
        self.phone.now += 130
        with patch.object(self.radio, "_idle", return_value=None):
            self.radio._recover()
            self.assertFalse(self.radio.traffic()["wifi_wake_attempt"])
            self.phone.now += 12
            self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual((self.radio.attempts, len(self.phone.dials)), (0, 1))
        self.assertFalse(self.radio.traffic()["wifi_wake_attempt"])

    def test_quiet_link_closes_within_wake_budget(self):
        self.loss()
        self.phone.now += 130
        with patch.object(self.radio, "_idle", return_value=None):
            self.radio._recover()
        self.assertFalse(self.radio.traffic()["wifi_wake_attempt"])
        self.phone.now += 5
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertTrue(self.radio.traffic()["wifi_wake_attempt"])
        self.assertEqual((self.radio.attempts, len(self.phone.dials)), (1, 2))

    def test_busy_queue_vetoes_late_wake(self):
        self.loss()
        self.phone.now += 130
        with patch.object(self.radio, "_idle", return_value=False):
            self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(len(self.phone.dials), 1)
        self.assertFalse(self.radio.traffic()["wifi_wake_attempt"])

    def test_ambiguous_send_vetoes_wake_even_after_the_router_drains(self):
        self.loss()
        self.radio.uncertain_send = True
        self.phone.now += 130
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(len(self.phone.dials), 1)

    def test_recovery_deadline_crossed_during_wake_probe(self):
        before = self.loss()
        self.phone.now += 130
        self.ours.on_frame = lambda count: setattr(self.phone, "now", self.phone.now + 13)
        self.radio._recover()
        self.assertEqual(self.ours.frames[before:], PROBES[:1])
        self.assertTrue(self.radio.detached and not self.open_sockets())


class WifiRoute(Harness):
    def test_first_socket_uses_the_approved_wifi_while_another_network_is_default(self):
        self.online(default="cell")  # As with Wi-Fi that has no Internet access.
        self.assertEqual(self.phone.dials, [("bound", "A", (HOST, 7633))])
        self.assertEqual(self.ours.frames[:5], PROBES)

    def test_unbound_socket_is_refused_on_android(self):
        self.phone.join("B", self.board(THEIRS), default=True)
        with self.assertRaises(OSError):
            r.Wifi(HOST).close()
        self.assertEqual((self.phone.dials, self.boards[0].frames), ([], []))

    def test_replacement_network_with_the_same_address_is_never_dialed(self):
        self.online()
        stranger = self.board(THEIRS)
        self.lose(stranger)
        for _ in range(4):
            self.radio._recover()
            self.phone.now += 20
        self.assertEqual((stranger.frames, len(stranger.links), self.unbound()), ([], 0, []))
        self.assertEqual(self.phone.dials, [("bound", "A", (HOST, 7633))])
        # Waiting for an approval is not an attempt, and it neither extends nor ends the window.
        self.assertEqual((self.radio.attempts, self.radio.retry_until), (0, self.window))
        self.assertTrue(self.radio.traffic()["reconnecting"] and not self.radio.detached)
        self.phone.now = self.window
        self.radio._recover()
        self.assertTrue(self.radio.detached and not self.open_sockets())
        self.assertIn("before any attempt", self.radio.reconnect_error)
        self.assertEqual(stranger.frames, [])

    def test_reapproved_connection_resumes_the_same_board_in_the_same_window(self):
        self.online()
        self.radio.process_outgoing(b"sent once")
        self.lose()
        self.phone.join("C", self.ours, default=True)  # The same access point, rejoined: a new connection.
        self.radio._recover()
        self.assertFalse(self.radio.online)
        self.assertEqual(len(self.ours.links), 1)
        self.phone.approved = "C"  # The tap in Messenger.
        self.assertTrue(wait(lambda: self.ours.ended == 1))  # Late frames of the lost socket are all in by now.
        before = len(self.ours.frames)
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(self.phone.binds, ["A", "C"])
        self.assertEqual(self.unbound(), [])
        queries = [(cmd, bytes(4) if cmd in (r.FREQ, r.BW) else b"\xff") for cmd, _ in PARAMS]
        self.assertTrue(wait(lambda: len(self.ours.frames) >= before + 16))
        self.assertEqual(self.ours.frames[before:], PROBES + PARAMS + [(r.STATE, b"\x01")] + queries)
        counters = self.radio.traffic()
        self.assertEqual((counters["reconnects"], counters["reconnect_attempts"], counters["tx_bytes"]), (1, 1, 9))
        self.assertFalse(counters["reconnecting"])

    def test_wrongly_approved_network_stops_at_the_board_fingerprint(self):
        self.online()
        stranger = self.board(THEIRS)
        self.lose(stranger)
        self.phone.approved = "B"
        self.radio._recover()
        self.assertTrue(self.radio.detached and not self.radio.online)
        self.assertIn("Different RNode", self.radio.reconnect_error)
        self.assertTrue(wait(lambda: stranger.ended == 1))
        self.assertEqual(stranger.frames, PROBES)
        self.assertEqual(self.open_sockets(), [])

    def test_network_lost_before_connect_dials_nothing(self):
        self.online()
        self.ours.drop()  # An idle socket drop. The phone stays on A.
        self.radio.receive()
        self.phone.now += 15
        self.phone.join("B", self.board(THEIRS), default=True)
        self.phone.vanish_before_bind = True  # After the permission check, before the bind.
        self.radio._recover()
        self.assertEqual(self.phone.dials, [("bound", "A", (HOST, 7633))])
        self.assertEqual((self.boards[1].frames, self.open_sockets()), ([], []))
        self.assertTrue(self.radio.traffic()["reconnecting"] and not self.radio.detached)

    def test_no_new_dial_after_stop_or_expiry_during_bind(self):
        self.online()
        self.ours.drop()
        self.radio.receive()
        self.phone.now += 15
        original = self.phone.bindWifi

        def interrupt(fd):
            ok = original(fd)
            self.phone.visible = False
            return ok

        def expire(fd):
            ok = original(fd)
            self.phone.now = self.radio.retry_until
            return ok

        with patch.object(self.phone, "bindWifi", interrupt):
            self.radio._recover()
        self.assertTrue(self.radio.retry_until and not self.radio.online)
        self.phone.visible = True
        self.phone.now += 20
        with patch.object(self.phone, "bindWifi", expire):
            self.radio._recover()
        self.assertEqual(len(self.phone.dials), 1)
        self.assertTrue(self.radio.detached and not self.open_sockets())
        self.assertIn("expired", self.radio.reconnect_error)

    def test_last_connection_gets_only_remaining_time_and_cannot_send_after_expiry(self):
        self.online()
        self.ours.drop()
        self.radio.receive()
        self.phone.now = self.radio.retry_until - 0.25
        attempts = []

        def late(sock, address):
            attempts.append(sock.gettimeout())
            self.phone.now = self.radio.retry_until

        with patch.object(Routed, "connect", late):
            self.radio._recover()
        self.assertEqual(attempts, [0.25])
        self.assertTrue(self.radio.detached and not self.open_sockets())
        self.assertIn("expired", self.radio.reconnect_error)

    def test_network_lost_between_probes_ends_without_another_network(self):
        self.online()
        self.ours.drop()
        self.radio.receive()
        self.phone.now += 15
        stranger = self.board(THEIRS)
        seen = len(self.ours.frames)

        def leave(count):
            if count == seen + 3:
                self.phone.lose("A")
                self.phone.join("B", stranger, default=True)
        self.ours.on_frame = leave
        self.radio._recover()
        self.assertTrue(self.radio.detached and not self.radio.online)
        self.assertEqual(self.ours.frames[seen:], PROBES[:3])
        self.assertEqual((stranger.frames, len(stranger.links), self.open_sockets()), ([], 0, []))
        self.assertEqual(self.radio.traffic()["reconnects"], 0)

    def test_connect_timeout_is_one_closed_attempt_and_a_silent_board_ends_recovery(self):
        self.online()
        self.ours.drop()
        self.radio.receive()
        self.phone.now += 15
        self.phone.networks["A"] = "no reply"
        self.radio._recover()
        self.assertEqual((self.radio.attempts, self.open_sockets()), (1, []))
        self.assertTrue(self.radio.traffic()["reconnecting"])
        silent = self.board(silent=True)
        self.phone.networks["A"] = silent
        self.phone.now = self.radio.retry_until - 0.3  # The window, not a new deadline, bounds setup.
        started = time.monotonic()
        self.radio._recover()
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(self.radio.detached)
        self.assertIn("timed out", self.radio.reconnect_error)
        self.assertTrue(wait(lambda: silent.ended == 1))
        self.assertEqual((silent.frames, self.open_sockets()), ([PROBES[0]], []))

    def test_start_denied_bluetooth_probe_is_distinct_from_an_unclassified_io_failure(self):
        for denied in (True, False, None):
            frames, closed = [], []

            def reject(frame):
                frames.append(frame)
                raise OSError("Private host exception must stay out of the UI")

            bridge = SimpleNamespace(write=reject, close=lambda: closed.append(True))
            if denied is not None:
                bridge.writeNotPermitted = lambda: denied
            with self.subTest(denied=denied), patch.object(r, "_start_inbox", return_value='{"ok":true}'), \
                    patch.object(m, "shutdown", return_value='{"ok":true}') as stop, patch.object(r, "_radio", None):
                result = json.loads(r.start_radio("unused", "Test", bridge, 915000000, 125000, 7, 5, 13,
                                                  True, False, self.phone, True))
                self.assertFalse(result["ok"])
                issue = ("Bluetooth connected, but the board check was denied (status 3). Check the selected "
                         "RNode and its pairing." if denied else "Could not connect to the RNode. Check the link.")
                self.assertEqual(result["error"], issue + " No radio settings were sent.")
                self.assertEqual((frames, closed), ([r.frame(*PROBES[0])], [True]))
                stop.assert_called_once()

    def test_start_without_a_connected_approved_network_says_so_and_sends_nothing(self):
        self.phone.join("B", self.board(THEIRS), default=True)
        self.phone.approved = "A"  # Approved on screen, gone before the dial.
        with patch.object(r, "_start_inbox", return_value='{"ok":true}'), patch.object(m, "shutdown", return_value='{"ok":true}') as stop, \
                patch.object(r, "_radio", None):
            result = json.loads(r.start_radio("unused", "Test", HOST, 915000000, 125000, 7, 5, 13,
                                              True, True, self.phone))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "The approved Wi-Fi network is not connected. Check Wi-Fi and start again."
                                          " No radio settings were sent.")
        stop.assert_called_once()
        self.assertEqual((self.phone.dials, self.boards[0].frames, self.open_sockets()), ([], [], []))


class LinkEvidence(Harness):
    """The heartbeat already on the wire is the only evidence. No test here may see an extra frame."""
    def setUp(self):
        super().setUp()
        self.skew = 0.0  # Steps the receive loop's clock, which stands still while the phone sleeps.
        clock = SimpleNamespace(monotonic=lambda: time.monotonic() + self.skew, sleep=time.sleep)
        patcher = patch.object(r, "time", clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def bluetooth(self, reconnect=True):
        self.ours = self.board()
        self.phone.reopenBonded = lambda until_ms: Bridge(self.ours)
        self.radio = r.Radio(r.Ble(Bridge(self.ours)), 5000)
        self.radio.owner = SimpleNamespace(inbound=lambda data, interface: None)
        self.radio.foreground = self.phone
        self.radio.configure(PARAMS, r.BONDED if reconnect else None)
        self.addCleanup(self.radio.detach)

    def listen(self):
        self.addCleanup(self.radio.detach)
        worker = threading.Thread(target=self.radio.receive, daemon=True)
        worker.start()
        return worker

    def beat(self):
        """Two seconds pass on the loop's clock: it writes one heartbeat. Returns when the board has it."""
        sent, kept = self.beats(), len(self.ours.held)

        def written():
            # The board can see sendall before receive() records last_poll and
            # queues this heartbeat under radio.lock. Keep the clock still until
            # the writer has left that section, within the same wait deadline.
            if self.beats() != sent + 1 or not self.radio.lock.acquire(blocking=False):
                return False
            self.radio.lock.release()
            return True

        self.skew += 2.01
        self.assertTrue(wait(written))
        if self.ours.hold:
            self.assertTrue(wait(lambda: len(self.ours.held) == kept + 1))

    def beats(self):
        return self.ours.frames.count((r.DETECT, b"s"))

    def heard(self):
        return self.radio.traffic()["link_heard_ms"] / 1000

    def test_each_transport_reports_the_time_of_its_last_answered_heartbeat(self):
        for start in (self.online, self.bluetooth):
            with self.subTest(transport=start.__name__):
                self.phone.now = 1000.0
                start()
                configured = len(self.ours.frames)
                self.assertEqual((self.heard(), self.radio.traffic()["link_gap_ms"]), (1000.0, 0))
                worker = self.listen()
                self.phone.now += 3
                self.beat()
                self.assertTrue(wait(lambda: self.heard() == 1003.0))
                self.assertEqual(self.radio.traffic()["link_gap_ms"], 0)
                # The evidence is the heartbeat that was already sent. Reading it adds nothing.
                for _ in range(5):
                    self.radio.traffic()
                self.assertEqual(self.ours.frames[configured:], [(r.DETECT, b"s")])
                self.radio.detach()
                worker.join(3)
                self.assertFalse(worker.is_alive())

    def test_reply_read_after_waking_proves_nothing_newer_than_its_request(self):
        self.online()
        self.listen()
        self.ours.hold = True
        self.phone.now += 1
        self.beat()                    # Written at 1001. The phone sleeps before the reply is read.
        self.phone.now += 130
        self.beat()                    # Awake at 1131: the next heartbeat goes out behind the unanswered one.
        self.assertEqual(self.heard(), 1000.0)
        self.ours.release(1)           # The first reply is read now. Its own request, of 1001, is credited.
        self.assertTrue(wait(lambda: self.heard() == 1001.0))
        self.assertEqual(self.radio.traffic()["link_gap_ms"], 0)
        self.ours.release()            # The reply to the request written after waking.
        self.assertTrue(wait(lambda: self.heard() == 1131.0))
        self.assertEqual(self.beats(), 3)  # Setup's probe and these two. No later heartbeat was needed.
        self.assertEqual(self.radio.traffic()["link_gap_ms"], 130000)
        self.assertTrue(self.radio.online and self.radio.traffic()["reconnects"] == 0)

    def each_transport(self, scenario):
        for start in (self.online, self.bluetooth):
            with self.subTest(transport=start.__name__):
                self.phone.now = 1000.0
                start()
                self.configured = len(self.ours.frames)
                worker = self.listen()
                scenario()
                self.ours.hold = False  # Let the standby request be answered.
                self.radio.detach()
                worker.join(5)
                self.assertFalse(worker.is_alive())

    def heartbeats(self):
        return self.ours.frames[self.configured:].count((r.DETECT, b"s"))

    def test_reply_buffered_through_a_sleep_is_not_credited_to_the_heartbeat_written_after_waking(self):
        def scenario():
            self.ours.hold = True
            self.phone.now += 1
            self.beat()                    # P1, written at 1001.
            self.phone.now += 2
            self.beat()                    # P2, written at 1003 behind the unanswered P1.
            self.ours.release(1)           # Only the reply to P1 is read before the sleep.
            self.assertTrue(wait(lambda: self.heard() == 1001.0))
            self.phone.now += 130          # Asleep. The reply to P2 waits in a buffer.
            self.beat()                    # P3, written at 1133 after waking.
            self.ours.release(1)           # The buffered reply to P2 is read.
            self.assertTrue(wait(lambda: self.heard() == 1003.0))
            time.sleep(0.2)                # P3 is unanswered. Nothing newer may appear.
            self.assertEqual((self.heard(), self.radio.traffic()["link_gap_ms"]), (1003.0, 0))
            self.ours.release()            # The modem answers P3.
            self.assertTrue(wait(lambda: self.heard() == 1133.0))
            seen = self.radio.traffic()
            self.assertEqual((seen["link_gap_ms"], seen["reconnects"], self.radio.online), (130000, 0, True))
            self.assertEqual(self.heartbeats(), 3)
        self.each_transport(scenario)

    def test_answered_heartbeats_keep_the_link_online_with_one_frame_each(self):
        def scenario():
            for _ in range(5):             # Ten seconds on the loop's clock, past the six-second limit.
                self.phone.now += 2
                self.beat()
                self.assertTrue(wait(lambda: self.heard() == self.phone.now))
            seen = self.radio.traffic()
            self.assertEqual((self.radio.online, seen["link_gap_ms"], seen["reconnecting"]), (True, 0, False))
            self.assertEqual(self.ours.frames[self.configured:], [(r.DETECT, b"s")] * 5)
        self.each_transport(scenario)

    def test_late_replies_read_together_each_close_their_own_heartbeat(self):
        def scenario():
            self.ours.hold = True
            for _ in range(3):             # 1002, 1004 and 1006: the modem is busy for four seconds.
                self.phone.now += 2
                self.beat()
            self.assertEqual(self.heard(), 1000.0)
            self.ours.release()
            self.assertTrue(wait(lambda: self.heard() == 1006.0))
            self.assertEqual(self.heartbeats(), 3)  # Credited from these replies, not from a later heartbeat.
            for _ in range(2):             # No heartbeat is left open: the six seconds start afresh.
                self.phone.now += 2
                self.beat()
                self.assertTrue(wait(lambda: self.heard() == self.phone.now))
            seen = self.radio.traffic()
            self.assertEqual((self.radio.online, seen["link_gap_ms"], seen["reconnecting"]), (True, 0, False))
        self.each_transport(scenario)

    def test_missing_reply_ends_the_link_six_seconds_after_its_heartbeat_whatever_was_answered_before(self):
        def scenario():
            self.ours.hold = True
            self.phone.now += 1
            self.beat()                    # P1.
            self.phone.now += 2
            self.beat()                    # P2. Its reply never comes.
            self.phone.now += 2
            self.beat()                    # P3.
            self.ours.release(1)           # The reply to P1 arrives four seconds late, two after P2 was written.
            self.assertTrue(wait(lambda: self.heard() == 1001.0))
            self.phone.now += 2
            self.beat()                    # P4, four seconds after P2.
            self.assertTrue(self.radio.online)
            self.ours.hold = False         # The scripted board answers again, as for the standby request.
            self.skew += 2.01              # Six seconds after P2 on the loop's clock.
            self.assertTrue(wait(lambda: self.radio.traffic()["reconnecting"]))
            self.assertEqual((self.heard(), self.heartbeats()), (1001.0, 4))
        self.each_transport(scenario)

    def test_lost_reply_leaves_later_evidence_one_heartbeat_behind_and_the_link_online(self):
        # Replies carry no number, so a lost one cannot be told from a late one. The evidence then
        # errs on the old side: each reply is credited to the heartbeat before its own.
        def scenario():
            self.ours.hold = True
            self.phone.now += 1
            self.beat()                    # 1001. Its reply is lost for good.
            self.ours.held.clear()
            self.ours.hold = False
            for _ in range(4):             # Eight more seconds, every heartbeat answered at once.
                self.phone.now += 2
                self.beat()
                self.assertTrue(wait(lambda: self.heard() == self.phone.now - 2))
            time.sleep(0.2)
            self.assertEqual(self.heard(), self.phone.now - 2)
            self.assertTrue(self.radio.online and not self.radio.traffic()["reconnecting"])
        self.each_transport(scenario)

    def test_extra_reply_with_no_open_heartbeat_is_never_credited_to_a_later_one(self):
        def scenario():
            self.phone.now += 1
            self.beat()
            self.assertTrue(wait(lambda: self.heard() == 1001.0))
            self.phone.now += 1
            # A duplicate of that reply, then one DATA frame to show that the loop has read both.
            self.ours.links[-1].sendall(r.frame(r.DETECT, b"F") + r.frame(r.DATA, bytes(20)))
            self.assertTrue(wait(lambda: self.radio.traffic()["rx_frames"] == 1))
            self.assertEqual(self.heard(), 1001.0)
            self.ours.hold = True
            self.phone.now += 130
            self.beat()                    # Written after the sleep and not answered.
            time.sleep(0.2)
            self.assertEqual((self.heard(), self.radio.online), (1001.0, True))
        self.each_transport(scenario)

    def test_bluetooth_link_that_survives_a_sleep_reports_the_gap_without_a_reconnect(self):
        self.bluetooth()
        self.listen()
        self.beat()
        self.assertTrue(wait(lambda: self.heard() == 1000.0))
        self.phone.now += 130
        self.assertEqual(self.heard(), 1000.0)  # Still online by its own clock, and unchecked since.
        self.assertTrue(self.radio.online)
        self.beat()
        self.assertTrue(wait(lambda: self.heard() == 1130.0))
        seen = self.radio.traffic()
        self.assertEqual((seen["link_gap_ms"], seen["reconnects"], seen["reconnecting"]), (130000, 0, False))

    def test_link_lost_while_asleep_and_restored_reports_how_long_it_was_unchecked(self):
        for start in (self.online, self.bluetooth):
            with self.subTest(transport=start.__name__):
                self.phone.now = 1000.0
                start()
                self.phone.now += 130   # Asleep. The board's idle limit ends the link meanwhile.
                self.ours.drop()
                self.radio.receive()    # Awake: the loop finds the closed link and opens the retry window.
                seen = self.radio.traffic()
                self.assertEqual((seen["reconnecting"], seen["link_heard_ms"], seen["link_gap_ms"]), (True, 1000000, 0))
                self.phone.now += 8
                self.radio._recover()
                seen = self.radio.traffic()
                self.assertTrue(self.radio.online)
                self.assertEqual((seen["reconnects"], seen["reconnecting"]), (1, False))
                self.assertEqual((seen["link_heard_ms"], seen["link_gap_ms"]), (1138000, 138000))
                # It took eight seconds from detection, not the whole unseen gap.
                self.assertEqual((seen["restored_at_ms"], seen["recovery_ms"]), (1138000, 8000))
                self.phone.now += 42
                self.radio._checked(self.phone.now)
                self.assertEqual(self.radio.traffic()["restored_at_ms"], 1138000)

    def test_connect_once_loss_ends_the_session_and_keeps_the_old_check_time(self):
        self.bluetooth(reconnect=False)
        self.phone.now += 130
        self.ours.drop()
        self.radio.receive()
        seen = self.radio.traffic()
        self.assertTrue(self.radio.detached and not self.radio.online)
        self.assertEqual((seen["reconnecting"], seen["reconnects"], seen["link_heard_ms"]), (False, 0, 1000000))

    def test_recovery_reports_only_a_confirmed_bluetooth_board_check_denial_and_stops(self):
        self.phone.canReconnect = lambda: True  # The BLE session has consent and needs no Wi-Fi route.
        refusal = ("Bluetooth connected, but the board check was denied (status 3). "
                   "Check the selected RNode and its pairing.")
        unknown = "Reconnect failed while checking the board."
        for indication, rejected, reason in (
                (True, r.DETECT, refusal), (True, r.DEVICE_HASH, refusal),
                (False, r.DETECT, unknown), (None, r.DETECT, unknown), (1, r.DETECT, unknown),
                (True, r.FREQ, "Reconnect failed while configuring the board.")):
            with self.subTest(indication=repr(indication), rejected=rejected):
                self.bluetooth()
                self.ours.drop()
                self.radio.receive()
                self.assertTrue(self.radio.traffic()["reconnecting"])
                self.phone.now += 8
                candidate = Bridge(self.ours)
                self.addCleanup(candidate.close)
                frames = []

                def write(data):
                    frames.append(data)
                    if data[1] == rejected:
                        raise OSError("Private GATT detail")
                    Bridge.write(candidate, data)

                candidate.write = write
                if indication is not None:
                    candidate.writeNotPermitted = lambda: indication
                prep = r._Preparation.__new__(r._Preparation)
                prep.started, prep.result, prep.request = 0.0, ("ready", 0.0), None
                plain = '{"ok":true,"connected":true,"messages":[{"outgoing":true,"state":"queued"}]}'
                with patch.object(self.phone, "reopenBonded", return_value=candidate) as reopen, \
                        patch.object(r, "_radio", self.radio), patch.object(r, "_prep", prep), \
                        patch.object(m, "status", return_value=plain):
                    seen = json.loads(r.status())
                    self.phone.now += 30
                    self.assertEqual(json.loads(r.status())["reconnect_error"], reason)
                    reopen.assert_called_once()
                self.assertFalse(candidate.isOpen())
                self.assertTrue(self.radio.detached and not self.radio.online)
                self.assertEqual((seen["connected"], seen["reconnecting"], seen["reconnects"]), (False, False, 0))
                self.assertEqual(seen["messages"][0]["state"], "unconfirmed")
                self.assertEqual(seen["reconnect_error"], reason)
                expected = PROBES[:1] if rejected == r.DETECT else PROBES
                if rejected == r.FREQ:
                    expected = PROBES + [PARAMS[0], (r.LEAVE, b"\xff")]
                self.assertEqual(frames, [r.frame(*item) for item in expected])

    def test_status_carries_the_evidence_and_sends_nothing_to_the_board(self):
        self.online()
        prep = r._Preparation.__new__(r._Preparation)
        prep.started, prep.result, prep.request = 0.0, ("ready", 0.0), None
        plain = '{"ok": true, "address": "00", "messages": [], "connected": true}'
        frames = len(self.ours.frames)
        self.phone.now += 130
        with patch.object(r, "_radio", self.radio), patch.object(r, "_prep", prep), \
                patch.object(m, "status", return_value=plain):
            first, second = json.loads(r.status()), json.loads(r.status())
        # A status fetched after waking is new. Its link check is not.
        self.assertEqual((first["connected"], first["link_heard_ms"], first["link_gap_ms"]), (True, 1000000, 0))
        self.assertEqual(first["link_heard_ms"], second["link_heard_ms"])
        time.sleep(0.2)
        self.assertEqual(len(self.ours.frames), frames)

    def test_discovery_wrappers_keep_the_radio_fields_of_a_status(self):
        # The engine half is another lane's. These replies are synthetic, written to the frozen contract.
        self.online()
        prep = r._Preparation.__new__(r._Preparation)
        prep.started, prep.result, prep.request = 0.0, ("ready", 0.0), None
        peer = "ab" * 16
        plain = dict(ok=True, address="00", messages=[], connected=True, discovery_enabled=True,
                     discovery_ttl_seconds=600, nearby_peers=[], peer_lookup=None)
        asked = []

        def listen(enabled):
            asked.append(("set_discovery", enabled))
            return json.dumps(plain)

        def lookup(destination, refresh=False):
            asked.append(("request_peer_path", destination, refresh))
            return json.dumps(dict(plain, peer_lookup=dict(address=destination, status="waiting", remaining_seconds=30,
                                                           request_sent=True, refreshed=refresh)))
        frames = len(self.ours.frames)
        with patch.object(r, "_radio", self.radio), patch.object(r, "_prep", prep), \
                patch.object(m, "set_discovery", listen, create=True), \
                patch.object(m, "request_peer_path", lookup, create=True), \
                patch.object(m, "status", return_value=json.dumps(plain)):
            status = json.loads(r.status())
            on, found, forced = (json.loads(reply) for reply in (
                r.set_discovery(True), r.request_peer_path(peer), r.request_peer_path(peer, True)))
            self.radio.online = False
            offline, off = json.loads(r.request_peer_path(peer)), json.loads(r.set_discovery(False))
            self.radio.online = True
        self.assertEqual(asked, [("set_discovery", True), ("request_peer_path", peer, False),
                                 ("request_peer_path", peer, True), ("set_discovery", False)])
        for reply in (on, found, forced, off):
            # Every field a status carries, so the screen keeps its link evidence, stamp and counters.
            self.assertEqual(reply.keys(), status.keys())
            self.assertEqual((reply["stamp"], reply["link_heard_ms"], reply["reconnects"]),
                             (status["stamp"], status["link_heard_ms"], status["reconnects"]))
        self.assertEqual((found["peer_lookup"]["refreshed"], forced["peer_lookup"]["refreshed"]), (False, True))
        # A lookup needs the radio online, as Send does. The passive switch is the engine's to judge.
        self.assertEqual(offline, dict(ok=False, error="Radio offline."))
        self.assertEqual((off["ok"], off["discovery_enabled"]), (True, True))
        time.sleep(0.2)
        self.assertEqual(len(self.ours.frames), frames)


if __name__ == "__main__":
    unittest.main()
