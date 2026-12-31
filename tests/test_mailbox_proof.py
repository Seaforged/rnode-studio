"""The private operator's acknowledgment policy on the pinned LXMF router itself.

Run python -IB tests/test_mailbox_proof.py with rns 1.6.2 and lxmf 0.9.4. A Reticulum instance without interfaces
in a scratch folder, disposable identities and synthetic envelopes: no sockets, radio or anyone's keys. A failed
write is injected into the router module's own open(). The router accepts any propagation stamp here (cost 13,
flexibility 13), so no proof of work is needed and the stamp check itself is not under test.
"""
import atexit
import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import LXMF
from LXMF import LXStamper
from LXMF.LXMPeer import LXMPeer
import RNS
import RNS.vendor.umsgpack as msgpack
import mailbox_proof

ROUTER = sys.modules["LXMF.LXMRouter"]
SCRATCH = Path(tempfile.mkdtemp(prefix="proof-"))
atexit.register(shutil.rmtree, SCRATCH, True)  # registered first, so it runs after the routers' own exit handlers
(SCRATCH / "rns").mkdir()
(SCRATCH / "rns" / "config").write_text("[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n")
RNS.Reticulum(configdir=str(SCRATCH / "rns"), loglevel=RNS.LOG_CRITICAL)


def envelope(to, size=150):
    """A stamped envelope for the delivery address to, as a client deposits it. Its stamp value is above 0, as
    a real stamp's is, so the store's file name carries it."""
    data = to + os.urandom(size)
    block = LXStamper.stamp_workblock(RNS.Identity.full_hash(data), expand_rounds=LXStamper.WORKBLOCK_EXPAND_ROUNDS_PN)
    while True:
        stamp = os.urandom(LXStamper.STAMP_SIZE)
        if LXStamper.stamp_value(block, stamp) > 0:
            return data + stamp


def tid(stamped):
    return RNS.Identity.full_hash(stamped[:-LXStamper.STAMP_SIZE])


def packed(*stamped):
    return msgpack.packb([time.time(), list(stamped)])


class Link(SimpleNamespace):
    def __init__(self):
        super().__init__(initiator=False, status=RNS.Link.ACTIVE, teardown=Mock(), link_id=os.urandom(16),
                         get_remote_identity=lambda: None)


def packet(link=None):
    return SimpleNamespace(destination_type=RNS.Destination.LINK, packet_type=RNS.Packet.DATA,
                           context=RNS.Packet.NONE, link=link or Link(), prove=Mock())


class Failing:
    """The router module's open(), failing for files in one store after writing `keep` bytes."""
    def __init__(self, store, keep=None):
        self.store, self.keep = store, keep

    def __call__(self, path, mode="r", *args, **kwargs):
        if not str(path).startswith(self.store) or "w" not in mode:
            return open(path, mode, *args, **kwargs)
        if self.keep is None:
            raise OSError(28, "No space left on device")
        handle = open(path, mode, *args, **kwargs)
        keep = self.keep

        class Partial:
            def write(self, data):
                handle.write(data[:keep])
                handle.flush()
                raise OSError(28, "No space left on device")

            def close(self):
                handle.close()

            def __del__(self):
                handle.close()
        return Partial()


class Store(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=SCRATCH)
        self.reader = RNS.Identity()
        self.to = RNS.Destination.hash(self.reader, "lxmf", "delivery")
        self.routers = []
        self.backups = []
        timer = patch.object(mailbox_proof, "Timer", side_effect=lambda delay, run: SimpleNamespace(
            start=lambda: self.backups.append((delay, run))))
        timer.start()
        self.addCleanup(timer.stop)
        self.addCleanup(self.close)

    def router(self, policy=True, recipients=None):
        router = LXMF.LXMRouter(identity=RNS.Identity(), storagepath=self.folder, autopeer=False, max_peers=0,
                                propagation_cost=13, propagation_cost_flexibility=13)
        self.routers.append(router)
        if policy:
            self.aside = mailbox_proof.verify_store(router)
            mailbox_proof.enable_backup_proof(router, recipients)
        router.enable_propagation()
        return router

    def close(self):
        for router in self.routers:
            router.exit_handler()  # saves the IDs it has seen and ends its jobs. Each router has its own identity.

    def restart(self):
        self.close()
        self.routers = []
        return self.router()

    def files(self, part="messagestore"):
        folder = Path(self.folder) / "lxmf" / part
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def deposit(self, router, *stamped, link=None):
        sent = packet(link)
        router.propagation_packet(packed(*stamped), sent)
        return sent

    def stored(self, stamped):
        self.assertEqual([f.read_bytes() for f in self.files() if f.name.startswith(tid(stamped).hex())], [stamped])


