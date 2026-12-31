"""Real LXMF envelopes, stamps and reference node handlers, isolated from network I/O."""
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "messenger")]

import LXMF
from LXMF import LXStamper
import RNS
from RNS.vendor import umsgpack

import mailbox_submit
import mailbox_sync
import messenger
from test_mailbox_sync import Contacts

LONG = "\U0001f30a" * 512  # Exactly 2048 UTF-8 bytes, too large for one link packet.


class LocalLink:
    """The sender's end. The node's handlers get `remote`, which knows no client identity."""
    def __init__(self, fixture, destination, closed_callback):
        self.fixture, self.destination, self.ended = fixture, destination, closed_callback
        self.initiator = True
        self.attached_interface = fixture.via
        self.status = RNS.Link.ACTIVE
        self.heard = None
        self.torn = False
        self.remote = SimpleNamespace(get_remote_identity=lambda: None, teardown=self.close,
                                      link_id=b"link", client=self)

    def get_remote_identity(self):
        return self.destination.identity

    def set_packet_callback(self, callback):
        self.heard = callback

    def identify(self, identity):
        raise AssertionError("the sender must stay anonymous to the node")

    def close(self):  # by the node
        self.status = RNS.Link.CLOSED
        self.ended(self)

    def teardown(self):
        self.torn = True
        self.status = RNS.Link.CLOSED


class Wire(RNS.Packet):
    """RNS.Packet in both directions, without a transport."""
    def __init__(self, link, data):
        self.link, self.data = link, data

    def send(self):
        if type(self.link) is not LocalLink:
            return self.link.client.heard(self.data, self)
        f = self.link.fixture
        f.sent.append(self.data)
        receipt = SimpleNamespace(status=RNS.PacketReceipt.SENT, set_timeout=f.waits.append)
        if f.packet == "dropped":
            return False
        if f.packet == "expired":
            receipt.status = RNS.PacketReceipt.FAILED
        if f.packet in ("arrives", "lost_proof"):
            f.keeper.propagation_packet(self.data, SimpleNamespace(
                destination_type=RNS.Destination.LINK, link=self.link.remote,
                prove=lambda: f.packet == "arrives" and setattr(receipt, "status", RNS.PacketReceipt.DELIVERED)))
        return receipt


class Transfer(RNS.Resource):
    def __init__(self, data, link):
        f = link.fixture
        f.sent.append(data)
        f.transfers.append(self)
        self.link, self.cancelled = link, False
        self.status = f.transfer
        if self.status == RNS.Resource.COMPLETE:
            f.keeper.propagation_resource_concluded(SimpleNamespace(
                status=RNS.Resource.COMPLETE, data=BytesIO(data), link=link.remote))

    def cancel(self):
        self.cancelled = True


