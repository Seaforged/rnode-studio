"""Recently heard peers and the selected-peer route request. Temporary profiles only, no network.

Announces are handed to the listeners the way pinned RNS 1.6.2 hands over an
accepted one. Routes, the clock and the interface are stand-ins.
"""
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_delivery_edges as edges
import RNS
import messenger as m

OLD_KEYS = {"ok", "address", "name", "connected", "destination_stamp", "messages",
            "pending_verification", "expired_unverified"}
NEW_KEYS = {"discovery_enabled", "discovery_ttl_seconds", "nearby_peers", "peer_lookup"}


class PeerDiscovery(unittest.TestCase):
    setUp = edges.DeliveryEdges.setUp
    _setup_inbox = edges.DeliveryEdges._setup_inbox

    def run(self, result=None):
        # Each test gets an empty handler table, a recorded drop and no real path request.
        self.request, self.drop = Mock(), Mock()
        with patch.object(RNS.Transport, "announce_handlers", {}), \
                patch.object(RNS.Transport, "request_path", self.request), \
                patch.object(m, "PEER_DROP_SECONDS", 0.4):
            return super().run(result)

    def start(self):
        self.inbox.rns = NS(drop_path=self.drop, is_connected_to_shared_instance=False)
        self.inbox.router.announce = Mock()
        self.inbox.router.handle_outbound = Mock()
        return self.address.hex()

    def air(self, identity, data=None, *, response=False, dest=None):
        """Hand over an accepted lxmf.delivery announce as pinned Transport.inbound does."""
        dest = dest or RNS.Destination.hash(identity, "lxmf", "delivery")
        table = RNS.Transport.announce_handlers
        for handler in table.get(RNS.Destination.name_hash("lxmf.delivery"), []) + table.get(None, []):
            if handler.paused or (response and getattr(handler, "receive_path_responses", None) is not True):
                continue
            self.assertEqual(handler._rns_transport_cb_signature_len, 5)
            handler.received_announce(destination_hash=dest, announced_identity=identity, app_data=data,
                                      announce_packet_hash=bytes(32), is_path_response=response)
        return dest.hex()

    def view(self):
        result = json.loads(m.status())
        self.assertTrue(result["ok"])
        return result

    def peers(self):
        return self.view()["nearby_peers"]

    def lookup(self):
        return self.view()["peer_lookup"]

    def on(self):
        result = json.loads(m.set_discovery(True))
        self.assertTrue(result["ok"] and result["discovery_enabled"])
        return self.inbox.listener

    def test_off_at_start_and_switching_is_passive(self):
        self.start()
        first = json.loads(self.inbox.snapshot())
        self.assertEqual(set(first), OLD_KEYS | NEW_KEYS)
        self.assertEqual([first[k] for k in sorted(NEW_KEYS)], [False, 600, [], None])
        self.air(self.peer)
        self.assertEqual(RNS.Transport.announce_handlers, {})
        self.assertEqual(self.peers(), [])
        with patch.object(m, "_write") as write:
            listener = self.on()
            self.assertIs(self.on(), listener)  # Asking again keeps the same period and its list.
            self.assertEqual(sum(map(len, RNS.Transport.announce_handlers.values())), 1)
            heard = self.air(self.peer)
            self.assertEqual([row["address"] for row in self.peers()], [heard])
            off = json.loads(m.set_discovery(False))
            self.assertEqual((off["ok"], off["discovery_enabled"], off["nearby_peers"]), (True, False, []))
            self.assertEqual(RNS.Transport.announce_handlers, {})
            write.assert_not_called()
        self.request.assert_not_called()
        self.drop.assert_not_called()
        self.inbox.router.announce.assert_not_called()
        self.inbox.router.handle_outbound.assert_not_called()
        self.assertEqual(self.inbox.rows, [])
        self.assertFalse(self.inbox.file.exists())
        for wrong in ("on", 1, None):
            self.assertFalse(json.loads(m.set_discovery(wrong))["ok"])
        self.assertFalse(self.view()["discovery_enabled"])
        with patch.object(m, "_session", None):
            self.assertFalse(json.loads(m.set_discovery(True))["ok"])

    def test_refused_registration_or_unreadable_history_does_not_listen(self):
        self.start()
        with patch.object(RNS.Transport, "register_announce_handler"):
            self.assertFalse(json.loads(m.set_discovery(True))["ok"])
        self.assertIsNone(self.inbox.listener)
        self.assertFalse(self.view()["discovery_enabled"])
        self.inbox.history_blocked = True
        self.assertFalse(json.loads(m.set_discovery(True))["ok"])
        self.assertIsNone(self.inbox.listener)
        self.assertEqual(RNS.Transport.announce_handlers, {})

    def test_list_is_capped_deduplicated_ordered_and_expires(self):
        self.start()
        self.on()
        people = [RNS.Identity() for _ in range(m.MAX_PEERS + 1)]
        with patch.object(m.time, "monotonic", return_value=1000.0) as clock:
            heard = []
            for index, person in enumerate(people):
                clock.return_value = 1000.0 + index
                heard.append(self.air(person))
            rows = self.peers()
            self.assertEqual(len(rows), m.MAX_PEERS)
            self.assertEqual([row["address"] for row in rows], heard[:0:-1])  # Newest first, oldest evicted.
            self.assertEqual(rows[0]["age_seconds"], 0)
            self.assertEqual(rows[-1]["age_seconds"], m.MAX_PEERS - 1)
            clock.return_value = 1100.9
            self.air(people[5])
            self.air(people[5], response=True)
            rows = self.peers()
            self.assertEqual(len(rows), m.MAX_PEERS)
            self.assertEqual((rows[0]["address"], rows[0]["age_seconds"], rows[0]["is_path_response"]),
                             (heard[5], 0, True))
            self.assertEqual(sum(row["address"] == heard[5] for row in rows), 1)
            self.assertEqual(len({row["address"] for row in rows}), m.MAX_PEERS)
            clock.return_value = 1001.0 + m.PEER_SECONDS - 0.1
            self.assertIn(heard[1], [row["address"] for row in self.peers()])
            clock.return_value = 1001.0 + m.PEER_SECONDS
            self.assertNotIn(heard[1], [row["address"] for row in self.peers()])
            self.assertEqual(len(self.peers()), m.MAX_PEERS - 1)
            clock.return_value = 1100.9 + m.PEER_SECONDS
            self.assertEqual(self.peers(), [])
            self.assertEqual(self.inbox.peers, {})
            self.assertTrue(self.view()["discovery_enabled"])

    def test_only_a_bound_lxmf_delivery_address_is_listed(self):
        peer = self.start()
        listener = self.on()
        other = RNS.Identity()
        self.air(self.local)  # Our own announce.
        self.air(other, dest=RNS.Destination.hash(other, "lxmf", "propagation"))
        self.air(other, dest=RNS.Destination.hash(self.peer, "lxmf", "delivery"))
        self.air(other, dest=bytes(16))
        self.air(other.hash, dest=RNS.Destination.hash(other, "lxmf", "delivery"))  # A hash is not a key.
        self.air(RNS.Identity(create_keys=False), dest=RNS.Destination.hash(other, "lxmf", "delivery"))
        self.air(None, dest=RNS.Destination.hash(other, "lxmf", "delivery"))
        listener.received_announce(peer, self.peer, None, bytes(32), False)  # Text instead of bytes.
        self.air(other, b"\x91\xc4\x03Eve", dest=bytes(16))  # A good name cannot rescue a wrong address.
        self.assertEqual(self.peers(), [])
        pack = RNS.vendor.umsgpack.packb
        names = [(None, None), (b"", None), (b"\xff\xfe", None), (b"\x92", None), (pack([5, None]), None),
                 (pack([None, 3]), None), (pack({"a": 1}), None), (b"Old style", "Old style"),
                 (pack([b"Ann", None]), "Ann"), (pack(["Ann\u202e\nB\x00ob\t  x".encode(), 8]), "Ann B ob x"),
                 (pack([b"  \n\x07 ", None]), None), (pack([("n" * 47 + " " + "m" * 60).encode()]), "n" * 47),
                 (bytes(600), None)]
        for data, shown in names:
            self.air(self.peer, data)
            row, = self.peers()
            self.assertEqual((row["address"], row["display_name"]), (peer, shown), data)
            self.assertEqual(set(row), {"address", "display_name", "age_seconds", "path_state", "hops",
                                        "is_path_response"})
        self.assertEqual((row["path_state"], row["hops"], row["is_path_response"]), ("known", None, False))
        with patch.object(RNS.Transport, "hops_to", return_value=2):
            self.assertEqual(self.peers()[0]["hops"], 2)
        with patch.object(RNS.Transport, "has_path", return_value=False), \
                patch.object(RNS.Transport, "hops_to", return_value=2):
            self.assertEqual((self.peers()[0]["path_state"], self.peers()[0]["hops"]), ("missing_path", None))
        with patch.object(RNS.Identity, "recall", side_effect=KeyError()):
            self.assertEqual(self.peers()[0]["path_state"], "unknown")
        self.air(other)
        self.assertEqual(self.peers()[0]["path_state"], "missing_identity")
        self.link.online = False
        self.assertEqual({row["path_state"] for row in self.peers()}, {"offline"})
        self.assertEqual(self.inbox.rows, [])  # Hearing a peer saves and sends nothing.
        self.request.assert_not_called()

    def test_off_and_stop_ignore_late_callbacks(self):
        self.start()
        first = self.on()
        heard = self.air(self.peer)
        self.assertEqual(len(self.peers()), 1)
        self.assertTrue(json.loads(m.set_discovery(False))["ok"])
        first.received_announce(bytes.fromhex(heard), self.peer, None, bytes(32), False)
        self.assertEqual((self.peers(), self.inbox.peers), ([], {}))
        second = self.on()
        self.assertIsNot(second, first)
        self.assertEqual(self.peers(), [])  # A new period starts empty.
        first.received_announce(bytes.fromhex(heard), self.peer, None, bytes(32), False)
        self.assertEqual(self.peers(), [])
        second.received_announce(bytes.fromhex(heard), self.peer, None, bytes(32), False)
        self.assertEqual(len(self.peers()), 1)
        with patch.object(RNS.Transport, "has_path", return_value=False):
            self.assertTrue(json.loads(m.request_peer_path(heard))["ok"])
        self.assertIsNotNone(self.inbox.lookup)
        with patch.object(self.inbox.router, "exit_handler", create=True), \
                patch.object(RNS.Reticulum, "exit_handler"):
            self.assertTrue(json.loads(m.shutdown())["ok"])
        self.assertEqual(RNS.Transport.announce_handlers, {})
        for late in (first, second):
            late.received_announce(bytes.fromhex(heard), self.peer, None, bytes(32), False)
        self.assertEqual((self.inbox.peers, self.inbox.listener, self.inbox.lookup), ({}, None, None))
        self.assertFalse(json.loads(m.set_discovery(True))["ok"])
        self.assertFalse(json.loads(m.request_peer_path(heard))["ok"])
        self.assertEqual(RNS.Transport.announce_handlers, {})

    def test_polling_only_reads(self):
        peer = self.start()
        self.on()
        self.air(self.peer)
        self.air(RNS.Identity())
        with patch.object(RNS.Transport, "has_path", return_value=False):
            self.assertTrue(json.loads(m.request_peer_path(peer))["ok"])
        self.request.reset_mock()
        recall, uses = RNS.Identity.recall, []

        def watched(address, **options):
            uses.append(options)
            return recall(address, **options)

        with patch.object(RNS.Identity, "recall", watched), patch.object(m, "_write") as write, \
                patch.object(RNS.Transport, "register_announce_handler") as register, \
                patch.object(RNS.Transport, "deregister_announce_handler") as deregister:
            views = [m.status() for _ in range(5)] + [self.inbox.snapshot()]
            write.assert_not_called()
            register.assert_not_called()
            deregister.assert_not_called()
        self.assertEqual(len(set(views)), 1)
        self.assertEqual(len(json.loads(views[0])["nearby_peers"]), 2)
        self.assertTrue(uses and all(options == {"_no_use": True} for options in uses))
        for unused in (self.request, self.drop, self.inbox.router.announce, self.inbox.router.handle_outbound):
            unused.assert_not_called()
        self.assertEqual(self.inbox.rows, [])
        self.assertFalse(self.inbox.file.exists())

    def test_lookup_refuses_queued_undrained_offline_and_wrong_requests(self):
        peer = self.start()
        router = self.inbox.router
        for refresh in (False, True):
            def refused(address=peer, mode=refresh):
                result = json.loads(m.request_peer_path(address, mode))
                self.assertFalse(result["ok"])
                self.assertEqual(set(result), {"ok", "error"})
                self.request.assert_not_called()
                self.drop.assert_not_called()
                self.assertIsNone(self.inbox.lookup)
                return result["error"]

            # A known route is refreshed. An unknown one is only requested.
            with patch.object(RNS.Transport, "has_path", return_value=refresh):
                for lock in (router.stamp_gen_lock, router.outbound_processing_lock):
                    with lock:
                        self.assertIn("being checked", refused())
                    self.assertFalse(lock.locked())
                waiting = NS(destination_hash=self.address)
                router.pending_outbound.append(waiting)
                self.assertIn("still pending", refused())
                router.pending_outbound.remove(waiting)
                router.pending_deferred_stamps[b"id"] = waiting
                self.assertIn("still pending", refused())
                router.pending_deferred_stamps.clear()
                self.inbox.add("ab"[refresh] * 64, self.address, "waiting", True)
                self.assertIn("still queued", refused())
                self.inbox.rows.clear()
                self.link.online = False
                self.assertIn("offline", refused())
                self.link.online = True
                self.inbox.history_blocked = True
                refused()
                self.inbox.history_blocked = False
                refused(self.inbox.dest.hash.hex())
                refused("12" * 15)
                refused(peer, "yes")
                refused(peer, 1)
                with patch.object(RNS.Identity, "recall", return_value=self.local):
                    self.assertIn("LXMF delivery destination", refused())
                with m._operations:
                    self.assertIn("Another operation", refused())
                self.inbox.closing.set()
                self.assertIn("closing", refused())
                self.inbox.closing.clear()
            # Work for somebody else does not stand in the way.
            router.pending_outbound.append(NS(destination_hash=bytes(16)))
            with patch.object(RNS.Transport, "has_path", return_value=False):
                self.assertTrue(json.loads(m.request_peer_path("12" * 16, refresh))["ok"])
            self.request.assert_called_once_with(bytes.fromhex("12" * 16))
            self.drop.assert_not_called()
            router.pending_outbound.clear()
            self.request.reset_mock()
            self.inbox.lookup = None
        self.inbox.rns.is_connected_to_shared_instance = True
        self.assertIn("shares", refused(peer, True))

    def test_request_is_sent_once_and_watched_for_thirty_seconds(self):
        peer = self.start()
        with patch.object(m.time, "monotonic", return_value=100.0) as clock, \
                patch.object(RNS.Transport, "has_path", return_value=False) as path:
            first = json.loads(m.request_peer_path(peer))
            self.assertEqual(set(first), OLD_KEYS | NEW_KEYS)  # The ordinary snapshot, not a short reply.
            self.assertEqual(first["peer_lookup"], dict(address=peer, status="waiting", remaining_seconds=30,
                                                        request_sent=True, refreshed=False))
            self.assertIsNone(self.inbox.path_watch)
            clock.return_value = 101.9
            self.assertEqual(json.loads(m.request_peer_path(peer))["peer_lookup"]["remaining_seconds"], 29)
            for other in (("12" * 16, False), (peer, True)):
                self.assertIn("Wait a moment", json.loads(m.request_peer_path(*other))["error"])
            self.request.assert_called_once_with(self.address)
            clock.return_value = 110.5
            self.assertEqual((self.lookup()["status"], self.lookup()["remaining_seconds"]), ("waiting", 20))
            self.link.online = False
            self.assertEqual(self.lookup()["status"], "offline")
            self.link.online = True
            path.return_value = True
            self.assertEqual(self.lookup(), dict(address=peer, status="known", remaining_seconds=20,
                                                 request_sent=True, refreshed=False))
            clock.return_value = 129.9
            self.assertEqual((self.lookup()["status"], self.lookup()["remaining_seconds"]), ("known", 1))
            clock.return_value = 130.0
            self.assertIsNone(self.lookup())  # A cached route is not reported after the window.
            self.assertIsNone(self.inbox.lookup)

            # A window that ends without a route says so until the next request.
            path.return_value = False
            self.assertEqual(json.loads(m.request_peer_path(peer))["peer_lookup"]["status"], "waiting")
            clock.return_value = 160.0
            ended = dict(address=peer, status="expired", remaining_seconds=0, request_sent=True, refreshed=False)
            self.assertEqual(self.lookup(), ended)
            path.return_value = True
            clock.return_value = 900.0
            self.assertEqual(self.lookup(), ended)
            self.assertEqual(self.request.call_count, 2)

            # A route already in the cache is reported as found without a request.
            hit = json.loads(m.request_peer_path(peer))["peer_lookup"]
            self.assertEqual(hit, dict(address=peer, status="known", remaining_seconds=30,
                                       request_sent=False, refreshed=False))
            self.assertEqual(self.request.call_count, 2)
            self.drop.assert_not_called()

            # The older lookup keeps its own reply and its own two-second guard.
            clock.return_value = 1000.0
            path.return_value = False
            old = json.loads(m.request_path("34" * 16))
            self.assertEqual(set(old), {"ok", "path_peer", "path_state", "path_until_monotonic"})
            self.assertIn("Wait a moment", json.loads(m.request_peer_path(peer))["error"])
            self.assertEqual(self.view()["path_peer"], "34" * 16)
            self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.inbox.rows, [])

    def routes(self, *, after=0.15, gone=True):
        """A route table whose entry disappears some time after it is dropped, as in pinned RNS."""
        table = {self.address, bytes(16)}

        def drop(dest):
            self.drop(dest)
            if gone:
                threading.Timer(after, table.discard, [dest]).start()
            return True

        self.inbox.rns.drop_path = drop
        return table, patch.object(RNS.Transport, "has_path", lambda dest: dest in table)

    def test_refresh_drops_one_route_then_requests_once(self):
        peer = self.start()
        table, paths = self.routes()
        with paths:
            started = time.monotonic()
            result = json.loads(m.request_peer_path(peer, True))
            self.assertLess(time.monotonic() - started, 2)
            self.assertEqual(set(result), OLD_KEYS | NEW_KEYS)
            self.assertEqual(result["peer_lookup"], dict(address=peer, status="waiting", remaining_seconds=30,
                                                         request_sent=True, refreshed=True))
            self.drop.assert_called_once_with(self.address)
            self.request.assert_called_once_with(self.address)
            self.assertEqual(table, {bytes(16)})  # The other route was never touched.
            table.add(self.address)  # A newly learned route.
            self.assertEqual(self.lookup()["status"], "known")
            self.assertTrue(self.lookup()["refreshed"])
        self.assertEqual(self.inbox.rows, [])
        self.inbox.router.handle_outbound.assert_not_called()
        self.inbox.router.announce.assert_not_called()

    def test_refresh_without_a_cached_route_only_requests(self):
        peer = self.start()
        with patch.object(RNS.Transport, "has_path", return_value=False):
            result = json.loads(m.request_peer_path(peer, True))["peer_lookup"]
        self.assertEqual((result["status"], result["request_sent"], result["refreshed"]), ("waiting", True, True))
        self.drop.assert_not_called()
        self.request.assert_called_once_with(self.address)

    def test_refresh_that_cannot_be_established_sends_nothing(self):
        peer = self.start()
        table, paths = self.routes(gone=False)
        with paths:
            result = json.loads(m.request_peer_path(peer, True))
            blocked = dict(address=peer, status="blocked", remaining_seconds=0, request_sent=False, refreshed=False)
            self.assertEqual((result["ok"], result["peer_lookup"]), (True, blocked))
            self.assertEqual(self.lookup(), blocked)
            self.drop.assert_called_once_with(self.address)
            self.request.assert_not_called()
            self.inbox.lookup["start"] -= 60
            self.assertEqual(self.lookup(), blocked)  # A cached route never turns this into success.
            self.assertEqual(table, {self.address, bytes(16)})  # Nothing was deleted by Messenger.

    def test_refresh_rechecks_after_waiting(self):
        peer = self.start()

        def after_drop(change):
            table, paths = self.routes()
            drop = self.inbox.rns.drop_path
            self.inbox.rns.drop_path = lambda dest: (change(), drop(dest))
            with paths:
                result = json.loads(m.request_peer_path(peer, True))
            self.assertNotIn(self.address, table)
            self.assertEqual(self.drop.call_count, 1)
            self.drop.reset_mock()
            self.request.assert_not_called()
            self.assertIsNone(self.inbox.lookup)
            self.assertEqual((result["ok"], set(result)), (False, {"ok", "error"}))
            self.assertTrue(result["error"].startswith("Old route dropped. No request sent."))
            return result["error"]

        self.assertIn("still queued", after_drop(lambda: self.inbox.add("a" * 64, self.address, "wait", True)))
        self.inbox.rows.clear()
        waiting = NS(destination_hash=self.address)
        self.assertIn("still pending", after_drop(lambda: self.inbox.router.pending_outbound.append(waiting)))
        self.inbox.router.pending_outbound.clear()
        self.assertIn("offline", after_drop(lambda: setattr(self.link, "online", False)))
        self.link.online = True
        with patch.object(m, "_session", None):
            # Checked before the drop, so nothing at all happens without a session.
            self.assertFalse(json.loads(m.request_peer_path(peer, True))["ok"])
        self.drop.assert_not_called()

        # A route that returns as soon as the old one has gone needs no request.
        self.routes(gone=False)
        seen = iter([True, True, False])
        with patch.object(RNS.Transport, "has_path", lambda dest: next(seen, True)):
            result = json.loads(m.request_peer_path(peer, True))["peer_lookup"]
        self.assertEqual((result["status"], result["request_sent"], result["refreshed"]), ("known", False, True))
        self.drop.assert_called_once_with(self.address)
        self.request.assert_not_called()

    def test_stop_after_immediate_drop_never_requests_a_path(self):
        peer = self.start()
        table = {self.address, bytes(16)}

        def drop(dest):
            self.drop(dest)
            table.remove(dest)
            # Stop is signalled before the first loop condition, so the loop
            # does not get a chance to observe closing.wait().
            self.inbox.closing.set()
            return True

        self.inbox.rns.drop_path = drop
        with patch.object(RNS.Transport, "has_path", lambda dest: dest in table):
            result = json.loads(m.request_peer_path(peer, True))
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"].startswith("Old route dropped. No request sent."))
        self.assertIn("closing", result["error"])
        self.drop.assert_called_once_with(self.address)
        self.request.assert_not_called()
        self.assertEqual(table, {bytes(16)})
        self.assertIsNone(self.inbox.lookup)
        self.assertEqual(self.inbox.rows, [])

    def test_stop_during_final_drain_prevents_the_drop_or_request(self):
        peer = self.start()
        drained = self.inbox._require_drained

        def stop_after_drain(dest):
            drained(dest)
            self.inbox.closing.set()

        # The same cancellation boundary guards dropping a cached route and
        # requesting a missing one. Neither may start after the drain saw Stop.
        for cached in (False, True):
            with self.subTest(cached=cached):
                self.inbox.closing.clear()
                self.inbox.lookup = None
                self.drop.reset_mock()
                self.request.reset_mock()
                with patch.object(RNS.Transport, "has_path", return_value=cached), \
                        patch.object(self.inbox, "_require_drained", side_effect=stop_after_drain):
                    result = json.loads(m.request_peer_path(peer, True))
                self.assertFalse(result["ok"])
                self.assertIn("closing", result["error"])
                self.drop.assert_not_called()
                self.request.assert_not_called()
                self.assertIsNone(self.inbox.lookup)
                self.assertEqual(self.inbox.rows, [])

    def test_stop_ends_a_waiting_refresh_at_once(self):
        peer = self.start()
        table, paths = self.routes(gone=False)
        answer = []
        with paths, patch.object(m, "PEER_DROP_SECONDS", 30), \
                patch.object(self.inbox.router, "exit_handler", create=True), \
                patch.object(RNS.Reticulum, "exit_handler"):
            worker = threading.Thread(target=lambda: answer.append(json.loads(m.request_peer_path(peer, True))))
            worker.start()
            while not self.drop.called:
                time.sleep(0.01)
            started = time.monotonic()
            self.assertTrue(json.loads(m.shutdown())["ok"])
            worker.join(5)
            self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(answer, [dict(ok=False, error="Session is closing. No route request sent.")])
        self.request.assert_not_called()
        self.assertIsNone(self.inbox.lookup)

    def test_send_is_unchanged_and_never_follows_from_a_peer_or_a_route(self):
        peer = self.start()
        self.on()
        self.air(self.peer)
        with patch.object(RNS.Transport, "has_path", return_value=False):
            self.assertTrue(json.loads(m.request_peer_path(peer))["ok"])
        self.request.reset_mock()
        dispatch = self.inbox.router.handle_outbound
        dispatch.assert_not_called()
        self.assertEqual(self.inbox.rows, [])
        sent = json.loads(m.send(peer, "one"))
        self.assertEqual(set(sent), OLD_KEYS | NEW_KEYS)
        self.assertEqual([(row["peer"], row["text"], row["state"]) for row in sent["messages"]],
                         [(peer, "one", "queued")])
        self.assertEqual(dispatch.call_count, 1)
        self.assertFalse(json.loads(m.request_peer_path(peer, True))["ok"])  # Queued: no lookup, no second copy.
        self.assertEqual(json.loads(m.send(peer, "one"))["error"], "This message is still queued. Wait for its status.")
        dispatch.side_effect = RuntimeError("private")
        unsure = json.loads(m.send(peer, "two"))
        self.assertEqual(set(unsure), OLD_KEYS | NEW_KEYS | {"warning"})
        self.assertEqual(unsure["messages"][-1]["state"], "unconfirmed")
        self.assertIn("Delivery unconfirmed", json.loads(m.send(peer, "two"))["error"])
        self.assertEqual(dispatch.call_count, 2)
        self.assertEqual(len({row["id"] for row in self.inbox.rows}), 2)
        self.request.assert_not_called()
        self.drop.assert_not_called()
        self.inbox.router.announce.assert_not_called()


if __name__ == "__main__":
    unittest.main()