class PinnedRouter(Store):
    def test_red_the_pinned_router_alone_proves_a_packet_whose_write_failed(self):
        router = self.router(policy=False)
        mail = envelope(self.to)
        with patch.object(ROUTER, "open", Failing(router.messagepath), create=True):
            sent = self.deposit(router, mail)
        sent.prove.assert_called_once()  # positive storage assurance for an envelope that is not on disk
        self.assertEqual(self.files(), [])
        self.assertIn(tid(mail), router.locally_processed_transient_ids)
        sent = self.deposit(router, mail)  # and the sender's retry is a remembered duplicate, proved, never stored
        sent.prove.assert_called_once()
        self.assertEqual(self.files(), [])


class Commit(Store):
    def test_fresh_write_failure_gets_no_proof_and_the_same_envelope_can_be_stored_later(self):
        router = self.router()
        mail = envelope(self.to)
        with patch.object(ROUTER, "open", Failing(router.messagepath), create=True):
            sent = self.deposit(router, mail)
        sent.prove.assert_not_called()
        sent.link.teardown.assert_called()
        self.assertNotIn(tid(mail), router.locally_processed_transient_ids)
        self.assertNotIn(tid(mail), router.propagation_entries)
        self.assertEqual((self.files(), self.backups), ([], []))
        sent = self.deposit(router, mail)  # the sender's retry of the same envelope
        sent.prove.assert_called_once()
        sent.link.teardown.assert_not_called()
        self.stored(mail)

    def test_partial_write_is_moved_out_of_the_store_and_not_proved(self):
        router = self.router()
        mail = envelope(self.to)
        with patch.object(ROUTER, "open", Failing(router.messagepath, keep=40), create=True):
            sent = self.deposit(router, mail)
        sent.prove.assert_not_called()
        self.assertEqual(self.files(), [])
        aside, = self.files("set-aside")
        self.assertEqual(aside.read_bytes(), mail[:40])
        self.assertEqual(router.message_get_request(None, [None, None], None, self.reader, time.time()), [])

    def test_existing_valid_duplicate_is_proved_again_and_stored_once(self):
        router = self.router()
        mail = envelope(self.to)
        for _ in range(2):
            self.deposit(router, mail).prove.assert_called_once()
        self.stored(mail)
        self.assertEqual(len(self.files()), 1)

    def test_remembered_id_with_a_missing_or_truncated_file_gets_no_proof_and_nothing_new(self):
        router = self.router()
        missing, short = envelope(self.to), envelope(self.to)
        for mail in (missing, short):
            self.deposit(router, mail).prove.assert_called_once()
        path = {mail: router.propagation_entries[tid(mail)][1] for mail in (missing, short)}
        os.unlink(path[missing])
        Path(path[short]).write_bytes(short[:-1])
        for mail in (missing, short):
            sent = self.deposit(router, mail)
            sent.prove.assert_not_called()
            sent.link.teardown.assert_called()
            self.assertIn(tid(mail), router.locally_processed_transient_ids)
        self.assertEqual([f.read_bytes() for f in self.files()], [short[:-1]])  # nothing written in their place

    def test_restart_indexes_intact_envelopes_and_sets_damaged_ones_aside(self):
        router = self.router()
        kept, damaged = envelope(self.to), envelope(self.to)
        for mail in (kept, damaged):
            self.deposit(router, mail).prove.assert_called_once()
        damaged_path = router.propagation_entries[tid(damaged)][1]
        router = self.restart()
        self.assertEqual(self.aside, 0)
        Path(damaged_path).write_bytes(damaged[:-1])
        router = self.restart()
        self.assertEqual((self.aside, list(router.propagation_entries)), (1, [tid(kept)]))
        self.deposit(router, kept).prove.assert_called_once()
        self.deposit(router, damaged).prove.assert_not_called()  # its ID is remembered across the restart
        self.stored(kept)
        self.assertEqual([f.read_bytes() for f in self.files("set-aside")], [damaged[:-1]])

    def test_two_listings_after_a_restart_name_the_same_envelope(self):
        router = self.router()
        mail = envelope(self.to)
        self.deposit(router, mail).prove.assert_called_once()
        router = self.restart()
        for _ in range(2):
            self.assertEqual(router.message_get_request(None, [None, None], None, self.reader, time.time()),
                             [tid(mail)])
        self.stored(mail)

    def test_resource_whose_envelope_is_not_committed_closes_the_link(self):
        router = self.router()
        mail = envelope(self.to, 400)
        link = Link()
        resource = SimpleNamespace(status=RNS.Resource.COMPLETE, data=io.BytesIO(packed(mail)), link=link)
        with patch.object(ROUTER, "open", Failing(router.messagepath), create=True):
            router.propagation_resource_concluded(resource)
        link.teardown.assert_called()
        self.assertNotIn(tid(mail), router.locally_processed_transient_ids)
        link = Link()
        router.propagation_resource_concluded(SimpleNamespace(status=RNS.Resource.COMPLETE,
                                                              data=io.BytesIO(packed(mail)), link=link))
        link.teardown.assert_not_called()  # no proof either way: RNS proved the transfer before LXMF saw it
        self.stored(mail)

    def test_anything_but_one_envelope_of_an_allowed_size_is_refused_before_the_router(self):
        router = self.router()
        for data in (packed(envelope(self.to), envelope(self.to)), packed(envelope(self.to, mailbox_proof.LIMIT)),
                     b"\x92\xcb", packed()):
            sent = packet()
            router.propagation_packet(data, sent)
            sent.prove.assert_not_called()
            sent.link.teardown.assert_called()
        self.assertEqual((self.files(), router.locally_processed_transient_ids), ([], {}))

    def test_a_full_store_refuses_new_mail_and_keeps_proving_what_it_holds(self):
        router = self.router()
        first = envelope(self.to)
        self.deposit(router, first).prove.assert_called_once()
        with patch.object(mailbox_proof, "STORED", 1):
            sent = self.deposit(router, envelope(self.to))
            sent.prove.assert_not_called()
            sent.link.teardown.assert_called()
            self.deposit(router, first).prove.assert_called_once()
        self.assertEqual(len(self.files()), 1)