class MailboxSubmit(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        # A cost-3 test stamp can finish inside one Windows wall-clock tick.
        # LXMF 0.9.4 divides by that elapsed time to log speed. Only its
        # timing instrumentation needs a higher-resolution clock here.
        if sys.platform == "win32":
            stack.enter_context(patch.object(LXStamper, "time",
                                             SimpleNamespace(time=time.perf_counter, sleep=time.sleep)))
        for kind, key, value in [(RNS.Transport, "register_destination", lambda d: None),
                                 (RNS.Transport, "STAMP_DESTINATIONS", False),
                                 (RNS.Identity, "get_ratchet", lambda d: None),
                                 (RNS, "Packet", Wire), (RNS, "Resource", Transfer),
                                 (mailbox_submit, "_SETTLE", .2)]:
            stack.enter_context(patch.object(kind, key, value))

        def dest(aspect="delivery"):
            return RNS.Destination(RNS.Identity(), RNS.Destination.IN,
                                   RNS.Destination.SINGLE, "lxmf", aspect)

        self.local, self.peer, self.other, self.node = dest(), dest(), dest(), dest("propagation")
        self.identities = {x.hash: x.identity for x in (self.local, self.peer, self.other, self.node)}
        stack.enter_context(patch.object(RNS.Identity, "recall", lambda h, **kw: self.identities.get(h)))
        self.notice = [False, int(time.time()), True, 256, 10240, [3, 0, 18], {}]
        stack.enter_context(patch.object(RNS.Identity, "recall_app_data", lambda h, **kw: (
            umsgpack.packb(self.notice) if h == self.node.hash and self.notice else None)))
        self.routes = stack.enter_context(patch.object(RNS.Transport, "has_path", return_value=True))
        self.via = SimpleNamespace(online=True, detached=False)
        stack.enter_context(patch.object(RNS.Transport, "next_hop_interface", lambda h: self.via))
        self.discovery = stack.enter_context(patch.object(RNS.Transport, "request_path"))
        self.addCleanup(self.discovery.assert_not_called)
        self.inbox = messenger._Inbox(self.root, "")
        self.inbox.dest = self.local
        self.inbox.handle = stack.enter_context(messenger._exclusive(self.root))
        self.inbox._online = lambda: True
        # Reading the cached recipient cost is all the direct router is used for.
        self.inbox.router = SimpleNamespace(outbound_stamp_costs={})
        stack.enter_context(patch.object(messenger, "_session", self.inbox))

        # The reference node's own handlers and store, on a private folder.
        (self.root / "node").mkdir()
        self.keeper = object.__new__(LXMF.LXMRouter)
        vars(self.keeper).update(
            propagation_node=True, propagation_stamp_cost=3, propagation_stamp_cost_flexibility=0,
            propagation_entries={}, locally_processed_transient_ids={}, delivery_destinations={},
            messagepath=str(self.root / "node"), peer_distribution_queue=[], peers={},
            validated_peer_links={}, client_propagation_messages_received=0)
        self.entries = self.keeper.propagation_entries
        self.links, self.sent, self.waits, self.transfers = [], [], [], []
        self.packet, self.transfer = "arrives", RNS.Resource.COMPLETE
        self.live = True
        self.gate = SimpleNamespace(allowed=lambda: self.live)
        self.connect = stack.enter_context(patch.object(RNS, "Link", wraps=RNS.Link))
        from RNS.Link import Link
        for name in ("ACTIVE", "PENDING", "HANDSHAKE", "CLOSED"):
            setattr(self.connect, name, getattr(Link, name))

        def connect(destination, established_callback, closed_callback):
            link = LocalLink(self, destination, closed_callback)
            self.links.append(link)
            established_callback(link)
            return link
        self.connect.side_effect = connect

    def scope(self, text="message", **other):
        return dict(dict(sender=self.local.hash, recipient=self.peer.hash, node=self.node.hash, text=text), **other)

    def approve(self, text="message", seconds=60, **other):
        return mailbox_submit.approve(foreground=self.gate, seconds=seconds, **self.scope(text, **other))

    def deposit(self, text="message", **other):
        return mailbox_submit.submit(self.approve(text, **other), **self.scope(text, **other))

    def marker(self):
        return mailbox_submit.pending(self.local.hash, self.peer.hash, self.node.hash)

    def resolve(self):
        key = self.marker()
        self.assertIsNotNone(key)
        self.assertTrue(mailbox_submit.resolve(self.local.hash, self.peer.hash, self.node.hash, key))
        self.assertIsNone(self.marker())

    def stored(self):
        """Open every envelope on the node as the recipient would."""
        found = []
        for ident, entry in self.entries.items():
            raw = Path(entry[1]).read_bytes()[:-LXStamper.STAMP_SIZE]
            self.assertEqual((entry[0], raw[:16], RNS.Identity.full_hash(raw)), (self.peer.hash, self.peer.hash, ident))
            m = LXMF.LXMessage.unpack_from_bytes(raw[:16] + self.peer.decrypt(raw[16:]))
            self.assertTrue(m.signature_validated)
            found.append((m.content_as_string(), m.source_hash, m.hash, ident, m))
        return found

    def refused(self, status, result):
        self.assertEqual(result, mailbox_submit.SubmitResult(status))
        self.assertFalse(result.ok or result.uncertain)
        self.assertEqual((self.links, self.sent, self.entries), ([], [], {}))

    def test_one_approved_text_is_stored_once_through_an_anonymous_pinned_link(self):
        grant = self.approve()
        r = mailbox_submit.submit(grant, **self.scope())
        (text, source, mid, tid, _), = self.stored()
        self.assertEqual((text, source), ("message", self.local.hash))
        self.assertEqual(r, mailbox_submit.SubmitResult("accepted", True, mid, tid, False))
        self.assertTrue(r.ok and not r.uncertain)
        self.assertNotIn(mid.hex(), repr(r))
        link, = self.links
        self.assertTrue(link.torn and link.destination.hash == self.node.hash)
        self.assertEqual((len(self.sent), self.keeper.client_propagation_messages_received), (1, 1))
        self.assertTrue(0 < self.waits[0] <= 60)
        # Nothing of the direct session changed: no row, no file, no saved node, no queue.
        self.assertEqual((self.inbox.rows, self.inbox.seen, self.inbox.file.exists()), ([], [], False))
        self.assertEqual(vars(self.inbox.router), dict(outbound_stamp_costs={}))
        self.assertIsNone(self.marker())
        # The same approval is worth nothing a second time.
        self.assertEqual(mailbox_submit.submit(grant, **self.scope()), mailbox_submit.SubmitResult("invalid_grant"))
        self.assertEqual((len(self.links), len(self.sent), len(self.entries)), (1, 1, 1))

    def test_missing_switched_or_late_approval_opens_no_link(self):
        for grant in (None, object(), self.gate, self.approve("another text"),
                      self.approve(recipient=self.other.hash), self.approve(sender=self.other.hash),
                      self.approve(node=RNS.Identity.full_hash(b"x")[:16])):
            self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope()))
        grant = self.approve()
        self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope("message ")))
        self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope()))  # Used up by the wrong text.
        grant = self.approve(seconds=.05)
        time.sleep(.1)
        self.refused("expired", mailbox_submit.submit(grant, **self.scope()))
        for bad in (dict(seconds=0), dict(seconds=181), dict(seconds=True), dict(text=""), dict(text="a\0b"),
                    dict(text="\ud800"), dict(text="x" * 2049), dict(recipient=self.local.hash),
                    dict(node=self.peer.hash), dict(sender=self.local.hash.hex())):
            self.assertIsNone(self.approve(**bad), bad)
        self.live = False
        self.assertIsNone(self.approve())
        self.assertIsNone(mailbox_submit.approve(foreground=None, **self.scope()))

    def contacts(self):
        return Contacts(self, self.root, [(self.peer, None), (self.other, None),
                                          (self.node, umsgpack.packb(self.notice))])

    def test_contacts_only_heard_are_forgotten_and_the_deposit_fails_closed(self):
        self.assertEqual(self.contacts().restart_and_clean(), set())
        self.refused("unavailable", self.deposit())

    def test_a_confirmed_deposit_keeps_only_its_two_contacts(self):
        contacts = self.contacts()
        self.assertEqual(self.deposit().status, "accepted")
        pair = {self.peer.hash, self.node.hash}
        self.assertEqual(contacts.used(), pair)
        self.assertEqual(contacts.restart_and_clean(), pair)
        self.assertEqual(self.deposit("another message").status, "accepted")
        # Ordinary use, never permanent retention.
        self.assertTrue(all(RNS.Identity.known_destinations[h][4] > 0 for h in pair))

    def test_a_review_refused_or_cancelled_deposit_is_no_use(self):
        contacts = self.contacts()
        grant = self.approve()  # Reviewed and approved, then never submitted.
        self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope("other words")))
        self.refused("invalid_grant", mailbox_submit.submit(self.approve(), **self.scope(recipient=self.other.hash)))
        self.refused("unavailable", self.deposit(recipient=b"x"*16))
        grant = self.approve()
        grant._deadline = 0
        self.refused("expired", mailbox_submit.submit(grant, **self.scope()))
        grant = self.approve()
        self.live = False
        self.refused("cancelled", mailbox_submit.submit(grant, **self.scope()))
        self.live = True

        def cancel(h, **kw):  # Cancelled during the lookups.
            self.live = False
            return umsgpack.packb(self.notice)
        with patch.object(RNS.Identity, "recall_app_data", cancel):
            self.refused("cancelled", self.deposit())
        self.assertEqual(contacts.used(), set())
        # Consent lost while recording use, which can be slow over a shared instance.
        self.live = True
        contacts.instance._used_destination_data = lambda h: setattr(self, "live", False)
        self.refused("cancelled", self.deposit())

    def test_an_approval_ends_with_its_profile_session(self):
        for change in ("replaced", "stopped", "storage", "offline", "identity"):
            grant = self.approve()
            with ExitStack() as stack:
                if change == "replaced":
                    other = messenger._Inbox(self.root, "")
                    vars(other).update(dest=self.local, handle=self.inbox.handle, _online=lambda: True)
                    stack.enter_context(patch.object(messenger, "_session", other))
                elif change == "identity":
                    stack.enter_context(patch.object(self.inbox, "dest", self.other))
                else:
                    stack.enter_context(patch.multiple(self.inbox, **dict(
                        stopped=dict(stopped=True), storage=dict(storage_error=True),
                        offline=dict(_online=lambda: False))[change]))
                self.refused("profile_unavailable", mailbox_submit.submit(grant, **self.scope()))
                if change != "replaced":  # The new session can be asked again. The old tap stays void.
                    self.assertIsNone(self.approve(), change)
            self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope()))

    def test_unknown_identity_route_or_node_notice_opens_no_link(self):
        def unavailable(status="unavailable"):
            self.refused(status, self.deposit())

        with patch.dict(self.identities, {self.node.hash: None}):
            unavailable()
        with patch.dict(self.identities, {self.node.hash: self.other.identity}):
            unavailable()
        with patch.dict(self.identities, {self.peer.hash: None}):
            unavailable()
        self.refused("unavailable", self.deposit(node=self.other.hash))  # A delivery address is no node.
        self.routes.return_value = False
        unavailable("invalid_grant")
        self.routes.return_value = True
        for via in (None, SimpleNamespace(online=False, detached=False), SimpleNamespace(online=True, detached=True)):
            with patch.object(self, "via", via):
                unavailable("invalid_grant")
        for notice, status in ((None, "unavailable"), ([False, 0, True, 256], "unavailable"),
                               ([False, 0, False, 256, 10240, [3, 0, 18], {}], "unavailable"),
                               ([False, 0, True, "256", 10240, [3, 0, 18], {}], "unavailable"),
                               ([False, 0, True, 256, 10240, [0, 0, 18], {}], "unsupported_cost"),
                               ([False, 0, True, 256, 10240, [17, 0, 18], {}], "unsupported_cost"),
                               ([False, 0, True, 0.1, 10240, [3, 0, 18], {}], "too_large")):
            with patch.object(self, "notice", notice):
                unavailable(status)
        for price in (17, -1, "8"):
            with patch.dict(self.inbox.router.outbound_stamp_costs, {self.peer.hash: [0, price]}):
                unavailable("unsupported_cost")
        with patch.object(LXMF, "__version__", "0.9.5"):
            unavailable("unsupported_version")
        with mailbox_sync._fetch_lock:  # A mailbox check is running.
            grant = self.approve()
            self.refused("busy", mailbox_submit.submit(grant, **self.scope()))
        self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope()))
        self.assertEqual(self.deposit().status, "accepted")

    def test_cancel_before_the_link_sends_nothing_and_stops_stamp_work(self):
        grant = self.approve()
        self.live = False
        self.refused("cancelled", mailbox_submit.submit(grant, **self.scope()))
        self.live = True
        grant = self.approve()
        stop, keys = threading.Event(), []

        def slow(key, cost, expand_rounds=None):
            self.live = False  # The user cancels while the stamp is being computed.
            self.assertTrue(stop.wait(5))
            return None, 0

        def cancel(key):
            keys.append(key)
            stop.set()

        with patch.object(LXStamper, "generate_stamp", slow), patch.object(LXStamper, "cancel_work", cancel):
            self.refused("cancelled", mailbox_submit.submit(grant, **self.scope()))
        self.assertEqual((len(set(keys)), len(keys[0])), (1, 32))
        self.live = True  # Too late: the tap stays cancelled, and a new one is needed.
        self.refused("invalid_grant", mailbox_submit.submit(grant, **self.scope()))

    def test_cancel_after_handoff_is_uncertain_and_blocks_a_second_copy(self):
        self.packet = "silent"  # The packet or the node's proof is lost.
        self.gate.allowed = lambda: not self.sent
        r = self.deposit()
        self.assertEqual((r.status, r.handed_over, r.ok, r.uncertain, r.resource), ("cancelled", True, False, True, False))
        self.assertEqual((len(r.message_id), len(r.transient_id)), (32, 32))
        self.assertTrue(self.links[0].torn)
        self.assertEqual(len(self.sent), 1)
        self.assertIsNotNone(self.marker())
        self.gate.allowed = lambda: True
        self.packet = "arrives"
        again = self.deposit()
        self.assertEqual((again, len(self.links), len(self.sent)), (mailbox_submit.SubmitResult("unresolved"), 1, 1))
        self.refused_after_attempt()
        self.resolve()
        self.assertEqual(self.deposit("another message").status, "accepted")
        self.assertEqual([x[0] for x in self.stored()], ["another message"])

    def refused_after_attempt(self):
        self.assertEqual(self.deposit("other words").status, "unresolved")
        self.assertEqual(len(self.sent), 1)

    def test_store_without_proof_keeps_the_original_unresolved(self):
        self.packet = "lost_proof"
        with patch.object(mailbox_submit, "_now", side_effect=lambda: 161. if self.sent else 100.):
            result = self.deposit()
        self.assertEqual((result.status, result.uncertain), ("no_receipt", True))
        self.assertEqual(len(self.stored()), 1)
        self.assertIsNotNone(self.marker())
        self.assertEqual(self.deposit().status, "unresolved")
        self.assertEqual((len(self.sent), len(self.entries)), (1, 1))

    def test_slow_journal_cannot_spend_the_proof_reserve(self):
        reserve = mailbox_submit.Journal.reserve
        clock = [100.]
        def slow(journal, *args):
            result = reserve(journal, *args)
            clock[0] += 59.
            return result
        with patch.object(mailbox_submit, "_now", side_effect=lambda: clock[0]), \
                patch.object(mailbox_submit.Journal, "reserve", slow):
            self.assertEqual(self.deposit(), mailbox_submit.SubmitResult("insufficient_time"))
        self.assertIsNone(self.marker())
        self.assertFalse(self.sent)

    def test_receipt_transition_during_poll_is_not_a_failure(self):
        state = iter((RNS.PacketReceipt.SENT, RNS.PacketReceipt.DELIVERED))
        class Receipt:
            @property
            def status(self):
                return next(state)

            def set_timeout(self, seconds):
                pass

        with patch.object(Wire, "send", return_value=Receipt()) as send:
            self.assertEqual(self.deposit().status, "accepted")
            send.assert_called_once()
        self.assertIsNone(self.marker())

    def test_no_proof_is_never_reported_as_accepted(self):
        self.packet = "dropped"  # No interface took the packet.
        r = self.deposit()
        self.assertTrue(r.status == "link_lost" and r.uncertain and self.links[0].torn)
        self.resolve()
        self.packet = "expired"
        r = self.deposit()
        self.assertEqual((r.status, r.handed_over, r.uncertain), ("no_receipt", True, True))
        self.resolve()
        self.packet = "silent"
        self.gate.allowed = lambda: len(self.sent) < 3 or not self.links[-1].close()
        r = self.deposit("third")  # The link closes with no word from the node.
        self.assertEqual((r.status, r.handed_over, r.uncertain), ("link_lost", True, True))
        self.assertEqual(self.entries, {})
        self.assertIsNotNone(self.marker())

    def test_node_that_wants_a_dearer_stamp_rejects_and_stores_nothing(self):
        self.keeper.propagation_stamp_cost = 40  # Raised after the announce this sender has cached.
        r = self.deposit()
        self.assertEqual((r.status, r.handed_over, r.ok, r.uncertain), ("rejected", True, False, False))
        self.assertEqual((self.entries, self.marker(), len(self.sent)), ({}, None, 1))
        self.keeper.propagation_stamp_cost = 3
        self.assertEqual(self.deposit().status, "accepted")  # A rejection is a known outcome.

    def test_full_size_text_goes_as_a_resource_and_is_only_reported_transferred(self):
        r = self.deposit(LONG)
        (text, source, mid, tid, _), = self.stored()
        self.assertEqual((text, source, r), (LONG, self.local.hash,
                                             mailbox_submit.SubmitResult("transferred", True, mid, tid, True)))
        self.assertTrue(r.ok and r.uncertain and self.links[0].torn)
        self.resolve()
        self.entries.clear()
        self.keeper.locally_processed_transient_ids.clear()

        self.keeper.propagation_stamp_cost = 40  # The node discards it and only closes the link.
        r = self.deposit(LONG)
        self.assertEqual((r.status, r.handed_over, r.ok, r.uncertain), ("closed_after_transfer", True, False, True))
        self.assertEqual(self.entries, {})
        self.assertIsNotNone(self.marker())
        self.assertEqual(self.deposit(LONG), mailbox_submit.SubmitResult("unresolved"))

        self.resolve()
        self.transfer = RNS.Resource.REJECTED  # The node declines the advertisement: no content left.
        other = "\u2603" * 600
        self.assertEqual((self.deposit(other), self.marker()),
                         (mailbox_submit.SubmitResult("refused"), None))
        self.transfer = RNS.Resource.FAILED
        r = self.deposit(other)
        self.assertEqual((r.status, r.handed_over, r.uncertain, r.resource), ("no_receipt", True, True, True))

    def test_cancel_during_a_transfer_stops_the_remaining_parts(self):
        self.transfer = RNS.Resource.TRANSFERRING
        self.gate.allowed = lambda: not self.sent
        r = self.deposit(LONG)
        self.assertEqual((r.status, r.handed_over, r.uncertain, r.resource), ("cancelled", True, True, True))
        self.assertTrue(self.transfers[0].cancelled and self.links[0].torn)
        self.assertEqual(self.entries, {})
        self.assertIsNotNone(self.marker())
        self.resolve()
        self.transfer = RNS.Resource.COMPLETE
        self.gate.allowed = lambda: True
        self.assertEqual(self.deposit().status, "accepted")

    def test_unresolved_direct_send_of_the_same_text_blocks_the_deposit(self):
        row = dict(id="0" * 64, peer=self.peer.hash.hex(), text="message", outgoing=True, state="queued", timestamp=0)
        self.inbox.rows = [row]
        for state in ("queued", "unconfirmed"):
            row["state"] = state
            self.refused("unresolved", self.deposit())
        self.assertEqual(self.deposit("other words").status, "accepted")
        for change in (dict(state="failed"), dict(state="delivered"), dict(state="queued", peer=self.other.hash.hex()),
                       dict(state="received", outgoing=False)):
            self.inbox.rows = [dict(row, **change)]
            self.entries.clear()
            self.keeper.locally_processed_transient_ids.clear()
            self.assertEqual(self.deposit().status, "accepted", change)
        self.assertEqual(self.inbox.rows, [dict(row, state="received", outgoing=False)])

    def test_recipient_stamp_cost_from_the_cache_is_paid(self):
        self.inbox.router.outbound_stamp_costs[self.peer.hash] = [0, 4]
        self.assertEqual(self.deposit().status, "accepted")
        (*_, m), = self.stored()
        self.assertTrue(m.validate_stamp(4))
        self.assertEqual(self.inbox.router.outbound_stamp_costs, {self.peer.hash: [0, 4]})



    def test_competing_threads_consume_one_approval(self):
        from concurrent.futures import ThreadPoolExecutor
        approval = self.approve()
        barrier = threading.Barrier(8)
        def attempt(_):
            barrier.wait(timeout=5)
            return mailbox_submit.submit(approval, **self.scope()).status
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(attempt, range(8)))
        self.assertEqual(sorted(results), ["accepted"] + ["invalid_grant"] * 7)
        self.assertEqual((len(self.links), len(self.sent), len(self.entries)), (1, 1, 1))

    def test_route_lost_or_replaced_during_stamping(self):
        original = LXMF.LXMessage.get_propagation_stamp
        def change(msg, cost):
            stamp = original(msg, cost)
            self.via = SimpleNamespace(online=True, detached=False)
            return stamp
        with patch.object(LXMF.LXMessage, "get_propagation_stamp", change):
            self.refused("unavailable", self.deposit())

    def test_slow_identity_check_after_reserve(self):
        clock = [100.]
        probe = LocalLink.get_remote_identity
        def slow(link):
            if self.marker() is not None:
                clock[0] += 181
            return probe(link)
        with patch.object(mailbox_submit, "_now", side_effect=lambda: clock[0]), \
                patch.object(LocalLink, "get_remote_identity", slow):
            for text in ("short", LONG):
                self.assertEqual(self.deposit(text).status, "expired")
                self.assertIsNone(self.marker())
        self.assertFalse(self.sent)

    def test_journal_error_before_and_after_handoff(self):
        journal = mailbox_submit.Journal
        with patch.object(journal, "reserve", side_effect=mailbox_submit.JournalError):
            self.assertEqual(self.deposit().status, "storage_failed")
            self.assertFalse(self.sent)
        with patch.object(journal, "resolve", side_effect=mailbox_submit.JournalError):
            result = self.deposit()
            self.assertTrue(result.uncertain and result.status == "storage_failed")
        self.refused_after_attempt()
        self.resolve()

    def test_stop_and_competing_actions_during_stamp(self):
        entered = threading.Event()
        result = []
        def delayed(msg, cost):
            entered.set()
            self.assertTrue(self.inbox.closing.wait(3))
            return None
        self.inbox.router.exit_handler = lambda: None
        self.inbox.R = SimpleNamespace(Reticulum=SimpleNamespace(exit_handler=lambda: None))
        with patch.object(LXMF.LXMessage, "get_propagation_stamp", delayed):
            t = threading.Thread(target=lambda: result.append(self.deposit()))
            t.start()
            self.assertTrue(entered.wait(5))
            opts = self.scope()
            opts.pop('text')
            fetch = mailbox_sync.check_mailbox(self.inbox, **opts, approved=lambda: True, cancel=threading.Event())
            self.assertEqual(fetch.status, "busy")
            self.assertIn("in progress", messenger.send(self.peer.hash.hex(), "other"))
            self.assertIn('"ok":true', messenger.shutdown())
            t.join(5)
        self.assertIn(result[0].status, ("cancelled", "profile_unavailable"))
        self.assertFalse(self.links or self.sent)

if __name__ == "__main__":
    unittest.main()
