"""Real LXMF envelopes and reference /get handler, isolated from network I/O."""
from contextlib import ExitStack
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))

import LXMF
from LXMF.LXMPeer import LXMPeer
from LXMF.LXStamper import STAMP_SIZE
import RNS
from RNS.vendor import umsgpack

import mailbox_sync
import mailbox_store
import messenger


# The fixtures replace these two. Contacts puts the library's own back.
RECALL, RECALL_APP_DATA = RNS.Identity.recall, RNS.Identity.recall_app_data


class Contacts:
    """The pinned library's contact table, cleaner and database, in a private folder.

    Only announcements, routes and age are modelled: contacts are recorded
    directly, cleaning sees no route, and a stored time stands in for waiting.
    """
    def __init__(self, case, root, heard):
        self.stack = ExitStack()
        case.addCleanup(self.stack.close)
        (root / "contacts").mkdir()
        self.instance = object.__new__(RNS.Reticulum)
        self.instance.is_connected_to_shared_instance = False
        for kind, key, value in [(RNS.Identity, "recall", RECALL), (RNS.Identity, "recall_app_data", RECALL_APP_DATA),
                                 (RNS.Identity, "known_destinations", {}), (RNS.Identity, "known_ratchets", {}),
                                 (RNS.Identity, "known_destinations_store", None),
                                 (RNS.Reticulum, "storagepath", str(root / "contacts")),
                                 (RNS.Reticulum, "get_instance", lambda: self.instance)]:
            self.stack.enter_context(patch.object(kind, key, value))
        self.stack.enter_context(patch.object(RNS.Transport, "owner", self.instance, create=True))
        self.stack.callback(lambda: RNS.Identity.known_destinations_store.close())
        RNS.Identity.load_known_destinations()
        for destination, app_data in heard:
            RNS.Identity.remember(b"p"*32, destination.hash, destination.identity.get_public_key(), app_data)

    def used(self):
        return {h for h, entry in RNS.Identity.known_destinations.items() if entry[4]}

    def restart_and_clean(self):
        """Save, reopen and clean, as if every announcement were older than the library's limit for unused contacts."""
        table = RNS.Identity.known_destinations
        for h, entry in table.items():
            entry[0] -= RNS.Transport.UNUSED_DESTINATION_LINGER + 60
            RNS.Identity._kd_mark_dirty(h)
        RNS.Identity.flush_known_destinations()
        RNS.Identity.known_destinations_store.close()
        table.clear()
        RNS.Identity.load_known_destinations()
        assert table
        with patch.object(RNS.Transport, "has_path", return_value=False):
            RNS.Identity.clean_known_destinations()
        return set(table)


class LocalLink:
    """Synchronous callback exercises response-before-return behavior."""
    def __init__(self, fixture, destination):
        self.fixture = fixture
        self.destination = destination
        self.initiator = True
        self.status = RNS.Link.ACTIVE
        self.local = None
        self.closed = False

    def identify(self, identity):
        self.local = identity

    def get_remote_identity(self):
        return self.destination.identity

    def request(self, path, data, timeout, max_response_size, response_callback, failed_callback):
        f = self.fixture
        f.calls.append((path, data, max_response_size, timeout))
        stage = len(f.calls)
        response = f.router.message_get_request(path, data, None, self.local, 1.0)
        response = f.hook(stage, response)
        receipt = SimpleNamespace(link=self, status=RNS.RequestReceipt.READY,
                                  get_response=lambda: response)
        if stage == f.hold:
            f.return_late = lambda: response_callback(receipt)
            f.waiting.set()
        elif stage == f.fail_at:
            failed_callback(receipt)
        else:
            response_callback(receipt)
        return object() if stage == f.substitute else receipt

    def teardown(self):
        self.closed = True
        self.status = RNS.Link.CLOSED


