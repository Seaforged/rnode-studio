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
        stack.enter_context(patch.object(RNS.Identity, "recall", lambda *args, **kw: self.peer))
        self.inbox.dest = RNS.Destination(self.local, RNS.Destination.IN, RNS.Destination.SINGLE, "lxmf", "delivery")
        dest = RNS.Destination(self.peer, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        self.address = dest.hash
        # Use the pinned router's actual packing and stamp logic without starting workers.
        router = object.__new__(LXMF.LXMRouter)
        router.outbound_stamp_costs = {}
        router.available_tickets = {"outbound": {}}
        router.outbound_processing_lock = threading.Lock()
        router.process_outbound = lambda: None
        router.pending_outbound = []
        self.inbox.router = router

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