class Access(Store):
    def test_only_listed_recipients_are_stored_listed_and_served(self):
        other = RNS.Identity()
        router = self.router(recipients={self.to})
        self.assertTrue(router.auth_required)
        sent = self.deposit(router, envelope(RNS.Destination.hash(other, "lxmf", "delivery")))
        sent.prove.assert_not_called()
        sent.link.teardown.assert_called()
        self.assertEqual((self.files(), router.locally_processed_transient_ids), ([], {}))
        mail = envelope(self.to)
        self.deposit(router, mail).prove.assert_called_once()
        listing = lambda who: router.message_get_request(None, [None, None], None, who, time.time())
        self.assertEqual(listing(self.reader), [tid(mail)])
        self.assertEqual(listing(other), LXMPeer.ERROR_NO_ACCESS)
        self.assertEqual(listing(None), LXMPeer.ERROR_NO_IDENTITY)

    def test_recipients_must_be_delivery_addresses(self):
        for bad in (set(), {b"short"}, {self.to.hex()}):
            with self.assertRaises(ValueError):
                mailbox_proof.enable_backup_proof(LXMF.LXMRouter(identity=RNS.Identity(), storagepath=self.folder),
                                                  bad)


class Backup(Store):
    def test_one_bounded_backup_after_a_committed_proof_only(self):
        router = self.router()
        link = Link()
        sent = self.deposit(router, envelope(self.to), link=link)
        other = self.deposit(router, envelope(self.to), link=link)
        self.assertEqual([delay for delay, _ in self.backups], [4.0])  # one slot
        self.backups.pop()[1]()
        self.assertEqual((sent.prove.call_count, other.prove.call_count), (2, 1))
        third = self.deposit(router, envelope(self.to), link=link)
        link.status = RNS.Link.CLOSED
        self.backups.pop()[1]()  # the link closed: no second proof
        third.prove.assert_called_once()

    def test_install_once_and_before_propagation(self):
        router = self.router()
        with self.assertRaises(RuntimeError):
            mailbox_proof.enable_backup_proof(router)
        fresh = LXMF.LXMRouter(identity=RNS.Identity(), storagepath=tempfile.mkdtemp(dir=SCRATCH))
        mailbox_proof.enable_backup_proof(fresh)
        with self.assertRaises(RuntimeError):
            mailbox_proof.enable_backup_proof(fresh)


if __name__ == "__main__":
    unittest.main()
