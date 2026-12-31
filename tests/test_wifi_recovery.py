"""Android Wi-Fi recovery through the real KISS codec, without a network or radio."""
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "messenger"), str(ROOT / "android/app/src/main/python"), str(ROOT / "tests")]
import messenger as m
import radio_runtime as r


HOST = "10.0.0.1"
PARAMS = r.radio_params(915000000, 125000, 7, 5, 13)
# Include both reserved KISS bytes in the response.
FINGERPRINT = b"\xc0\xdb" + bytes(range(30))
PROBES = [(r.DETECT, b"s"), (r.BOARD, b"\0"), (r.VERSION, b"\0"),
          (r.STATE, b"\xff"), (0x56, b"\x01")]


class Socket:
    def __init__(self, fingerprint=FINGERPRINT, state=b"\0"):
        self.writes = []
        self.closed = False
        replies = [(r.DETECT, b"F"), (r.BOARD, b"?"), (r.VERSION, b"\x01\x56"),
                   (r.STATE, state), (0x56, fingerprint)] + PARAMS + [(r.STATE, b"\x01")] + PARAMS
        self.chunks = [r.frame(*reply) for reply in replies]

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        self.writes.extend(r.Decoder().feed(data))

    def recv(self, size):
        return self.chunks.pop(0) if self.chunks else b""  # TCP EOF

    def close(self):
        self.closed = True


class Bridge(Socket):
    """Script GATT data and distinguish a dropped link from a terminal closure."""
    def isOpen(self):
        return bool(self.chunks) and not self.closed

    def available(self):
        return len(self.chunks[0])

    def read(self, size):
        return self.recv(size)

    def write(self, data):
        self.sendall(data)

    def writeDataIfConnected(self, data):
        self.write(data)
        return True

    def writePathRequestIfConnected(self, data):
        self.write(data)
        return True

    def canRecoverLink(self):
        return True

    def failureReason(self):
        return "Bluetooth connection closed."