class MailboxSync(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        for kind, key, value in [(RNS.Transport, "register_destination", lambda d: None),
                                 (RNS.Transport, "STAMP_DESTINATIONS", False),
                                 (RNS.Identity, "get_ratchet", lambda d: None)]:
            stack.enter_context(patch.object(kind, key, value))

        def dest(aspect="delivery"):
            return RNS.Destination(RNS.Identity(), RNS.Destination.IN,
                                   RNS.Destination.SINGLE, "lxmf", aspect)

        self.local, self.peer, self.other, self.node = dest(), dest(), dest(), dest("propagation")
        self.identities = {x.hash: x.identity for x in (self.local, self.peer, self.other, self.node)}
        stack.enter_context(patch.object(RNS.Identity, "recall",
                                         lambda h, **kw: self.identities.get(h)))
        self.routes = stack.enter_context(patch.object(RNS.Transport, "has_path", return_value=True))
        self.discovery = stack.enter_context(patch.object(RNS.Transport, "request_path"))
        self.expected_paths = []
        self.addCleanup(lambda: self.assertEqual(self.discovery.call_args_list, self.expected_paths))
        self.inbox = messenger._Inbox(self.root, "")
        self.inbox.dest = self.local
        self.inbox.handle = stack.enter_context(messenger._exclusive(self.root))
        self.inbox._online = lambda: True
        stack.enter_context(patch.object(messenger, "_session", self.inbox))

        self.router = object.__new__(LXMF.LXMRouter)
        self.router.auth_required = True
        self.router.allowed_list = [self.local.identity.hash]
        self.router.propagation_entries = {}
        self.router.client_propagation_messages_served = 0
        self.entries = self.router.propagation_entries
        self.links, self.calls = [], []
        self.hook = lambda stage, response: response
        self.hold = self.fail_at = self.substitute = None
        self.waiting = threading.Event()
        self.cancel = threading.Event()
        self.options = dict(recipient=self.local.hash, sender=self.peer.hash, node=self.node.hash,
                            approved=lambda: True, cancel=self.cancel, request_cleanup=True)
        self.connect = stack.enter_context(patch.object(RNS, "Link", wraps=RNS.Link))
        # A stub supplies only the transport boundary. Both local and remote
        # endpoints still use the installed library's destinations and handler.
        from RNS.Link import Link
        for name in ("ACTIVE", "PENDING", "HANDSHAKE", "CLOSED"):
            setattr(self.connect, name, getattr(Link, name))

        def connect(destination, established_callback):
            link = LocalLink(self, destination)
            self.links.append(link)
            established_callback(link)
            return link
        self.connect.side_effect = connect

    def put(self, body="message", peer=None, recipient=None):
        target = RNS.Destination((recipient or self.local).identity, RNS.Destination.OUT,
                                 RNS.Destination.SINGLE, "lxmf", "delivery")
        m = LXMF.LXMessage(target, peer or self.peer, body, desired_method=LXMF.LXMessage.PROPAGATED)
        m.pack()
        raw, = umsgpack.unpackb(m.propagation_packed)[1]
        path = self.root / ("item-" + str(len(self.entries)))
        path.write_bytes(raw + bytes(STAMP_SIZE))
        self.entries[m.transient_id] = [self.local.hash, str(path)]
        return m

    def fetch(self, **kw):
        return mailbox_sync.check_mailbox(self.inbox, **{**self.options, **kw})

    def test_manual_fetch_verifies_before_cleanup(self):
        msg = self.put()
        def observe(stage, data):
            if stage == 3:
                disk = messenger._Inbox(self.root, "")
                self.assertEqual(disk.rows[0]["text"], "message")
                self.assertEqual(disk.seen, [msg.hash.hex()])
            return data
        self.hook = observe
        r = self.fetch()
        self.assertEqual(r, mailbox_sync.FetchResult("verified", 1, 1, 1, 1))
        self.assertEqual(self.entries, {})
        self.assertTrue(self.links[0].closed)
        self.assertEqual([x[1] for x in self.calls],
                         [[None, None], [[msg.transient_id], [], 25], [None, [msg.transient_id]]])
        self.assertLessEqual(sum(x[2] for x in self.calls), 65536)
        self.assertTrue(all(x[0] == LXMPeer.MESSAGE_GET_PATH and 0 < x[3] <= 60 for x in self.calls))

    def test_remote_left_by_default_and_rechecked_after_restart(self):
        self.put()
        del self.options["request_cleanup"]
        r = self.fetch()
        self.assertEqual((r.verified, r.cleanup_attempted, len(self.entries)), (1, 0, 1))
        old = self.inbox
        self.inbox = messenger._Inbox(old.folder, "")
        self.inbox.dest, self.inbox.handle, self.inbox._online = old.dest, old.handle, old._online
        messenger._session = self.inbox
        r = self.fetch(request_cleanup=True)
        self.assertEqual((r.verified, len(self.inbox.rows), len(self.entries)), (1, 1, 0))
        self.assertEqual(len(self.links), 2)

    def test_foreground_grant_exact_addresses_route_and_session_required(self):
        self.put()
        for change in (dict(approved=lambda: False), dict(approved=lambda: 1), dict(request_cleanup=1),
                       dict(sender=self.local.hash), dict(node=self.other.hash),
                       dict(recipient=self.other.hash), dict(node=b"bad")):
            self.assertEqual(self.fetch(**change).verified, 0)
        self.assertEqual(self.links, [])
        self.assertEqual(self.calls, [])

    def test_explicit_fetch_acquires_missing_node_path_once_with_original_budget(self):
        self.put("Waiting mailbox text")
        clock, routed = [100.], [False]
        self.routes.side_effect = lambda address: routed[0]
        self.expected_paths = [call(self.node.hash)]

        def learned(delay):
            self.assertEqual(delay, .1)
            clock[0] += 10
            routed[0] = True
            return False

        with patch.object(mailbox_sync, "_now", side_effect=lambda: clock[0]), \
             patch.object(self.cancel, "wait", side_effect=learned):
            result = self.fetch(request_cleanup=False)
        self.assertEqual(result, mailbox_sync.FetchResult("verified", 1, 1, 1, 0))
        self.assertEqual(len(self.links), 1)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(0 < request[3] <= 50 for request in self.calls))
        self.assertEqual([row["text"] for row in self.inbox.rows], ["Waiting mailbox text"])

    def test_missing_path_never_bypasses_known_contacts_or_current_consent(self):
        contacts = self.contacts()
        self.routes.return_value = False
        self.assertEqual(self.fetch(approved=lambda: False).status, "cancelled")
        self.assertEqual(self.fetch(sender=b"x"*16).status, "unavailable")
        self.assertEqual(self.fetch(node=b"x"*16).status, "unavailable")
        self.routes.side_effect = lambda address: self.cancel.set() or False
        self.assertEqual(self.fetch().status, "cancelled")
        self.assertEqual((contacts.used(), self.links, self.calls), (set(), [], []))

    def test_cancel_during_path_lookup_opens_no_link_or_contact_use(self):
        contacts = self.contacts()
        self.routes.return_value = False
        self.expected_paths = [call(self.node.hash)]
        self.discovery.side_effect = lambda address: self.cancel.set()
        self.assertEqual(self.fetch().status, "cancelled")
        self.assertEqual((contacts.used(), self.links, self.calls), (set(), [], []))

    def test_path_lookup_expiry_does_not_extend_grant_or_mark_contacts(self):
        contacts = self.contacts()
        clock = [100.]
        self.routes.return_value = False
        self.expected_paths = [call(self.node.hash)]

        def expire(address):
            clock[0] += 60

        self.discovery.side_effect = expire
        with patch.object(mailbox_sync, "_now", side_effect=lambda: clock[0]):
            self.assertEqual(self.fetch().status, "expired")
        self.assertEqual((contacts.used(), self.links, self.calls), (set(), [], []))

    def contacts(self):
        return Contacts(self, self.root, [(d, None) for d in (self.peer, self.other, self.node)])

    def test_contacts_only_heard_are_forgotten_and_the_check_fails_closed(self):
        self.assertEqual(self.contacts().restart_and_clean(), set())
        self.assertEqual(self.fetch().status, "unavailable")
        self.assertEqual(self.links, [])

    def test_a_confirmed_check_keeps_only_its_two_contacts(self):
        contacts = self.contacts()
        # An empty mailbox: no received message can mark the sender instead.
        self.assertEqual(self.fetch().status, "empty")
        pair = {self.peer.hash, self.node.hash}
        self.assertEqual(contacts.used(), pair)
        self.assertEqual(contacts.restart_and_clean(), pair)
        self.assertEqual(self.fetch().status, "empty")
        # Ordinary use, never permanent retention.
        self.assertTrue(all(RNS.Identity.known_destinations[h][4] > 0 for h in pair))

    def test_a_refused_or_cancelled_check_is_no_use(self):
        contacts = self.contacts()
        for change in (dict(approved=lambda: False), dict(sender=self.local.hash), dict(node=self.other.hash),
                       dict(sender=self.node.hash, node=self.peer.hash), dict(recipient=self.other.hash),
                       dict(sender=b"x"*16), dict(request_cleanup=1)):
            self.assertEqual(self.fetch(**change).listed, 0)
        with patch.object(self.inbox, "stopped", True):
            self.assertEqual(self.fetch().status, "profile_unavailable")
        with patch.object(mailbox_sync, "_SECONDS", 0):
            self.assertEqual(self.fetch().status, "expired")
        self.routes.side_effect = lambda h: self.cancel.set() or True  # Cancelled during the lookups.
        self.assertEqual(self.fetch().status, "cancelled")
        self.assertEqual((contacts.used(), self.links), (set(), []))

    def test_consent_lost_while_recording_use_opens_no_link(self):
        contacts = self.contacts()  # A shared instance answers this call over a socket, so it can be slow.
        contacts.instance._used_destination_data = lambda h: self.cancel.set()
        self.assertEqual(self.fetch().status, "cancelled")
        self.assertEqual(self.links, [])

    def test_substituted_link_cannot_identify(self):
        self.put()
        with patch.object(LocalLink, "get_remote_identity", return_value=self.peer.identity):
            self.assertEqual(self.fetch().status, "link_lost")
        self.assertIsNone(self.links[0].local)
        self.assertTrue(self.links[0].closed)
        self.assertEqual(self.calls, [])

    def test_other_senders_and_wrong_profile_untouched(self):
        valid = self.put("ok")
        self.put("other", peer=self.other)
        self.put("wrong", recipient=self.other)
        r = self.fetch()
        self.assertEqual(r, mailbox_sync.FetchResult("partial", 3, 3, 1, 1))
        self.assertNotIn(valid.transient_id, self.entries)
        self.assertEqual(len(self.entries), 2)

    def test_capacity_and_list_limits(self):
        for i in range(5):
            self.put(str(i))
        first = self.fetch()
        self.assertEqual((first.status, first.listed, first.requested, first.verified,
                          first.cleanup_attempted), ("partial", 5, 3, 3, 3))
        self.assertIsNotNone(first.next_page)
        self.assertEqual(len(self.entries), 2)
        self.hook = lambda stage, data: [bytes([i])*32 for i in range(65)]
        self.assertEqual(self.fetch().status, "invalid_list")
        self.assertEqual(len(self.calls), 4)

    def test_fresh_grant_per_page_can_reach_later_messages(self):
        for i in range(3):
            self.put("x", peer=self.other)
        self.put("longer")
        first = self.fetch(request_cleanup=False)
        self.assertEqual((first.verified, first.requested), (0, 3))
        self.assertEqual(self.fetch(page=first.next_page, sender=self.other.hash).status, "invalid_page")
        self.assertEqual(self.fetch(page=first.next_page, approved=lambda: False).status, "cancelled")
        self.assertEqual(len(self.links), 1)
        second = self.fetch(page=first.next_page, request_cleanup=False)
        self.assertEqual(second.verified, 1)
        self.assertEqual(len(self.entries), 4)
        self.assertEqual(len(self.inbox.rows), 1)
        self.assertEqual(self.inbox.rows[0]["text"], "longer")
        self.assertIsNone(second.next_page)

    def test_cancel_during_disk_staging_aborts_commit(self):
        self.put()
        load = mailbox_store._history
        def cancel_before_write(inbox):
            stage = load(inbox)
            self.cancel.set()
            return stage
        with patch.object(mailbox_store, "_history", side_effect=cancel_before_write):
            self.assertEqual(self.fetch().status, "cancelled")
        self.assertEqual(self.inbox.rows, [])
        self.assertFalse(self.inbox.file.exists())
        self.assertEqual(len(self.entries), 1)

    def test_cleanup_handoff_pins_the_row_without_holding_history_lock(self):
        self.put()
        acquired = []
        pinned = []
        def try_writer():
            got = messenger._lock.acquire(blocking=False)
            acquired.append(got)
            pinned.append(set(self.inbox.pinned_rows))
            if got:
                messenger._lock.release()
        def observe(stage, data):
            thread = threading.Thread(target=try_writer)
            thread.start()
            thread.join(timeout=1)
            return data
        self.hook = observe
        self.assertEqual(self.fetch().verified, 1)
        self.assertEqual(acquired, [True, True, True])
        self.assertEqual(pinned, [set(), set(), {self.inbox.rows[0]["id"]}])
        self.assertFalse(self.inbox.pinned_rows)

    def test_node_denial_and_bad_lists(self):
        m = self.put()
        self.router.allowed_list = []
        self.assertEqual(self.fetch().status, "invalid_response")
        for case in ([m.transient_id]*2, [b"short"], [None], [bytearray(32)]):
            self.hook = lambda stage, data: case
            self.assertEqual(self.fetch().status, "invalid_list")
        self.assertTrue(all(call[1] == [None, None] for call in self.calls))

    def test_duplicate_bodies_reject_entire_batch(self):
        self.put("first")
        self.put("second")
        self.hook = lambda stage, data: [data[0], data[0]] if stage == 2 else data
        self.assertEqual(self.fetch().status, "invalid_response")
        self.assertEqual((self.inbox.rows, len(self.entries)), ([], 2))

    def test_malformed_body_does_not_block_valid_requested_item(self):
        good = self.put("valid")
        bad = self.put("not fetched")

        def malformed(stage, data):
            if stage == 2:
                valid, = [body for body in data if RNS.Identity.full_hash(body) == good.transient_id]
                return [valid, "malformed"]
            return data

        self.hook = malformed
        result = self.fetch()
        self.assertEqual(result, mailbox_sync.FetchResult("partial", 2, 2, 1, 1))
        self.assertEqual([row["text"] for row in self.inbox.rows], ["valid"])
        self.assertTrue(bad.transient_id in self.entries)
        self.assertFalse(good.transient_id in self.entries)
        self.assertEqual(self.calls[-1][1], [None, [good.transient_id]])

    def test_corrupt_stored_body_does_not_block_valid_requested_item(self):
        good = self.put("valid")
        bad = self.put("not fetched")
        # The real reference handler lists the old ID but serves damaged bytes.
        Path(self.entries[bad.transient_id][1]).write_bytes(b"damaged" + bytes(STAMP_SIZE))
        result = self.fetch()
        self.assertEqual(result, mailbox_sync.FetchResult("partial", 2, 2, 1, 1))
        self.assertEqual([row["text"] for row in self.inbox.rows], ["valid"])
        self.assertEqual([row["text"] for row in messenger._Inbox(self.root, "").rows], ["valid"])
        self.assertTrue(bad.transient_id in self.entries)
        self.assertFalse(good.transient_id in self.entries)
        self.assertEqual(self.calls[-1][1], [None, [good.transient_id]])

    def test_oversized_stored_body_does_not_block_valid_requested_item(self):
        good = self.put("valid")
        raw = b"x" * (messenger.MAX_ENVELOPE + 1)
        ident = RNS.Identity.full_hash(raw)
        path = self.root / "oversized-item"
        path.write_bytes(raw + bytes(STAMP_SIZE))
        self.entries[ident] = [self.local.hash, str(path)]
        result = self.fetch()
        self.assertEqual(result, mailbox_sync.FetchResult("partial", 2, 2, 1, 1))
        self.assertEqual([row["text"] for row in self.inbox.rows], ["valid"])
        self.assertTrue(ident in self.entries)
        self.assertFalse(good.transient_id in self.entries)
        self.assertEqual(self.calls[-1][1], [None, [good.transient_id]])

    def test_all_bad_items_remain_partial_without_save_or_removal(self):
        self.put()
        self.hook = lambda stage, data: [None] if stage == 2 else data
        self.assertEqual(self.fetch(), mailbox_sync.FetchResult("partial", 1, 1))
        self.assertEqual((self.inbox.rows, len(self.entries), len(self.calls)), ([], 1, 2))
        self.assertFalse(self.inbox.file.exists())

    def test_extra_response_item_rejects_batch_before_any_save(self):
        self.put("first")
        self.hook = lambda stage, data: [data[0], b"extra"] if stage == 2 else data
        self.assertEqual(self.fetch(), mailbox_sync.FetchResult("invalid_response", 1, 1))
        self.assertEqual((self.inbox.rows, len(self.entries), len(self.calls)), ([], 1, 2))

    def test_aggregate_response_bound_rejects_batch_before_any_save(self):
        self.put("first")
        self.put("second")
        self.hook = lambda stage, data: [data[0], bytes(mailbox_sync._BODY_BYTES)] if stage == 2 else data
        self.assertEqual(self.fetch(), mailbox_sync.FetchResult("invalid_response", 2, 2))
        self.assertEqual((self.inbox.rows, len(self.entries), len(self.calls)), ([], 2, 2))

    def test_timeout_revocation_and_profile_switch_keep_remote_copy(self):
        self.put()
        clock = [1]
        def expire(stage, data):
            clock[0] += 61
            return data
        self.hook = expire
        with patch.object(mailbox_sync, "_now", side_effect=lambda: clock[0]):
            self.assertEqual(self.fetch().status, "expired")
        def revoke(stage, data):
            self.cancel.set()
            return data
        self.hook = revoke
        self.assertEqual(self.fetch().status, "cancelled")
        self.cancel = self.options["cancel"] = threading.Event()
        def switch(stage, data):
            messenger._session = None
            return data
        self.hook = switch
        self.assertEqual(self.fetch().status, "profile_unavailable")
        self.assertEqual((self.inbox.rows, len(self.entries)), ([], 1))

    def test_cancelled_delayed_callback_cannot_save_or_delete(self):
        self.put()
        self.hold = 2
        got = []
        worker = threading.Thread(target=lambda: got.append(self.fetch()), daemon=True)
        worker.start()
        try:
            self.assertTrue(self.waiting.wait(2))
            self.assertEqual(self.fetch().status, "busy")
        finally:
            self.cancel.set()
            worker.join(timeout=2)
        self.assertEqual(got[0].status, "cancelled")
        self.return_late()
        self.assertTrue(self.links[0].closed)
        self.assertEqual((self.inbox.rows, len(self.entries)), ([], 1))

    def test_unmatched_receipt_cannot_save_or_delete(self):
        self.put()
        self.substitute = 2
        self.assertEqual(self.fetch().status, "request_failed")
        self.assertEqual((self.inbox.rows, len(self.entries)), ([], 1))

    def test_unreconciled_history_blocks_later_network_requests(self):
        self.inbox.history_blocked = True
        self.assertEqual(self.fetch().status, "save_unconfirmed")
        self.assertFalse(self.calls)
        with self.assertRaisesRegex(messenger.UserError, "reopen"):
            self.inbox._require_online()

    def test_storage_failure_and_uncertain_readback(self):
        self.put()
        with patch.object(messenger, "_write", side_effect=OSError()):
            self.assertEqual(self.fetch(), mailbox_sync.FetchResult("save_unconfirmed", 1, 1))
        self.assertEqual(self.inbox.rows, [])
        self.assertFalse(self.inbox.file.exists())
        self.assertEqual(len(self.entries), 1)
        with patch.object(mailbox_store, "present", return_value=False):
            self.assertEqual(self.fetch().status, "readback_failed")
        self.assertEqual((len(self.inbox.rows), len(self.entries)), (1, 1))

    def test_second_save_uncertain_stops_all_cleanup_and_paging(self):
        for i in range(4):
            self.put(str(i))
        original = messenger._write
        def write_then_fail(path, raw):
            original(path, raw)
            if len(self.inbox.rows) == 1:
                raise OSError("after replace")
        with patch.object(messenger, "_write", side_effect=write_then_fail):
            self.assertEqual(self.fetch(), mailbox_sync.FetchResult("save_unconfirmed", 4, 3, 1))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.entries), 4)
        self.assertEqual(len(self.inbox.rows), 2)
        self.assertEqual(self.inbox.rows, messenger._Inbox(self.root, "").rows)

    def test_lost_removal_response_never_reports_deletion(self):
        self.put()
        self.fail_at = 3
        r = self.fetch()
        self.assertEqual((r.status, r.verified, r.cleanup_attempted), ("request_failed", 1, 1))
        self.assertEqual(self.entries, {})
        self.assertEqual(len(self.inbox.rows), 1)

    def test_deadline_during_last_link_check_is_not_a_removal_attempt(self):
        self.put()
        clock = [0]
        present = mailbox_store.present

        def online():
            clock[0] += mailbox_sync._SECONDS
            return True

        def readback(*args):
            saved = present(*args)
            self.inbox._online = online
            return saved

        with patch.object(mailbox_store, "present", side_effect=readback), \
                patch.object(mailbox_sync, "_now", side_effect=lambda: clock[0]):
            result = self.fetch()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.entries), 1)
        self.assertEqual(result, mailbox_sync.FetchResult("expired", 1, 1, 1, 0))

    def test_cancel_during_last_connection_check_prevents_removal(self):
        self.put()
        present = mailbox_store.present

        def readback(*args):
            saved = present(*args)

            def online():
                self.cancel.set()
                return True

            self.inbox._online = online
            return saved

        with patch.object(mailbox_store, "present", side_effect=readback):
            result = self.fetch()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.entries), 1)
        self.assertEqual(result, mailbox_sync.FetchResult("cancelled", 1, 1, 1, 0))
        self.assertEqual(len(messenger._Inbox(self.root, "").rows), 1)

    def test_losing_foreground_during_last_link_check_prevents_removal(self):
        self.put()
        present = mailbox_store.present
        visible = threading.Event()
        visible.set()

        def readback(*args):
            saved = present(*args)

            def remote():
                visible.clear()
                return self.node.identity

            self.links[0].get_remote_identity = remote
            return saved

        with patch.object(mailbox_store, "present", side_effect=readback):
            result = self.fetch(approved=visible.is_set)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.entries), 1)
        self.assertEqual(result, mailbox_sync.FetchResult("cancelled", 1, 1, 1, 0))
        self.assertTrue(self.links[0].closed)

    def test_retained_evicted_item_does_not_block_next_page(self):
        old = self.put("a")
        # Keep the oldest ID in the dedup list but rotate its row off disk.
        with patch.object(messenger, "MAX_HISTORY", 1):
            self.assertEqual(self.fetch(request_cleanup=False).verified, 1)
            self.inbox.add("0"*64, self.peer.hash, "recent", False)
        self.assertIn(old.hash.hex(), self.inbox.seen)
        self.assertEqual([r["text"] for r in self.inbox.rows], ["recent"])
        self.calls.clear()
        for body in ("second", "third message", "fourth message on next page"):
            self.put(body)
        first = self.fetch()
        self.assertEqual((first.status, first.verified, first.cleanup_attempted), ("partial", 2, 2))
        self.assertIsNotNone(first.next_page)
        self.assertIn(old.transient_id, self.entries)
        self.assertEqual(len(self.entries), 2)
        self.assertEqual(len(self.links), 2)
        second = self.fetch(page=first.next_page)
        self.assertEqual((second.verified, second.cleanup_attempted), (1, 1))
        self.assertEqual(list(self.entries), [old.transient_id])
        disk = messenger._Inbox(self.root, "")
        self.assertIn(old.hash.hex(), disk.seen)
        self.assertCountEqual([r["text"] for r in disk.rows],
                              ["recent", "second", "third message", "fourth message on next page"])

    def test_rotation_while_saving_page_counts_only_confirmed_rows(self):
        self._rotate_during_fetch(cleanup=False)

    def test_rotation_while_saving_page_only_removes_remaining_rows(self):
        self._rotate_during_fetch(cleanup=True)

    def _rotate_during_fetch(self, cleanup):
        old = self.put("a")
        self.assertEqual(self.fetch(request_cleanup=False).verified, 1)
        with patch.object(messenger, "MAX_HISTORY", 3):
            self.inbox.add("0"*64, self.peer.hash, "local one", False)
            self.inbox.add("1"*64, self.peer.hash, "local two", False)
            new = [self.put(body) for body in ("second", "third message", "later on next page")]
            first = self.fetch(request_cleanup=cleanup)
            self.assertEqual((first.status, first.verified, first.cleanup_attempted),
                             ("partial", 2, 2 if cleanup else 0))
            self.assertIsNotNone(first.next_page)
            self.assertIn(old.transient_id, self.entries)
            if cleanup:
                self.assertCountEqual(self.calls[-1][1][1], [m.transient_id for m in new[:2]])
            else:
                self.assertEqual(len(self.entries), 4)
            self.assertNotIn(old.hash.hex(), {r["id"] for r in self.inbox.rows})
            result = self.fetch(request_cleanup=cleanup, page=first.next_page)
            self.assertEqual(result.verified, 1)
            self.assertIn(old.transient_id, self.entries)
            disk = messenger._Inbox(self.root, "")
            self.assertCountEqual([r["id"] for r in disk.rows], [m.hash.hex() for m in new])

    def test_divergent_seen_list_still_blocks_paging_and_removal(self):
        self.inbox.add("0"*64, self.peer.hash, "local", False)
        old = self.put("a")
        self.inbox.seen.append(old.hash.hex())
        for i in range(3):
            self.put("new text " + str(i))
        result = self.fetch()
        self.assertEqual(result, mailbox_sync.FetchResult("save_unconfirmed", 4, 3))
        self.assertEqual(len(self.entries), 4)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.inbox.rows), 1)

    def test_removal_request_raising_after_handoff_is_an_attempt(self):
        self.put()

        def lose_reply(stage, response):
            if stage == 3:
                raise OSError("transport interrupted")
            return response

        self.hook = lose_reply
        self.assertEqual(self.fetch(), mailbox_sync.FetchResult("error", 1, 1, 1, 1))
        self.assertEqual(self.entries, {})
        self.assertEqual(len(messenger._Inbox(self.root, "").rows), 1)

    def test_empty(self):
        self.assertEqual(self.fetch(), mailbox_sync.FetchResult("empty"))
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
