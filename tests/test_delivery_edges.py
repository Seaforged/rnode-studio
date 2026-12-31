"""Storage and LXMF boundary regressions. Temporary profiles only, no network."""
from contextlib import ExitStack
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import weakref
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import LXMF
import RNS
import messenger as m


def _exit_at_handoff(folder, accepted):
    """Exit during a real send. Only the OS can release the profile lock."""
    case = DeliveryEdges()
    case._setup_inbox(folder)
    case.inbox.handle = m._exclusive(folder)
    m._write(folder / "identity", case.local.get_private_key())
    router = case.inbox.router
    dispatch = router.handle_outbound

    def interrupt(msg):
        if accepted:
            dispatch(msg)
            case.assertEqual(router.pending_outbound, [msg])
        os._exit(72 if accepted else 71)

    router.handle_outbound = interrupt
    m.send(case.address.hex(), "interrupted")
    raise AssertionError("The send never reached the interruption point")


class DeliveryEdges(unittest.TestCase):
    def test_local_stamp_status_requires_an_actual_stamp(self):
        def state():
            return json.loads(self.inbox.snapshot())["destination_stamp"]
        self.assertIsNone(state())
        with patch.object(RNS.Transport, "STAMP_DESTINATIONS", True):
            self.inbox.dest.stamp = None
            self.assertEqual(state(), "pending")
            self.inbox.dest.stamp = bytes(RNS.Identity.STAMPLENGTH)
            self.assertEqual(state(), "ready")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self._setup_inbox(Path(temp.name))

    def _setup_inbox(self, folder):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.inbox = m._Inbox(folder, "Test")
        self.inbox.R, self.inbox.L = RNS, LXMF
        self.peer = RNS.Identity()
        self.local = RNS.Identity()
        stack.enter_context(patch.object(m, "_session", self.inbox))
        stack.enter_context(patch.object(RNS.Transport, "register_destination", lambda dest: None))
        stack.enter_context(patch.object(RNS.Transport, "STAMP_DESTINATIONS", False))
        self.link = NS(online=True, detached=False)
        stack.enter_context(patch.object(RNS.Transport, "interfaces", [self.link]))
        stack.enter_context(patch.object(RNS.Transport, "has_path", lambda dest: True))
        self.inbox.dest = RNS.Destination(self.local, RNS.Destination.IN, RNS.Destination.SINGLE, "lxmf", "delivery")
        dest = RNS.Destination(self.peer, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        self.address = dest.hash
        identities = {self.inbox.dest.hash: self.local, self.address: self.peer}
        stack.enter_context(patch.object(RNS.Identity, "recall", lambda address, **kw: identities.get(address)))
        # Use the pinned router's actual packing and stamp logic without starting workers.
        router = object.__new__(LXMF.LXMRouter)
        router.outbound_stamp_costs = {}
        router.available_tickets = {"outbound": {}}
        router.outbound_processing_lock = threading.Lock()
        router.process_outbound = lambda: None
        router.pending_outbound = []
        router.stamp_gen_lock = threading.Lock()
        router.pending_deferred_stamps = {}
        self.inbox.router = router

    def envelope(self, method=LXMF.LXMessage.DIRECT, text="awaiting signature", fields=None):
        src = RNS.Destination(self.peer, RNS.Destination.IN, RNS.Destination.SINGLE, "lxmf", "delivery")
        dest = RNS.Destination(self.local, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        msg = LXMF.LXMessage(dest, src, text, desired_method=method, fields=fields or {})
        msg.pack()
        with patch.object(RNS.Identity, "recall", return_value=None):
            incoming = LXMF.LXMessage.unpack_from_bytes(msg.packed, original_method=method)
        incoming.method = method
        return incoming

    def hold(self, msg):
        with patch.object(m.threading.Thread, "start"):
            self.inbox.incoming(msg)
        return next(iter(self.inbox.held.items()))

    def test_first_contact_keeps_envelope_only_until_verified(self):
        for method in (LXMF.LXMessage.DIRECT, LXMF.LXMessage.OPPORTUNISTIC):
            msg = self.envelope(method, "private " + str(method))
            ident, item = self.hold(msg)
            exposed = self.inbox.snapshot()
            self.assertEqual(json.loads(exposed)["pending_verification"], 1)
            self.assertNotIn(msg.content.decode(), exposed)
            if self.inbox.file.exists():
                self.assertNotIn(msg.content, self.inbox.file.read_bytes())
            else:
                self.assertNotIn(msg.source_hash.hex(), exposed)
            with patch.object(RNS.Identity, "recall", return_value=None), \
                    patch.object(RNS.Transport, "request_path") as request:
                self.inbox._verify_one(ident, item)
                request.assert_not_called()
            self.assertIn(ident, self.inbox.held)
            self.inbox._verify_one(ident, item)
            self.inbox._verify_one(ident, item)
            self.assertFalse(self.inbox.held)
            self.assertEqual(sum(r["id"] == ident for r in self.inbox.rows), 1)
            self.assertEqual(self.inbox.rows[-1]["text"], msg.content.decode())

    def test_held_signature_corruption_and_known_invalid_are_discarded(self):
        msg = self.envelope()
        data = bytearray(msg.packed)
        data[32] ^= 1
        msg.packed = bytes(data)
        self.inbox._verify_one(*self.hold(msg))
        msg.unverified_reason = LXMF.LXMessage.SIGNATURE_INVALID
        self.inbox.incoming(msg)
        self.assertFalse(self.inbox.held)
        self.assertFalse(self.inbox.file.exists())

    def test_held_ticket_must_be_verified_and_cannot_displace_a_newer_ticket(self):
        router = object.__new__(m._router_class(LXMF, RNS))
        router.available_tickets = {"outbound": {}}
        self.inbox.router = router
        old = [m.time.time()+60, bytes(LXMF.LXMessage.TICKET_LENGTH)]
        new = [m.time.time()+120, b"A"*LXMF.LXMessage.TICKET_LENGTH]
        def hold_ticket(ticket, text):
            return self.hold(self.envelope(text=text, fields={LXMF.FIELD_TICKET: ticket}))
        item = hold_ticket(old, "slow")
        self.assertIsNone(router.get_outbound_ticket(self.address))
        with patch.object(router, "save_available_tickets") as save:
            router.remember_ticket(self.address, new)
            self.inbox._verify_one(*item)
            self.assertEqual(router.get_outbound_ticket(self.address), new[1])
            save.assert_not_called()
            router.available_tickets["outbound"].clear()
            for index, bad in enumerate(([0, old[1]], [new[0], b""], ["invalid", new[1]])):
                self.inbox._verify_one(*hold_ticket(bad, str(index)))
                self.assertIsNone(router.get_outbound_ticket(self.address))
            self.inbox._verify_one(*hold_ticket(old, "valid"))
            self.assertEqual(router.get_outbound_ticket(self.address), old[1])
            save.assert_called_once()
            self.assertEqual(len(self.inbox.rows), 5)

    def test_late_verification_does_not_replace_concurrent_delivery(self):
        msg = self.envelope()
        item = self.hold(msg)
        self.inbox.incoming(msg)
        with patch.object(msg, "signature_validated", True):
            self.inbox.incoming(msg)
        self.inbox._verify_one(*item)
        self.assertFalse(self.inbox.held)
        self.assertEqual(len(self.inbox.rows), 1)

    def test_held_text_preserves_local_arrival_order_across_restart(self):
        self.inbox.add("e"*64, self.address, "prior session", False)
        restored = m._Inbox(self.inbox.folder, "Test")
        restored.L, restored.R, restored.dest = LXMF, RNS, self.inbox.dest
        self.inbox = restored
        first = self.envelope(text="first")
        second = self.envelope(text="second")
        with patch.object(m.time, "time", return_value=1234567890):
            self.hold(first)
            self.hold(second)
            self.inbox.add("f"*64, self.address, "third", True)
        for id_, item in reversed(list(self.inbox.held.items())):
            self.inbox._verify_one(id_, item)
        rows = m._Inbox(self.inbox.folder, "Test").rows
        self.assertEqual([r["text"] for r in rows], ["prior session","first","second","third"])
        self.assertEqual({r["timestamp"] for r in rows[1:]}, {1234567890})

    def test_verification_caps_duplicates_expiry_and_shutdown(self):
        first = self.envelope()
        ident, item = self.hold(first)
        self.inbox.incoming(first)
        with patch.object(m, "MAX_PER_SOURCE", 1):
            self.inbox.incoming(self.envelope(text="overflow"))
        with patch.object(m, "MAX_UNVERIFIED", 1):
            self.inbox.incoming(self.envelope(text="global overflow"))
        self.assertEqual(self.inbox.expired_unverified, 2)
        self.assertEqual(len(self.inbox.held), 1)
        with patch.object(m.time, "monotonic", return_value=item[0]):
            self.inbox._verify_one(ident, item)
        self.assertFalse(self.inbox.held)
        self.assertEqual(self.inbox.expired_unverified, 3)
        late = self.hold(self.envelope(text="late"))
        with patch.object(self.inbox.router, "exit_handler"), patch.object(RNS.Reticulum, "exit_handler"):
            self.assertTrue(json.loads(m.shutdown())["ok"])
        self.inbox._verify_one(*late)
        self.assertFalse(self.inbox.held)
        self.assertFalse(self.inbox.file.exists())

    def test_unsupported_oversize_and_unbound_messages_are_never_held(self):
        msg = self.envelope()
        for field, value in [("method", LXMF.LXMessage.PROPAGATED), ("method", LXMF.LXMessage.UNKNOWN),
                             ("source_hash", self.inbox.dest.hash), ("destination_hash", self.address),
                             ("content", b"x" * (m.MAX_TEXT + 1)), ("content", b"\xff"),
                             ("packed", msg.packed + bytes(m.MAX_ENVELOPE)), ("packed", b"unrelated")]:
            with patch.object(msg, field, value):
                self.inbox.incoming(msg)
        self.assertFalse(self.inbox.held)
        self.assertFalse(self.inbox.file.exists())

    def test_offline_after_poll_refuses_announce_and_cached_send(self):
        self.assertTrue(json.loads(m.status())["connected"])
        self.link.online = False
        with patch.object(self.inbox.router, "announce") as announce, \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            for result in (json.loads(m.announce()), json.loads(m.send(self.address.hex(), "keep draft"))):
                self.assertFalse(result["ok"])
                self.assertIn("offline", result["error"])
                self.assertNotIn("warning", result)
            announce.assert_not_called()
            dispatch.assert_not_called()
        self.assertEqual(self.inbox.rows, [])
        self.assertFalse(self.inbox.file.exists())

    def test_no_path_request_when_lookup_loses_last_interface(self):
        def lost(address):
            self.link.online = False
            return False
        with patch.object(RNS.Transport, "has_path", side_effect=lost), \
                patch.object(RNS.Transport, "request_path") as request:
            reply = json.loads(m.send(self.address.hex(), "keep draft"))
            self.assertFalse(reply["ok"])
            self.assertIn("offline", reply["error"])
            request.assert_not_called()
        self.assertFalse(self.inbox.file.exists())

    def test_lost_path_lookup_is_read_only_until_a_new_send(self):
        peer = self.address.hex()
        with patch.object(RNS.Transport, "has_path", return_value=False) as path, \
                patch.object(RNS.Transport, "request_path") as request, \
                patch.object(self.inbox.router, "announce") as announce, \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            refused = json.loads(m.send(peer, "do not replay"))
            self.assertFalse(refused["ok"])
            self.assertEqual(refused["path_peer"], peer)
            self.assertEqual(refused["path_state"], "missing_path")
            self.assertNotIn("do not replay", str(refused))
            self.assertEqual(json.loads(m.status())["path_state"], "missing_path")
            path.return_value = True
            with patch.object(RNS.Identity, "recall", return_value=None):
                self.assertEqual(json.loads(m.status())["path_state"], "missing_identity")
            with patch.object(RNS.Identity, "recall", return_value=self.local):
                self.assertEqual(json.loads(m.status())["path_state"], "invalid")
            self.assertEqual(json.loads(m.status())["path_state"], "known")
            self.link.online = False
            self.assertEqual(json.loads(m.status())["path_state"], "offline")
            self.link.online = True
            path.return_value = False
            self.assertEqual(json.loads(m.status())["path_state"], "missing_path")
            self.assertEqual(self.inbox.rows, [])
            self.assertFalse(self.inbox.file.exists())
            request.assert_called_once_with(self.address)
            announce.assert_not_called()
            dispatch.assert_not_called()
            path.return_value = True
            self.assertTrue(json.loads(m.send(peer, "new text"))["ok"])
            dispatch.assert_called_once()
            self.assertNotIn("path_peer", json.loads(m.status()))
            self.assertEqual([row["text"] for row in self.inbox.rows], ["new text"])

    def test_explicit_lookup_is_bounded_and_refuses_a_pending_send(self):
        peer = self.address.hex()
        with patch.object(RNS.Transport, "request_path") as request, \
                patch.object(m.time, "monotonic", return_value=30) as clock, \
                patch.object(RNS.Transport, "has_path", return_value=False):
            first = json.loads(m.request_path(peer))
            self.assertTrue(first["ok"])
            self.assertEqual(first["path_until_monotonic"], 60)
            clock.return_value = 31.99
            self.assertEqual(json.loads(m.request_path(peer))["path_state"], "missing_path")
            refused = json.loads(m.send(peer, "keep"))
            self.assertFalse(refused["ok"])
            self.assertEqual(refused["path_until_monotonic"], 60)
            request.assert_called_once_with(self.address)
            clock.return_value = 59.99
            self.assertEqual(json.loads(m.status())["path_until_monotonic"], 60)
            clock.return_value = 60
            expired = json.loads(m.status())
            self.assertNotIn("path_state", expired)
            self.assertNotIn("path_until_monotonic", expired)
            self.inbox.add("a"*64, self.address, "waiting", True)
            self.assertFalse(json.loads(m.request_path(peer))["ok"])
            self.assertFalse(json.loads(m.request_path(self.inbox.dest.hash.hex()))["ok"])
            request.assert_called_once_with(self.address)

    def test_discovery_waits_for_router_transitions_without_blocking(self):
        router = self.inbox.router
        peer = self.address.hex()
        with patch.object(RNS.Transport, "has_path", return_value=False), \
                patch.object(RNS.Transport, "request_path") as request:
            for lock in (router.stamp_gen_lock, router.outbound_processing_lock):
                with lock:
                    self.assertFalse(json.loads(m.request_path(peer))["ok"])
                self.assertFalse(router.stamp_gen_lock.locked())
                self.assertFalse(router.outbound_processing_lock.locked())
            request.assert_not_called()
            # Pending work for another address cannot be unblocked by this lookup.
            router.pending_outbound.append(NS(destination_hash=b"x"*16))
            self.assertTrue(json.loads(m.request_path(peer))["ok"])
            request.assert_called_once_with(self.address)

    def test_live_path_is_only_a_cache_hit_and_invalid_lookup_sends_nothing(self):
        with patch.object(RNS.Transport, "request_path") as request:
            hit = json.loads(m.request_path(self.address.hex()))
            self.assertEqual(hit["path_state"], "known")
            self.assertNotIn("path_until_monotonic", hit)
            self.assertTrue(hit["ok"])
            self.assertNotIn("path_state", json.loads(m.status()))
            other = "12" * 16
            self.assertEqual(json.loads(m.request_path(other))["path_state"], "missing_identity")
            request.assert_called_once_with(bytes.fromhex(other))
            request.reset_mock()
            self.assertEqual(json.loads(m.request_path(self.address.hex()))["path_state"], "known")
            self.assertNotIn("path_state", json.loads(m.status()))
            self.link.online = False
            self.assertFalse(json.loads(m.request_path(self.address.hex()))["ok"])
            self.link.online = True
            with patch.object(RNS.Identity, "recall", return_value=self.local):
                self.assertFalse(json.loads(m.request_path(self.address.hex()))["ok"])
            request.assert_not_called()

    def test_online_custom_interface_allows_announce_and_path_request(self):
        self.link.online = False
        RNS.Transport.interfaces.append(NS(online=True))
        with patch.object(self.inbox.router, "announce") as announce, \
                patch.object(RNS.Transport, "has_path", return_value=False), \
                patch.object(RNS.Transport, "request_path") as request:
            self.assertTrue(json.loads(m.announce())["ok"])
            announce.assert_called_once_with(self.inbox.dest.hash)
            reply = json.loads(m.send(self.address.hex(), "keep draft"))
            self.assertFalse(reply["ok"])
            self.assertIn("Path requested", reply["error"])
            request.assert_called_once_with(self.address)

    def test_loss_during_history_write_restores_evicted_row_before_dispatch(self):
        self.inbox.add("a"*64, self.address, "old", False)
        original = self.inbox.file.read_bytes()
        write = m._write
        def lose_link(path, data):
            write(path, data)
            self.link.online = False
        with patch.object(m, "_write", side_effect=lose_link), patch.object(m, "MAX_HISTORY", 1), \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            reply = json.loads(m.send(self.address.hex(), "keep draft"))
            self.assertFalse(reply["ok"])
            self.assertIn("offline", reply["error"])
            dispatch.assert_not_called()
        self.assertEqual(self.inbox.file.read_bytes(), original)
        self.assertEqual(self.inbox.seen, ["a"*64])
        self.assertEqual([row["text"] for row in self.inbox.rows], ["old"])

    def test_offline_rollback_write_failure_is_refusal_and_retries_history(self):
        write = m._write
        def lose_link(path, data):
            if not self.link.online:
                raise OSError("storage unavailable")
            write(path, data)
            self.link.online = False
        with patch.object(m, "_write", side_effect=lose_link), \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            reply = json.loads(m.send(self.address.hex(), "keep draft"))
            self.assertFalse(reply["ok"])
            self.assertIn("Could not restore history", reply["error"])
            self.assertTrue(self.inbox.storage_error)
            self.assertFalse(self.inbox.rows or self.inbox.seen)
            dispatch.assert_not_called()
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertFalse(self.inbox.storage_error)
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows, [])

    def test_process_exit_around_handoff_never_replays_history(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted), ExitStack() as stack:
                folder = self.inbox.folder.resolve() / ("after" if accepted else "before")
                folder.mkdir(mode=0o700)
                child = multiprocessing.get_context("spawn").Process(target=_exit_at_handoff, args=(folder, accepted))
                child.start()
                stack.callback(child.close)
                child.join(15)
                if child.is_alive():
                    child.kill()
                    child.join(5)
                    self.fail("Timed out waiting for the handoff")
                self.assertEqual(child.exitcode, 72 if accepted else 71)
                row, = json.loads((folder / "history.json").read_bytes())["rows"]
                self.assertEqual((row["text"], row["outgoing"], row["state"]), ("interrupted", True, "queued"))

                # Reopen the actual profile through start(), with transport and router startup isolated.
                stack.enter_context(patch.object(m, "_session", None))
                stack.enter_context(patch.object(m, "_started", False))
                stack.enter_context(patch.object(RNS, "Reticulum"))
                router = stack.enter_context(patch.object(m, "_router_class")).return_value.return_value
                router.register_delivery_identity.side_effect = lambda key, **kw: RNS.Destination(
                    key, RNS.Destination.IN, RNS.Destination.SINGLE, "lxmf", "delivery")
                resend = stack.enter_context(patch.object(m, "send"))
                opened = json.loads(m.start(str(folder), "127.0.0.1", 4242, "Test"))
                self.assertTrue(opened["ok"], opened)
                stack.enter_context(m._session.handle)
                self.assertEqual(opened["messages"], [dict(row, state="unconfirmed")])
                self.assertEqual(json.loads(m.status())["messages"], opened["messages"])
                resend.assert_not_called()
                router.handle_outbound.assert_not_called()

    def test_one_submission_can_have_multiple_protocol_attempts(self):
        router = self.inbox.router
        router.direct_links = {}
        router.backchannel_links = {}
        with patch.object(router, "handle_outbound", wraps=router.handle_outbound) as dispatch:
            self.assertTrue(json.loads(m.send(self.address.hex(), "one handoff"))["ok"])
            msg, = router.pending_outbound
            # Lose the route after handoff. Only the pinned LXMF scheduler
            # retries. Exercise its pathless branch without any real network.
            with patch.object(RNS.Transport, "has_path", return_value=False), \
                    patch.object(RNS.Transport, "request_path") as request:
                for count in (1, 2):
                    msg.next_delivery_attempt = 0
                    LXMF.LXMRouter.process_outbound(router)
                    self.assertEqual(msg.delivery_attempts, count)
                    self.assertEqual(request.call_count, count)
                    self.assertEqual(json.loads(m.status())["messages"][0]["state"], "queued")
            dispatch.assert_called_once_with(msg)
            self.assertEqual(len(self.inbox.rows), 1)

    def test_loss_after_handoff_still_reports_submission(self):
        def handoff(msg):
            self.link.online = False
            self.inbox.router.pending_outbound.append(msg)
        with patch.object(self.inbox.router, "handle_outbound", handoff):
            reply = json.loads(m.send(self.address.hex(), "submitted"))
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["connected"])
        self.assertEqual(reply["messages"][0]["state"], "queued")
        self.assertEqual(len(self.inbox.router.pending_outbound), 1)

    def test_reply_with_receiver_issued_ticket(self):
        ticket = b"\x03" * LXMF.LXMessage.TICKET_LENGTH
        self.inbox.router.available_tickets["outbound"][self.address] = (float("inf"), ticket)
        result = json.loads(m.send(self.address.hex(), "reply"))
        self.assertTrue(result["ok"], result)
        self.assertNotIn("warning", result)
        msg, = self.inbox.router.pending_outbound
        self.assertEqual(msg.hash.hex(), result["messages"][0]["id"])
        self.assertEqual(msg.stamp, RNS.Identity.truncated_hash(ticket + msg.hash))
        self.assertTrue(msg.packed.endswith(msg.stamp))
        self.assertTrue(msg.signature_validated)

    def assert_uncertain(self, result, state):
        self.assertTrue(result["ok"], result)
        self.assertNotIn("error", result)
        self.assertIn("before resending", result["warning"])
        self.assertNotIn("private exception", json.dumps(result))
        self.assertEqual(result["address"], self.inbox.dest.hash.hex())
        row, = result["messages"]
        self.assertTrue(row["outgoing"])
        self.assertEqual((row["peer"], row["text"], row["state"]), (self.address.hex(), "reply", state))
        return row["id"]

    def test_router_raises_after_queue_then_receipt_arrives(self):
        router = self.inbox.router
        # The pinned router starts processing in a new thread after appending.
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("private exception")):
            result = json.loads(m.send(self.address.hex(), "reply"))
        ident = self.assert_uncertain(result, "unconfirmed")
        msg, = router.pending_outbound
        self.assertEqual(msg.hash.hex(), ident)
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows[0]["state"], "unconfirmed")
        # A path response could revive this handoff despite the history label.
        with patch.object(RNS.Transport, "has_path", return_value=False), \
                patch.object(RNS.Transport, "request_path") as request:
            peer = self.address.hex()
            self.assertFalse(json.loads(m.request_path(peer))["ok"])
            self.assertFalse(json.loads(m.send(peer, "keep draft"))["ok"])
            request.assert_not_called()
            router.pending_outbound.remove(msg)
            router.pending_deferred_stamps[msg.hash] = msg
            self.assertFalse(json.loads(m.request_path(peer))["ok"])
            request.assert_not_called()
            router.pending_deferred_stamps.clear()
            self.assertTrue(json.loads(m.request_path(peer))["ok"])
            request.assert_called_once_with(self.address)
        self.inbox.mark(ident, "delivered")
        self.inbox.mark(ident, "failed")
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows[0]["state"], "delivered")

    def test_router_raise_does_not_overwrite_a_concurrent_receipt(self):
        completed = []
        def dispatch(msg):
            worker = threading.Thread(target=self.inbox.mark, args=(msg.hash.hex(), "delivered"))
            worker.start()
            worker.join(timeout=2)
            completed.append(not worker.is_alive())
            raise RuntimeError("private exception")
        with patch.object(self.inbox.router, "handle_outbound", dispatch):
            result = json.loads(m.send(self.address.hex(), "reply"))
        self.assertEqual(completed, [True])
        self.assert_uncertain(result, "delivered")

    def test_send_warning_includes_its_row_even_if_history_rotates(self):
        def dispatch(msg):
            msg.failed_callback(msg)
            self.inbox.add("e"*64, self.address, "new arrival", False)
            raise RuntimeError("private exception")
        with patch.object(m, "MAX_HISTORY", 1), patch.object(self.inbox.router, "handle_outbound", dispatch):
            result = json.loads(m.send(self.address.hex(), "reply"))
        self.assert_uncertain(result, "failed")
        self.assertEqual(json.loads(m.status())["messages"][0]["text"], "new arrival")

    def test_status_refresh_exception_preserves_the_pending_send(self):
        with patch.object(self.inbox, "snapshot", side_effect=RuntimeError("private exception")):
            result = json.loads(m.send(self.address.hex(), "reply"))
        ident = self.assert_uncertain(result, "queued")
        msg, = self.inbox.router.pending_outbound
        self.assertEqual(msg.hash.hex(), ident)
        msg.failed_callback(msg)
        self.assertEqual(json.loads(m.status())["messages"][0]["state"], "failed")

    def _lost_proof(self, text="manual retry"):
        self.assertTrue(json.loads(m.send(self.address.hex(), text))["ok"])
        packet = self.inbox.router.pending_outbound.pop()
        with patch.object(LXMF.LXMessage, "send"):
            packet.send()
        packet.state = LXMF.LXMessage.FAILED
        packet.failed_callback(packet)
        self.assertEqual(self.inbox.rows[-1]["state"], "unconfirmed")
        return packet

    def test_explicit_retry_after_reload_reuses_id_and_one_durable_row(self):
        original = self._lost_proof()
        peer, ident = self.address.hex(), original.hash.hex()
        self._setup_inbox(self.inbox.folder)
        # Restore the same test identities (the fixture otherwise generates new ones).
        self.inbox.dest = original.get_source()
        self.address = original.destination_hash
        with patch.object(RNS.Identity, "recall", return_value=original.get_destination().identity):
            self.assertFalse(json.loads(m.send(peer, "manual retry"))["ok"])
            result = json.loads(m.send(peer, "manual retry", ident))
            self.assertTrue(result["ok"], result.get("error"))
        retry, = self.inbox.router.pending_outbound
        self.assertEqual((retry.hash, retry.timestamp), (original.hash, original.timestamp))
        self.assertEqual(len(result["messages"]), 1)
        self.assertEqual(result["messages"][0]["state"], "queued")
        retry.state = LXMF.LXMessage.DELIVERED
        retry._LXMessage__delivery_callback(retry)
        saved, = m._Inbox(self.inbox.folder, "Test").rows
        self.assertEqual((saved["state"], saved["id"]), ("delivered", ident))
        self.assertFalse(json.loads(m.send(peer, "manual retry", ident))["ok"])

    def test_retry_rejects_stale_changed_legacy_or_concurrent_submissions(self):
        first = self._lost_proof()
        peer, ident = self.address.hex(), first.hash.hex()
        router = self.inbox.router
        def refused(text="manual retry", key=ident):
            with patch.object(router, "handle_outbound") as submit:
                self.assertFalse(json.loads(m.send(peer, text, key))["ok"])
                submit.assert_not_called()
        refused(key="0"*64)
        refused(text="manual retry ")
        router.pending_outbound.append(first)
        refused()
        router.pending_outbound.clear()
        router.pending_deferred_stamps[first.hash] = first
        refused()
        router.pending_deferred_stamps.clear()
        row, = self.inbox.rows
        ts = row.pop("retry_ts")
        refused()
        refused(key=None)
        row["retry_ts"] = ts + 1
        refused()
        row["retry_ts"] = ts
        with patch.object(m, "_write", side_effect=OSError("full")):
            refused()
            self.assertTrue(self.inbox.storage_error)
            self.assertEqual(json.loads(m.status())["history"], "unsaved")
        refused()  # Wait for a durable refresh before allowing the same ID.
        self.assertFalse(router.pending_outbound)
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertFalse(self.inbox.storage_error)
        self.assertEqual(self.inbox.rows[0]["state"], "unconfirmed")
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows, self.inbox.rows)
        self.assertTrue(json.loads(m.send(peer, "manual retry", ident))["ok"])
        refused()
        refused(key=None)
        retry, = router.pending_outbound
        first.failed_callback(first)
        self.assertEqual(self.inbox.rows[0]["state"], "queued")
        first.state = LXMF.LXMessage.DELIVERED
        first._LXMessage__delivery_callback(first)
        retry.state = LXMF.LXMessage.FAILED
        retry.failed_callback(retry)
        self.assertEqual(self.inbox.rows[0]["state"], "delivered")

    def test_retry_write_failure_keeps_proof_authoritative_across_refresh(self):
        original = self._lost_proof()
        peer, ident = self.address.hex(), original.hash.hex()
        persisted = self.inbox.file.read_bytes()
        row, = self.inbox.rows
        with patch.object(m, "_write", side_effect=OSError("full")):
            self.assertFalse(json.loads(m.send(peer, "manual retry", ident))["ok"])
            self.assertIs(self.inbox.rows[0], row)
            self.assertEqual(self.inbox.file.read_bytes(), persisted)
            self.assertTrue(self.inbox.storage_error)
            original.state = LXMF.LXMessage.DELIVERED
            original._LXMessage__delivery_callback(original)
            self.assertEqual(row["state"], "delivered")
            self.assertFalse(json.loads(m.send(peer, "manual retry", ident))["ok"])
            state = json.loads(m.status())
            self.assertFalse(state["ok"])
            self.assertEqual(state["history"], "unsaved")
            self.assertEqual(self.inbox.file.read_bytes(), persisted)
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertFalse(json.loads(m.send(peer, "manual retry", ident))["ok"])
        self.assertEqual(self.inbox.router.pending_outbound, [])
        final, = m._Inbox(self.inbox.folder, "Test").rows
        self.assertEqual((final["id"], final["state"]), (ident, "delivered"))

    def test_refusal_on_retry_preserves_the_first_attempts_uncertainty(self):
        original = self._lost_proof()
        self.assertTrue(json.loads(m.send(self.address.hex(), "manual retry", original.hash.hex()))["ok"])
        retry, = self.inbox.router.pending_outbound
        retry.state = LXMF.LXMessage.REJECTED
        retry.failed_callback(retry)
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows[0]["state"], "unconfirmed")

    def test_only_a_failure_before_transmission_is_definite(self):
        # The pinned router transmits DIRECT content only through LXMessage.send() on an active
        # link. After that a lost proof and LXMF giving up cannot show that no copy arrived.
        kind = LXMF.LXMessage
        cases = [(0, kind.FAILED, "failed"), (0, kind.CANCELLED, "failed"), (1, kind.REJECTED, "failed"),
                 (1, kind.FAILED, "unconfirmed"), (1, kind.CANCELLED, "unconfirmed"),
                 (2, kind.REJECTED, "unconfirmed")]  # an earlier transfer timed out, then one was refused
        for number, (transmissions, final, saved) in enumerate(cases):
            with self.subTest(transmissions=transmissions, final=final):
                text = f"reply {number}"
                self.assertTrue(json.loads(m.send(self.address.hex(), text))["ok"])
                msg = self.inbox.router.pending_outbound.pop()
                with patch.object(kind, "send") as transmit:
                    for _ in range(transmissions):
                        msg.send()  # as LXMRouter.process_outbound does on an active link
                    self.assertEqual(transmit.call_count, transmissions)
                msg.state = final
                msg.failed_callback(msg)
                row, = [r for r in m._Inbox(self.inbox.folder, "Test").rows if r["text"] == text]
                self.assertEqual(row["state"], saved)
        # A proof that still arrives replaces the uncertainty.
        msg.state = kind.DELIVERED
        msg._LXMessage__delivery_callback(msg)
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows[-1]["state"], "delivered")
        # Nothing here keeps the message alive once LXMF and the mock let go of it.
        transmit.reset_mock()
        released = weakref.ref(msg)
        del msg
        self.assertIsNone(released())

    def test_storage_status_retains_verified_only_and_recovers_once(self):
        pending = self.envelope(text="unverified")
        self.hold(pending)
        received = self.envelope(text="verified")
        received.signature_validated = True
        with patch.object(m, "_write", side_effect=OSError("private file")):
            self.inbox.incoming(received)
            self.inbox.incoming(received)
            raw = m.status()
            status = json.loads(raw)
            self.assertFalse(status["ok"])
            self.assertEqual(status.get("history"), "unsaved")
            self.assertEqual(status.get("address"), self.inbox.dest.hash.hex())
            self.assertEqual(status["error"], "Cannot save history. Check free space and profile permissions.")
            self.assertEqual([r["text"] for r in status["messages"]], ["verified"])
            self.assertNotIn("unverified", raw)
            self.assertNotIn("private file", raw)
            self.assertFalse(self.inbox.file.exists())
        self.assertEqual(json.loads(m.status())["messages"], status["messages"])
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows, status["messages"])
        self.assertFalse(self.inbox.storage_error)

    def test_storage_barrier_rejects_send_and_retry_until_refreshed(self):
        ident = "a"*64
        self.inbox.add(ident, self.address, "reply", True, retry_ts=123456.0)
        self.inbox.mark(ident, "unconfirmed")
        with patch.object(m, "_write", side_effect=OSError()):
            self.inbox.add("b"*64, self.address, "inbound", False)
        # Restoring free space is not authorization to resend a stale view.
        with patch.object(self.inbox.router, "handle_outbound") as dispatch:
            for text, prior in (("different", None), ("reply", ident)):
                refused = json.loads(m.send(self.address.hex(), text, prior))
                self.assertFalse(refused["ok"])
                self.assertIn("Cannot save history.", refused["error"])
            dispatch.assert_not_called()
            self.assertTrue(json.loads(m.status())["ok"])
            self.assertTrue(json.loads(m.send(self.address.hex(), "new"))["ok"])
            dispatch.assert_called_once()

    def test_storage_racing_first_contact_only_requests_a_path(self):
        with patch.object(m, "_write", side_effect=OSError()), \
                patch.object(RNS.Transport, "has_path", return_value=False), \
                patch.object(RNS.Transport, "request_path") as request, \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            self.inbox.add("a"*64, self.address, "inbound", False)
            status = json.loads(m.send(self.address.hex(), "draft"))
            self.assertFalse(status["ok"])
            self.assertEqual(status["path_state"], "missing_path")
            self.assertFalse(json.loads(m.send(self.address.hex(), "draft", "b"*64))["ok"])
            request.assert_called_once_with(self.address)
            dispatch.assert_not_called()
            self.assertEqual([r["text"] for r in self.inbox.rows], ["inbound"])

    def test_storage_failure_during_composition_never_dispatches(self):
        pack = LXMF.LXMessage.pack
        def lost(msg):
            pack(msg)
            with patch.object(m, "_write", side_effect=OSError()):
                self.inbox.add("a"*64, self.address, "inbound", False)
        with patch.object(LXMF.LXMessage, "pack", lost), \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            result = json.loads(m.send(self.address.hex(), "draft"))
            self.assertFalse(result["ok"])
            self.assertIn("Cannot save history.", result["error"])
            self.assertTrue(self.inbox.storage_error)
            dispatch.assert_not_called()

    def test_storage_late_proof_remains_authoritative_in_ram(self):
        ident = "a"*64
        self.inbox.add(ident, self.address, "reply", True)
        self.inbox.mark(ident, "unconfirmed")
        with patch.object(m, "_write", side_effect=OSError()):
            self.inbox.mark(ident, "delivered")
            self.assertEqual(json.loads(m.status())["messages"][0]["state"], "delivered")
        self.assertEqual(json.loads(m.status())["messages"][0]["state"], "delivered")
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows[0]["state"], "delivered")

    def test_storage_unverified_blocks_snapshot_and_even_final_write(self):
        self.inbox.add("a"*64, self.address, "never expose", False)
        self.inbox.history_blocked = True
        self.inbox.storage_error = True
        with patch.object(m, "_write") as write, patch.object(self.inbox.router, "exit_handler"), \
                patch.object(RNS.Reticulum, "exit_handler", side_effect=RuntimeError()):
            with self.assertRaises(m.UserError):
                self.inbox.snapshot()
            for reply, prefix in ((m.status(), "History could not be verified."),
                                  (m.shutdown(), "Stopped with unverified history.")):
                result = json.loads(reply)
                self.assertFalse(result["ok"])
                self.assertEqual(result.get("history"), "unverified")
                self.assertTrue(result["error"].startswith(prefix))
                self.assertNotIn("messages", result)
            write.assert_not_called()

    def test_storage_stop_preserves_error_even_when_cleanup_raises(self):
        with patch.object(m, "_write", side_effect=OSError("private file")), \
                patch.object(self.inbox.router, "exit_handler", side_effect=ValueError("private peer")), \
                patch.object(RNS.Reticulum, "exit_handler", side_effect=RuntimeError()) as other:
            self.inbox.add("a"*64, self.address, "inbound", False)
            self.assertEqual(json.loads(m.shutdown()), dict(ok=False, history="unsaved", cleanup="failed",
                error="Stopped with unsaved history. Check storage before restarting."))
            other.assert_called_once()

    def test_storage_stop_attempts_final_save_after_exit_error(self):
        with patch.object(m, "_write", side_effect=OSError()):
            self.inbox.add("a"*64, self.address, "inbound", False)
        with patch.object(self.inbox.router, "exit_handler", side_effect=ValueError("private peer")), \
                patch.object(RNS.Reticulum, "exit_handler") as other:
            result = json.loads(m.shutdown())
            other.assert_called_once()
            self.assertFalse(result["ok"])
            self.assertNotIn("private peer", result["error"])
            self.assertEqual(result.get("cleanup"), "failed")
            self.assertNotIn("history", result)
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows, self.inbox.rows)

    def test_storage_failure_after_dispatch_keeps_the_receipt(self):
        def dispatch(msg):
            self.inbox.mark(msg.hash.hex(), "delivered")
        with patch.object(self.inbox.router, "handle_outbound", dispatch), \
                patch.object(m, "_write", side_effect=[None, OSError("full"), OSError("full")]):
            result = json.loads(m.send(self.address.hex(), "reply"))
        self.assert_uncertain(result, "delivered")
        self.assertTrue(self.inbox.storage_error)
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertEqual(m._Inbox(self.inbox.folder, "Test").rows[0]["state"], "delivered")

    def test_callback_setup_failure_precedes_persistence_and_dispatch(self):
        with patch.object(LXMF.LXMessage, "register_failed_callback", side_effect=RuntimeError()), \
                patch.object(self.inbox.router, "handle_outbound") as dispatch:
            result = json.loads(m.send(self.address.hex(), "reply"))
        self.assertFalse(result["ok"])
        self.assertNotIn("warning", result)
        dispatch.assert_not_called()
        self.assertFalse(self.inbox.rows)
        self.assertFalse(self.inbox.file.exists())

    def test_failed_save_does_not_queue_or_displace_history(self):
        self.inbox.add("a"*64, self.address, "keep", False)
        with patch.object(m, "MAX_HISTORY", 1), patch.object(m, "_write", side_effect=OSError("full")):
            result = json.loads(m.send(self.address.hex(), "lost"))
            self.assertFalse(result["ok"])
            self.assertFalse(self.inbox.router.pending_outbound)
        self.assertEqual([row["text"] for row in self.inbox.rows], ["keep"])
        self.assertEqual(self.inbox.seen, ["a"*64])
        self.assertTrue(json.loads(m.status())["ok"])

    def test_retry_incoming_and_receipt_on_storage_recovery(self):
        self.inbox.add("a"*64, self.address, "sent", True)
        msg = NS(signature_validated=True, destination_hash=self.inbox.dest.hash,
                 source_hash=self.address, content=b"hello", method=LXMF.LXMessage.DIRECT, hash=b"b"*32)
        with patch.object(m, "_write", side_effect=OSError("full")):
            self.inbox.incoming(msg)
            self.inbox.mark("a"*64, "delivered")
            self.assertFalse(json.loads(m.status())["ok"])
        self.assertTrue(json.loads(m.status())["ok"])
        restored = m._Inbox(self.inbox.folder, "Test")
        self.assertEqual([x["state"] for x in restored.rows], ["delivered", "received"])

    def test_history_rejects_impossible_delivery_state(self):
        self.inbox.add("b"*64, self.address, "received", False)
        data = json.loads(self.inbox.file.read_bytes())
        data["rows"][0]["state"] = "delivered"
        self.inbox.file.write_text(json.dumps(data))
        self.assertRaises(m.UserError, m._Inbox, self.inbox.folder, "Test")

    def test_two_distinct_pending_links_have_separate_grace_periods(self):
        class Router:
            def clean_links(self):
                self.cleaned.extend(self.direct_links)
        router = m._router_class(NS(LXMRouter=Router), NS(Link=NS(PENDING=1)))()
        router.cleaned = []
        router.direct_links = {b"a": NS(status=1, last_data=0)}
        with patch.object(m.time, "monotonic", return_value=1):
            router.clean_links()
        router.direct_links = {b"b": NS(status=1, last_data=0)}
        with patch.object(m.time, "monotonic", return_value=23):
            router.clean_links()
        self.assertEqual(router.cleaned, [])
        with patch.object(m.time, "monotonic", return_value=44):
            router.clean_links()
        self.assertEqual(router.cleaned, [b"b"])


if __name__ == "__main__":
    unittest.main()