class WifiRecovery(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.now = 100
        self.sockets = []
        self.connect = stack.enter_context(patch.object(
            r.socket, "create_connection", side_effect=lambda *a, **kw: self.sockets.pop(0)))
        stack.enter_context(patch("select.select", side_effect=lambda readers, *_: (readers, [], [])))
        stack.enter_context(patch.object(r.time, "monotonic", side_effect=lambda: self.now))
        self.worker = stack.enter_context(patch.object(r.threading.Thread, "start"))

        def init(port):
            port.detached = port.online = False
            port.rxb = port.frxb = port.txb = 0
        stack.enter_context(patch.object(r.Interface, "__init__", init))

    def configured(self):
        self.first = Socket()
        self.sockets.append(self.first)
        self.radio = r.Radio(r.Wifi(HOST), 5000)
        self.radio.owner = SimpleNamespace(inbound=lambda data, interface: None)
        self.radio.configure(PARAMS, reconnect_target=HOST)
        self.assertEqual(self.first.writes[:5], PROBES)
        self.assertTrue(self.radio.online)

    def recover(self, replacement):
        self.sockets.append(replacement)
        self.now += 15
        with patch.object(self.radio, "_idle", return_value=True):
            self.radio._recover()

    def test_invalid_fingerprint_rejected_before_configuration(self):
        blank = [sha256(bytes(6) + bytes([byte]) * 128).digest() for byte in (0, 255)]
        for digest in [bytes(32), b"\xff" * 32, FINGERPRINT[:-1], FINGERPRINT + b"x", *blank]:
            with self.subTest(digest=digest):
                sock = Socket(digest)
                self.sockets.append(sock)
                radio = r.Radio(r.Wifi(HOST), 5000)
                with self.assertRaises(m.UserError):
                    radio.configure(PARAMS, reconnect_target=HOST)
                radio.detach()
                self.assertEqual(sock.writes, PROBES)
                self.assertFalse(radio.online)

    def test_eof_reopens_same_board_once_preserving_counts(self):
        self.configured()
        self.radio.process_outgoing(b"sent once")
        self.first.chunks.append(r.frame(r.DATA, b"received"))
        self.radio.receive()
        self.assertTrue(self.first.closed)
        self.assertFalse(self.radio.online)
        self.assertTrue(self.radio.traffic()["reconnecting"])
        replacement = Socket()
        self.recover(replacement)
        self.assertTrue(self.radio.online)
        queries = [(cmd, bytes(4) if cmd in (r.FREQ, r.BW) else b"\xff") for cmd, _ in PARAMS]
        self.assertEqual(replacement.writes, PROBES + PARAMS + [(r.STATE, b"\x01")] + queries)
        self.assertNotIn(r.DATA, [kind for kind, _ in replacement.writes])
        self.assertEqual(self.connect.call_args.args[0], (HOST, 7633))
        counters = self.radio.traffic()
        self.assertEqual((counters["tx_bytes"], counters["rx_bytes"], counters["rx_frames"]), (9, 8, 1))
        self.assertEqual(counters["reconnects"], 1)
        self.assertFalse(counters["reconnecting"])
        self.radio._recover()
        self.assertEqual(self.connect.call_count, 2)
        self.worker.assert_called_once()

    def test_replacement_wrong_board_or_in_use_never_written(self):
        for sock, probes in [(Socket(FINGERPRINT[:-1] + b"x"), PROBES),
                             (Socket(state=b"\x01"), PROBES[:4])]:
            with self.subTest(probes=probes):
                self.configured()
                self.radio.receive()
                self.recover(sock)
                self.assertEqual(sock.writes, probes)
                self.assertTrue(sock.closed)
                self.assertFalse(self.radio.online)
                self.assertEqual(self.radio.traffic()["reconnects"], 0)
                self.assertFalse(self.radio.traffic()["reconnecting"])

    def test_status_attempts_once_in_foreground_and_backs_off_on_socket_loss(self):
        self.configured()
        self.radio.receive()
        self.connect.side_effect = [ConnectionRefusedError(), Socket()]
        self.connect.reset_mock()
        visible = False
        self.radio.foreground = SimpleNamespace(canReconnect=lambda: visible, elapsedSeconds=lambda: self.now)
        with patch.object(r, "_radio", self.radio), patch.object(r, "_prep", None), \
                patch.object(m, "status", return_value='{"ok":true}'), \
                patch.object(self.radio, "_idle", return_value=True):
            self.now += 15
            r.status()
            self.connect.assert_not_called()
            visible = True
            r.status()
            r.status()
            self.assertEqual(self.connect.call_count, 1)
            self.assertTrue(self.radio.traffic()["reconnecting"])
            self.now += 15
            r.status()
            self.assertEqual(self.connect.call_count, 2)
            self.assertTrue(self.radio.online)
            self.assertEqual(self.radio.traffic()["reconnects"], 1)

    def test_busy_lxmf_never_dials_even_with_only_old_unconfirmed_history(self):
        router = SimpleNamespace(stamp_gen_lock=r.threading.Lock(), outbound_processing_lock=r.threading.Lock(),
                                 pending_deferred_stamps={}, pending_outbound=[], direct_links={}, backchannel_links={})
        inbox = SimpleNamespace(storage_error=False, held={}, rows=[dict(state="unconfirmed")], router=router)
        with patch.object(m, "_active", return_value=inbox), \
                patch.object(r.RNS.Transport, "pending_links", []), patch.object(r.RNS.Transport, "active_links", []):
            self.assertTrue(r.Radio._idle())
            router.backchannel_links[0] = SimpleNamespace(status=r.RNS.Link.CLOSED)
            self.assertTrue(r.Radio._idle())
            for target, attr, busy in [(inbox, "storage_error", True), (inbox, "rows", [dict(state="queued")]),
                                       (router, "pending_deferred_stamps", {1: 1}), (router, "pending_outbound", [1]),
                                       (router, "direct_links", {1: 1}), (router, "backchannel_links", {1: 1}),
                                       (r.RNS.Transport, "pending_links", [1]), (r.RNS.Transport, "active_links", [1])]:
                with self.subTest(attr=attr), patch.object(target, attr, busy):
                    self.configured()
                    self.radio.receive()
                    self.now += 15
                    before = self.connect.call_count
                    self.radio._recover()
                    self.assertEqual(before, self.connect.call_count)
                    self.assertTrue(self.radio.detached)
                    self.assertFalse(self.radio.online)
            for lock in [router.stamp_gen_lock, router.outbound_processing_lock]:
                with lock:
                    self.assertFalse(r.Radio._idle())
                self.assertTrue(r.Radio._idle())

    def receiving(self):
        dest = object()
        link = SimpleNamespace(status=r.RNS.Link.ACTIVE, initiator=False, owner=dest,
                               incoming_resources=[], outgoing_resources=[], pending_requests=[])
        router = SimpleNamespace(stamp_gen_lock=r.threading.Lock(), outbound_processing_lock=r.threading.Lock(),
                                 pending_deferred_stamps={}, pending_outbound=[], direct_links={}, backchannel_links={})
        inbox = SimpleNamespace(storage_error=False, held={}, rows=[dict(state="received")], router=router, dest=dest)
        for p in (patch.object(m, "_active", return_value=inbox),
                  patch.object(r.RNS.Transport, "pending_links", []),
                  patch.object(r.RNS.Transport, "active_links", [link])):
            p.start()
            self.addCleanup(p.stop)
        return link

    def test_waits_without_dialing_for_the_receive_link_to_close(self):
        link = self.receiving()
        self.configured()
        self.radio.receive()
        deadline = self.radio.retry_until
        self.now += 15
        self.radio._recover()
        self.assertEqual(self.radio.retry_until, deadline)
        self.assertFalse(self.radio.online or self.radio.detached)
        self.assertEqual(self.radio.attempts, 0)
        link.status = r.RNS.Link.STALE
        self.now += 5
        self.radio._recover()
        self.assertEqual(self.connect.call_count, 1)
        link.status = r.RNS.Link.CLOSED
        self.sockets.append(Socket())
        self.now += 5
        self.radio._recover()
        self.assertEqual((self.radio.reconnects, self.connect.call_count), (1, 2))
        self.assertTrue(self.radio.online)

    def test_receive_link_cannot_extend_or_bypass_expiry(self):
        self.receiving()
        self.configured()
        self.radio.receive()
        deadline = self.radio.retry_until
        self.now += 15
        self.radio._recover()
        self.assertFalse(self.radio.detached)
        self.now = deadline
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_only_a_quiet_receive_link_can_wait(self):
        link = self.receiving()
        for key, value in (("initiator", True), ("owner", object()), ("status", -1),
                           ("incoming_resources", [1]), ("outgoing_resources", [1]), ("pending_requests", [1])):
            with self.subTest(field=key), patch.object(link, key, value):
                self.configured()
                self.radio.receive()
                before = self.connect.call_count
                self.now += 15
                self.radio._recover()
                self.assertTrue(self.radio.detached)
                self.assertEqual(self.connect.call_count, before)

    def test_background_during_handshake_prevents_radio_start(self):
        self.configured()
        self.radio.receive()
        sock = Socket()
        self.radio.foreground = SimpleNamespace(canReconnect=lambda: len(sock.writes) < len(PROBES),
                                                elapsedSeconds=lambda: self.now)
        self.recover(sock)
        self.assertEqual(sock.writes, PROBES)
        self.assertTrue(sock.closed and self.radio.detached)
        self.assertFalse(self.radio.online)

    def test_lost_consent_or_busy_session_during_readback_returns_board_to_standby(self):
        for revoked in (True, False):
            with self.subTest(revoked=revoked):
                self.configured()
                self.radio.receive()
                sock = Socket()
                sock.chunks.append(r.frame(r.STATE, b"\x00"))
                self.sockets.append(sock)
                self.now += 15
                granted = True
                self.radio.foreground = SimpleNamespace(canReconnect=lambda: granted, elapsedSeconds=lambda: self.now)

                def before_adoption():
                    nonlocal granted
                    if (r.STATE, b"\x01") not in sock.writes:
                        return True
                    granted = not revoked
                    return revoked  # Otherwise the queue became busy after configuration.

                with patch.object(self.radio, "_idle", side_effect=before_adoption):
                    self.radio._recover()
                self.assertTrue(sock.closed and self.radio.detached and self.radio.standby)
                self.assertFalse(self.radio.online or self.radio.reconnects)
                self.assertEqual(sock.writes[-2:], [(r.STATE, b"\x00"), (r.LEAVE, b"\xff")])
                self.assertNotIn(r.DATA, [kind for kind, _ in sock.writes])
                self.worker.assert_not_called()

    def test_stop_or_expiry_cancels_pending_retry(self):
        for stop in (True, False):
            with self.subTest(stop=stop):
                self.configured()
                self.radio.receive()
                self.assertTrue(self.radio.traffic()["reconnecting"])
                if stop:
                    self.radio.detach()
                else:
                    self.now += 120
                before = self.connect.call_count
                self.recover(Socket())
                self.assertEqual(self.connect.call_count, before)
                self.assertFalse(self.radio.traffic()["reconnecting"])
                self.assertFalse(self.radio.online)
                self.sockets.clear()

    def pending_direct(self, body="original", reconnect=True, *, bonded=False, before_receive=None):
        # Real LXMF pack, signing, queue, callbacks and disk history. Only
        # outbound processing and the two serial endpoints are simulated.
        from test_delivery_edges import DeliveryEdges
        case = DeliveryEdges()
        self.addCleanup(case.doCleanups)
        case.setUp()
        if bonded:
            self.replacement = Bridge()
            self.radio = r.Radio(r.Ble(Bridge()), 5000)
            self.radio.foreground = SimpleNamespace(canReconnect=lambda: True, elapsedSeconds=lambda: self.now,
                                                   reopenBonded=lambda until_ms: self.replacement)
            self.radio.configure(PARAMS, r.BONDED)
            self.radio.ifac_identity = None  # Unmasked interface as registered by RNS.
            r.RNS.Transport.interfaces = [self.radio]  # restored by DeliveryEdges
        else:
            self.configured()
        self.radio.wait_for_packet = True
        inbox = case.inbox
        router = inbox.router
        router.direct_links = {}
        router.backchannel_links = {}
        for attr in ("pending_links", "active_links"):
            p = patch.object(r.RNS.Transport, attr, [])
            p.start()
            self.addCleanup(p.stop)
        with patch.object(r, "_radio", self.radio), patch.object(r, "_prep", None):
            self.assertTrue(r.json.loads(r.send(case.address.hex(), body))["ok"])
        packet, = router.pending_outbound
        if not reconnect:
            self.radio.reconnect_target = None
        if before_receive is not None:
            before_receive(self.radio)
        self.radio.receive()
        self.now += 15
        if bonded:
            del router.process_outbound  # use LXMF's real cancellation and removal path
        return inbox, packet

    def path_request(self, radio):
        # Use the installed RNS encoder, intercepting send before any I/O.
        packet = radio.attempt.packet_ref()
        transport = r.RNS.Transport
        addr = r.RNS.Destination(None, r.RNS.Destination.OUT, r.RNS.Destination.PLAIN,
                                 transport.APP_NAME, "path", "request").hash
        for name, value in (("identity", SimpleNamespace(hash=b"i"*16)),
                            ("pr_destination_hash", addr), ("path_requests", {})):
            replacement = patch.object(transport, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        ext = bytes([r.RNS.Identity.EXTPAYLOADMARKER, 0]) + bytes(r.RNS.Identity.STAMPLENGTH)
        with patch.object(r.RNS.Packet, "send", autospec=True) as send:
            transport.request_path(packet.destination_hash, tag=b"t"*16, ext_payload=ext)
        query, = send.call_args.args
        query.pack()
        return bytes(query.raw)

    def test_accepted_lookup_lost_during_write_waits_for_drain_without_replay(self):
        def interrupted(radio):
            request = self.path_request(radio)
            first = radio.port.bridge
            with patch.object(first, "writePathRequestIfConnected", return_value=False) as write:
                radio.process_outgoing(request)
            write.assert_called_once_with(r.frame(r.DATA, request))
            self.assertFalse(radio.retry_until or radio.txb or radio.detached)
            self.assertTrue(radio.traffic()["ble_lookup_loss"])
            self.assertFalse(radio.ble_skipped_frame)
            first.closed = True

        inbox, packet = self.pending_direct(bonded=True, before_receive=interrupted)
        self.assertEqual(self.radio.retry_until, 220)
        self.radio._recover()
        self.assertFalse(self.radio.online)
        self.assertTrue(self.radio.retry_cancelled)
        self.assertEqual(self.replacement.writes, [])
        inbox.router.process_outbound()
        self.now += 2
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(self.radio.reconnects, 1)
        self.assertEqual(inbox.router.pending_outbound, [])
        self.assertNotIn(r.DATA, [cmd for cmd, _ in self.replacement.writes])
        self.assertEqual([row["state"] for row in inbox.rows], ["unconfirmed"])
        packet._LXMessage__mark_delivered()
        rows = r.json.loads(inbox.file.read_text())["rows"]
        self.assertEqual([(row["id"], row["state"]) for row in rows], [(packet.hash.hex(), "delivered")])

    def test_ordinary_or_stale_frames_cannot_use_path_write_recovery(self):
        def verify(radio):
            request = self.path_request(radio)
            first = radio.port.bridge
            attempt = radio.attempt
            msg = attempt.packet_ref()
            with patch.object(first, "writePathRequestIfConnected", return_value=True) as query, \
                    patch.object(first, "writeDataIfConnected", return_value=True) as data:
                radio.process_outgoing(request)
                self.assertEqual(query.call_count, 1)
                self.assertEqual(radio.txb, len(request))
                # Wrong flags, hops, control destination, context, target,
                # transport identity, extension marker, type and total length.
                for offset in (0, 1, 2, 18, 19, 35, 67, 68):
                    malformed = bytearray(request)
                    malformed[offset] ^= 1
                    radio.process_outgoing(bytes(malformed))
                radio.process_outgoing(request[:-1])
                radio.process_outgoing(request + b"x")
                stale = [(attempt, "settled", True), (attempt, "lost", True),
                         (attempt, "generation", -1), (attempt, "ident", "different"),
                         (attempt, "packet_ref", lambda: None), (msg, "state", msg.SENDING),
                         (msg, "signature_validated", False), (radio, "uncertain_send", True),
                         (radio, "attempt", None), (radio, "ifac_identity", object()),
                         (r.RNS.Transport, "USE_OUTBOUND_QUEUE", True),
                         (r.RNS.Transport, "interfaces", [])]
                for owner, attr, value in stale:
                    with patch.object(owner, attr, value):
                        radio.process_outgoing(request)
                self.assertEqual(query.call_count, 1)
                self.assertEqual(data.call_count, 10 + len(stale))

        self.pending_direct(bonded=True, before_receive=verify)

    def test_unconfirmed_lookup_failure_does_not_arm_reconnect(self):
        def fail(radio):
            first = radio.port.bridge
            with patch.object(first, "writePathRequestIfConnected", side_effect=OSError("private")):
                radio.process_outgoing(self.path_request(radio))
            self.assertTrue(radio.detached and first.closed)
            self.assertFalse(radio.txb or radio.online or radio.retry_until)
            self.assertEqual(radio.reconnect_error, "Bluetooth route lookup failed. Check delivery before resending.")

        self.pending_direct(bonded=True, before_receive=fail)

    def test_disconnected_before_data_does_not_retire_or_replay_packet(self):
        # The GATT disconnect arrived before the first byte. Reticulum
        # attempts to write on the closed link before receive notices EOF.
        def outbound_first(radio):
            first = radio.port.bridge
            first.closed = True
            with patch.object(first, "write", side_effect=OSError("closed")), \
                    patch.object(first, "writeDataIfConnected", return_value=False):
                radio.process_outgoing(b"pending")
            self.assertFalse(radio.detached)
            self.assertFalse(radio.retry_until)  # only the reader arms the deadline
            self.assertEqual(radio.txb, 0)
            self.assertNotIn(r.DATA, [kind for kind, _ in first.writes])

        inbox, packet = self.pending_direct(bonded=True, before_receive=outbound_first)
        self.assertTrue(self.radio.traffic()["ble_skipped_frame"])
        self.assertEqual(self.radio.retry_until, 220)
        self.assertFalse(self.radio.online)
        self.radio.process_outgoing(b"reader-first")
        self.radio._recover()
        self.assertFalse(self.radio.online)
        self.assertEqual(self.replacement.writes, [])
        inbox.router.process_outbound()
        self.now += 2
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(self.radio.reconnects, 1)
        self.assertEqual(inbox.router.pending_outbound, [])
        self.assertNotIn(r.DATA, [cmd for cmd, _ in self.replacement.writes])
        self.assertEqual([row["state"] for row in inbox.rows], ["unconfirmed"])
        packet._LXMessage__mark_delivered()
        rows = r.json.loads(inbox.file.read_text())["rows"]
        self.assertEqual([(row["id"], row["state"]) for row in rows], [(packet.hash.hex(), "delivered")])

    def test_bonded_cancel_is_not_settlement_and_never_resends(self):
        inbox, packet = self.pending_direct(bonded=True)
        router, kind = inbox.router, inbox.L.LXMessage
        self.assertEqual(packet.state, kind.OUTBOUND)
        self.now = self.radio.next_try
        with patch.object(router, "cancel_outbound", wraps=router.cancel_outbound) as cancel:
            self.radio._recover()
            self.radio._recover()
            cancel.assert_called_once_with(packet.message_id)
        self.assertEqual(packet.state, kind.CANCELLED)
        self.assertEqual(router.pending_outbound, [packet])
        self.assertFalse(self.radio.attempt.settled)
        self.assertFalse(self.radio.online or self.radio.detached)
        self.assertEqual(self.radio.attempts, 0)
        self.assertEqual(self.replacement.writes, [])
        self.now += 4
        router.process_outbound()
        self.assertTrue(self.radio.attempt.settled)
        self.assertEqual(router.pending_outbound, [])
        self.assertEqual(r.json.loads(inbox.file.read_text())["rows"][0]["state"], "unconfirmed")
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(self.radio.reconnects, 1)
        self.assertEqual(self.radio.traffic()["first_dial_ms"], 12000)
        self.assertTrue(self.radio.traffic()["retry_cancelled"])
        self.assertNotIn(r.DATA, [cmd for cmd, _ in self.replacement.writes])
        packet._LXMessage__mark_delivered()
        self.assertEqual([row["state"] for row in inbox.rows], ["delivered"])

    def test_bonded_never_cancels_live_work_or_unknown_packet(self):
        inbox, packet = self.pending_direct(bonded=True)
        router, kind = inbox.router, inbox.L.LXMessage
        active = SimpleNamespace(status=r.RNS.Link.ACTIVE)
        import copy
        for owner, attr, value in (
            (packet, "state", kind.SENDING), (packet, "representation", kind.RESOURCE),
            (packet, "defer_stamp", True), (packet, "signature_validated", False),
            (packet, "message_id", b"other"), (router, "pending_outbound", [copy.copy(packet)]),
            (router, "direct_links", {1: active}), (router, "backchannel_links", {1: active}),
            (r.RNS.Transport, "active_links", [active]), (r.RNS.Transport, "pending_links", [active]),
            (r.RNS.Transport, "USE_OUTBOUND_QUEUE", True),
            (r.RNS.Transport, "interfaces", [self.radio, object()]),
        ):
            with self.subTest(attr=attr), patch.object(owner, attr, value), \
                    patch.object(router, "cancel_outbound") as cancel:
                self.radio._recover()
                cancel.assert_not_called()
                self.assertFalse(self.radio.online or self.radio.detached)
        with router.outbound_processing_lock:
            self.radio._recover()
        self.assertEqual(packet.state, kind.OUTBOUND)
        self.assertEqual(self.radio.attempts, 0)
        self.assertEqual(self.radio.retry_until, 220)

    def test_bonded_proof_wins_before_cancellation_sweep(self):
        inbox, packet = self.pending_direct(bonded=True)
        self.radio._recover()
        self.assertTrue(self.radio.retry_cancelled)
        packet._LXMessage__mark_delivered()
        self.radio._recover()
        self.assertEqual(self.replacement.writes, [])
        inbox.router.process_outbound()
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual([row["state"] for row in inbox.rows], ["delivered"])
        self.assertNotIn(r.DATA, [cmd for cmd, _ in self.replacement.writes])

    def test_bonded_missing_cancellation_callback_fails_closed(self):
        inbox, packet = self.pending_direct(bonded=True)
        self.radio._recover()
        packet.failed_callback = None
        inbox.router.process_outbound()
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.replacement.writes, [])

    def test_waits_for_failed_attempt_then_reopens_without_replay(self):
        inbox, packet = self.pending_direct()
        replacement = Socket()
        self.sockets.append(replacement)
        self.radio._recover()
        self.assertEqual(self.radio.attempts, 0)
        self.assertFalse(self.radio.detached or self.radio.online)
        self.assertEqual(self.radio.retry_until, 220)
        self.assertEqual(inbox.rows[0]["state"], "queued")
        inbox.router.pending_outbound.remove(packet)
        packet.failed_callback(packet)
        self.assertEqual(inbox.rows[0]["state"], "unconfirmed")
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(self.radio.reconnects, 1)
        self.assertNotIn(r.DATA, [kind for kind, _ in replacement.writes])
        self.assertEqual(len(inbox.rows), 1)
        self.assertEqual(r.json.loads(inbox.file.read_text())["rows"][0]["state"], "unconfirmed")
        packet._LXMessage__mark_delivered()
        self.assertEqual(inbox.rows[0]["state"], "delivered")
        self.assertEqual(len(inbox.rows), 1)

    def test_receipt_before_router_removal_cannot_open_socket(self):
        inbox, packet = self.pending_direct()
        packet._LXMessage__mark_delivered()
        self.radio._recover()
        self.assertFalse(self.radio.online or self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)
        inbox.router.pending_outbound.clear()
        self.sockets.append(Socket())
        self.radio._recover()
        self.assertTrue(self.radio.online)
        self.assertEqual(inbox.rows[0]["state"], "delivered")

    def test_draining_locks_do_not_consume_a_dial_or_reset_deadline(self):
        inbox, packet = self.pending_direct()
        for lock in (inbox.router.outbound_processing_lock, inbox.router.stamp_gen_lock):
            with lock:
                self.radio._recover()
                self.assertFalse(self.radio.online or self.radio.detached)
                self.assertEqual(self.radio.retry_until, 220)
                self.assertEqual(self.radio.attempts, 0)
        inbox.router.pending_outbound.clear()
        packet.failed_callback(packet)
        self.sockets.append(Socket())
        self.radio._recover()
        self.assertTrue(self.radio.online)

    def test_completed_row_can_rotate_out_of_history(self):
        inbox, packet = self.pending_direct()
        packet._LXMessage__mark_delivered()
        inbox.router.pending_outbound.clear()
        inbox.rows.clear()
        self.sockets.append(Socket())
        self.radio._recover()
        self.assertTrue(self.radio.online)

    def test_connect_once_preserves_uncertainty_but_never_dials(self):
        inbox, packet = self.pending_direct(reconnect=False)
        inbox.router.pending_outbound.clear()
        packet.failed_callback(packet)
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(inbox.rows[0]["state"], "unconfirmed")
        self.assertEqual(self.connect.call_count, 1)

    def test_missing_terminal_callback_cannot_reopen(self):
        inbox, _ = self.pending_direct()
        inbox.router.pending_outbound.clear()
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_second_queue_entry_cannot_reopen(self):
        inbox, packet = self.pending_direct()
        inbox.router.pending_outbound.append(packet)
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_no_retry_after_ambiguous_handoff(self):
        self.pending_direct()
        self.radio.uncertain_send = True
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_resource_remains_terminal(self):
        inbox, packet = self.pending_direct("r"*1800)
        self.assertEqual(packet.representation, inbox.L.LXMessage.RESOURCE)
        self.assertIsNone(self.radio.attempt)
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_expiry_during_wait_does_not_restart_clock(self):
        inbox, packet = self.pending_direct()
        self.radio._recover()
        self.assertFalse(self.radio.detached)
        self.now = self.radio.retry_until
        inbox.router.pending_outbound.clear()
        packet.failed_callback(packet)
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_storage_error_and_late_consent_loss_block_reconnect(self):
        inbox, packet = self.pending_direct()
        self.radio._recover()
        inbox.router.pending_outbound.clear()
        packet.failed_callback(packet)
        visible = False
        self.radio.foreground = SimpleNamespace(canReconnect=lambda: visible, elapsedSeconds=lambda: self.now)
        self.radio._recover()
        self.assertFalse(self.radio.detached or self.radio.online)
        inbox.storage_error = True
        visible = True
        self.radio._recover()
        self.assertTrue(self.radio.detached)
        self.assertEqual(self.connect.call_count, 1)

    def test_timeout_distinguishes_missed_window_from_unsuccessful_attempts(self):
        for attempts in (0, 1, 6):
            with self.subTest(attempts=attempts):
                self.configured()
                self.radio.receive()
                with patch.object(self.radio, "_idle", return_value=True), \
                        patch.object(r, "Wifi", side_effect=ConnectionRefusedError()) as dial:
                    for _ in range(attempts):
                        self.now = self.radio.next_try
                        self.radio._recover()
                    self.now = self.radio.retry_until
                    self.radio._recover()
                    self.assertEqual(dial.call_count, attempts)
                result = self.radio.traffic()
                self.assertEqual(result["reconnect_attempts"], attempts)
                self.assertEqual("before any attempt" in result["reconnect_error"], attempts == 0)
                if attempts:
                    self.assertIn(f"{attempts} unsuccessful", result["reconnect_error"])
                self.assertTrue(self.radio.detached)
                self.assertFalse(result["reconnecting"])

    def test_manual_stop_and_terminal_reports_never_reopen(self):
        for event in (None, r.frame(r.STATE, b"\0"), r.frame(r.ERROR, b"\x01")):
            with self.subTest(event=event):
                self.configured()
                before = self.connect.call_count
                if event is None:
                    self.radio.detach()
                else:
                    self.first.chunks.append(event)
                    self.radio.receive()
                self.recover(Socket())
                self.assertFalse(self.radio.online)
                self.assertFalse(self.radio.traffic()["reconnecting"])
                self.assertEqual(self.connect.call_count, before)
                self.sockets.clear()

    def test_ble_reopens_original_bridge_with_fresh_framing_and_no_data(self):
        first, second = Bridge(), Bridge()
        radio = r.Radio(r.Ble(first), 5000)
        self.now = 100.008  # A float round trip must not truncate the millisecond.
        attempts = iter([None, second])
        deadlines = []

        def dial(until_ms):
            deadlines.append(until_ms)
            return next(attempts)

        radio.foreground = SimpleNamespace(canReconnect=lambda: True, elapsedSeconds=lambda: self.now,
                                           reopenBonded=dial)
        radio.configure(PARAMS, r.BONDED)
        first.chunks.append(b"\xc0\x00\xdb")
        radio.receive()
        self.assertTrue(first.closed and radio.retry_until)
        with patch.object(radio, "_idle", return_value=True):
            self.now += 10
            radio._recover()
            self.assertFalse(radio.online)
            self.now += 10
            radio._recover()
        self.assertTrue(radio.online)
        self.assertIs(radio.port.bridge, second)
        self.assertEqual(deadlines, [220008, 220008])
        self.assertEqual(radio.reconnects, 1)
        self.assertEqual(second.writes[:5], PROBES)
        self.assertNotIn(r.DATA, [cmd for cmd, _ in second.writes])
        self.connect.assert_not_called()

    def test_missing_heartbeat_callback_requires_bridge_consent_and_idle_session(self):
        for eligible, idle in ((False, True), (True, False), (True, True)):
            with self.subTest(eligible=eligible, idle=idle):
                first, replacement = Bridge(), Bridge()
                radio = r.Radio(r.Ble(first), 5000)
                radio.foreground = SimpleNamespace(canReconnect=lambda: True, elapsedSeconds=lambda: self.now,
                                                   reopenBonded=lambda until_ms: replacement)
                radio.configure(PARAMS, r.BONDED)
                first.canRecoverLink = lambda: eligible
                with patch.object(r.time, "monotonic", side_effect=[self.now, self.now+2]), \
                        patch.object(first, "write", side_effect=OSError) as stalled:
                    radio.receive()
                # The failed heartbeat is followed by a best-effort standby on the old bridge.
                self.assertEqual([call.args[0] for call in stalled.call_args_list],
                                 [b"\xc0\x08\x73\xc0", r.frame(r.STATE, b"\x00")])
                self.assertEqual(bool(radio.retry_until), eligible)
                self.assertFalse(radio.online)
                self.now += 10
                with patch.object(radio, "_idle", return_value=idle):
                    radio._recover()
                self.assertEqual(radio.online, eligible and idle)
                self.assertEqual(replacement.writes[:5], PROBES if radio.online else [])
                self.assertNotIn(r.DATA, [cmd for cmd, _ in replacement.writes])

    def test_ble_missing_reply_requires_a_live_uart_at_the_deadline(self):
        for open_at_deadline in (False, True):
            bridge = Bridge()
            radio = r.Radio(r.Ble(bridge), 5000)
            radio.configure(PARAMS, r.BONDED)
            eligible = []
            bridge.canRecoverLink = lambda: bool(eligible)
            def expired():
                if open_at_deadline:
                    eligible.append(True)
            bridge.noteMissingHeartbeat = expired
            def silence():
                self.now += 2
                return b""
            with patch.object(radio.port, "poll", side_effect=silence):
                radio.receive()
            self.assertGreaterEqual(bridge.writes.count((r.DETECT, b"\x73")), 2)
            self.assertEqual(bool(radio.retry_until), open_at_deadline)
            self.assertFalse(radio.online)
            self.assertTrue(bridge.closed)
            self.assertNotIn(r.DATA, [kind for kind, _ in bridge.writes])
            if not open_at_deadline:
                self.assertEqual(radio.reconnect_error, bridge.failureReason())

    def test_only_direct_bonded_mode_uses_the_disconnect_guard(self):
        for direct, target in [(True, r.BONDED), (True, None), (False, r.BONDED)]:
            first = Bridge()
            radio = r.Radio(r.Ble(first), 5000)
            radio.configure(PARAMS, r.BONDED)
            radio.wait_for_packet, radio.reconnect_target = direct, target
            with patch.object(first, "writeDataIfConnected", wraps=first.writeDataIfConnected) as guard:
                radio.process_outgoing(b"test")
                self.assertEqual(guard.call_count, int(direct and target is r.BONDED))
            self.assertEqual([data for kind, data in first.writes if kind == r.DATA], [b"test"])
            self.assertEqual(radio.txb, 4)
            self.assertFalse(radio.ble_skipped_frame)

    def test_ble_terminal_reasons_are_fixed_and_do_not_arm_reconnect(self):
        for event, expected in [(r.ERROR, "The radio reported an error."),
                                (r.STATE, "The radio left its active state."),
                                (None, "Bluetooth read failed.")]:
            first = Bridge()
            radio = r.Radio(r.Ble(first), 5000)
            radio.configure(PARAMS, r.BONDED)
            if event is None:
                with patch.object(first, "isOpen", side_effect=RuntimeError("private")):
                    radio.receive()
            else:
                first.chunks.append(r.frame(event, b"\x00"))
                radio.receive()
            self.assertFalse(radio.retry_until or radio.online)
            self.assertTrue(radio.detached)
            self.assertEqual(radio.reconnect_error, expected)

    def test_submitted_data_failure_and_invalid_bridge_result_stay_terminal(self):
        for outcome in ("exception", None, 0):
            first = Bridge()
            radio = r.Radio(r.Ble(first), 5000)
            radio.configure(PARAMS, r.BONDED)
            radio.wait_for_packet = True
            with patch.object(first, "writeDataIfConnected", return_value=outcome,
                              side_effect=OSError("private") if outcome == "exception" else None):
                radio.process_outgoing(b"ambiguous")
            self.assertFalse(radio.retry_until or radio.online or radio.txb)
            self.assertTrue(radio.detached and first.closed)
            self.assertEqual(radio.reconnect_error, "Bluetooth data write failed. Check delivery before resending.")

    def test_ble_overflow_or_data_write_failure_is_terminal(self):
        for overflow in (True, False):
            first = Bridge()
            radio = r.Radio(r.Ble(first), 5000)
            radio.configure(PARAMS, r.BONDED)
            if overflow:
                first.canRecoverLink = lambda: False
                radio.receive()
            else:
                with patch.object(first, "write", side_effect=OSError):
                    radio.process_outgoing(b"uncertain")
            self.assertFalse(radio.retry_until or radio.online)
            self.assertTrue(first.closed and radio.detached)

    def test_ble_bridge_timeout_retires_the_retry_in_the_same_poll(self):
        first = Bridge()
        radio = r.Radio(r.Ble(first), 5000)

        def expire(until_ms):
            self.now = until_ms / 1000
            return None

        radio.foreground = SimpleNamespace(canReconnect=lambda: True, elapsedSeconds=lambda: self.now,
                                           reopenBonded=expire)
        radio.configure(PARAMS, r.BONDED)
        radio.receive()
        self.now = radio.retry_until - 1
        with patch.object(radio, "_idle", return_value=True):
            radio._recover()
        self.assertTrue(radio.detached and first.closed)
        self.assertIn("expired during Bluetooth setup", radio.reconnect_error)
        self.assertFalse(radio.online or radio.retry_until or radio.reconnects)
        self.worker.assert_not_called()

    def test_late_ble_recovery_never_uses_a_partial_session_after_expiry(self):
        # Model a phone scheduled near the end of the retry window. The Android
        # elapsed clock can advance during a read even if the uptime clock stalls.
        for boundary in (r.DEVICE_HASH, r.STATE):
            with self.subTest(boundary=boundary):
                first, candidate = Bridge(), Bridge()
                radio = r.Radio(r.Ble(first), 5000)
                elapsed = self.now
                radio.foreground = SimpleNamespace(canReconnect=lambda: True,
                                                   elapsedSeconds=lambda: elapsed,
                                                   reopenBonded=lambda until_ms: candidate)
                radio.configure(PARAMS, r.BONDED)
                radio.receive()
                deadline = radio.retry_until
                elapsed = deadline - 1
                trigger = (boundary, b"\x01")
                read = candidate.read

                def pause_on_reply(size):
                    nonlocal elapsed
                    packet = read(size)
                    if candidate.writes[-1] == trigger:
                        elapsed = deadline
                        # The scripted normal readback queries never happen.
                        # The only reply after activation is the standby ACK.
                        if boundary == r.STATE:
                            candidate.chunks[:] = [r.frame(r.STATE, b"\x00")]
                    return packet

                with patch.object(candidate, "read", side_effect=pause_on_reply), \
                        patch.object(radio, "_idle", return_value=True):
                    radio._recover()
                self.assertEqual(elapsed, deadline)
                self.assertTrue(radio.detached and candidate.closed)
                self.assertFalse(radio.online or radio.retry_until or radio.reconnects)
                if boundary == r.DEVICE_HASH:
                    self.assertEqual(candidate.writes, PROBES)
                else:
                    self.assertTrue(radio.standby)
                    self.assertEqual(candidate.writes[:len(PROBES)], PROBES)
                    self.assertEqual(candidate.writes[-3:], [
                        (r.STATE, b"\x01"), (r.STATE, b"\x00"), (r.LEAVE, b"\xff")])
                self.assertNotIn(r.DATA, [cmd for cmd, _ in candidate.writes])

    def test_ble_stop_or_deadline_during_connect_prevents_all_probes(self):
        for timeout in (False, True):
            first, second = Bridge(), Bridge()
            radio = r.Radio(r.Ble(first), 5000)
            visible = True
            def dial(until_ms):
                nonlocal visible
                if timeout:
                    self.now += 22
                else:
                    visible = False
                return second
            radio.foreground = SimpleNamespace(canReconnect=lambda: visible, elapsedSeconds=lambda: self.now,
                                               reopenBonded=dial)
            radio.configure(PARAMS, r.BONDED)
            radio.receive()
            self.now += 105
            with patch.object(radio, "_idle", return_value=True):
                radio._recover()
            self.assertTrue(second.closed and radio.detached)
            self.assertEqual(second.writes, [])
            self.assertFalse(radio.online)


if __name__ == "__main__":
    unittest.main()
