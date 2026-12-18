"""Storage and LXMF boundary regressions. Local objects only, no network or profiles."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import LXMF
import RNS
import messenger as m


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
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.inbox = m._Inbox(folder, "Test")
        self.inbox.R, self.inbox.L = RNS, LXMF
        self.peer = RNS.Identity()
        self.local = RNS.Identity()
        stack.enter_context(patch.object(m, "_session", self.inbox))
        stack.enter_context(patch.object(RNS.Transport, "register_destination", lambda dest: None))
        stack.enter_context(patch.object(RNS.Transport, "STAMP_DESTINATIONS", False))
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

    def test_reply_with_receiver_issued_ticket(self):
        ticket = b"\x03" * LXMF.LXMessage.TICKET_LENGTH
        self.inbox.router.available_tickets["outbound"][self.address] = (float("inf"), ticket)
        result = json.loads(m.send(self.address.hex(), "reply"))
        self.assertTrue(result["ok"], result)
        msg, = self.inbox.router.pending_outbound
        self.assertEqual(msg.hash.hex(), result["messages"][0]["id"])
        self.assertEqual(msg.stamp, RNS.Identity.truncated_hash(ticket + msg.hash))
        self.assertTrue(msg.packed.endswith(msg.stamp))
        self.assertTrue(msg.signature_validated)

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
                self.cleaned += 1
        router = m._router_class(NS(LXMRouter=Router), NS(Link=NS(PENDING=1)))()
        router.cleaned = 0
        router.direct_links = {b"a": NS(status=1, last_data=0)}
        with patch.object(m.time, "monotonic", return_value=1):
            router.clean_links()
        router.direct_links = {b"b": NS(status=1, last_data=0)}
        with patch.object(m.time, "monotonic", return_value=23):
            router.clean_links()
        self.assertEqual(router.cleaned, 0)
        with patch.object(m.time, "monotonic", return_value=44):
            router.clean_links()
        self.assertEqual(router.cleaned, 1)


if __name__ == "__main__":
    unittest.main()
