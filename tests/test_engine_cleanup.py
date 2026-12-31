"""Exercise the pinned LXMF cleaner with inert links and a synthetic clock."""
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import LXMF
import RNS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import messenger as m


class CleanupTests(unittest.TestCase):
    def setUp(self):
        # No router constructor, job thread, sockets or transport registration.
        cls = m._router_class(LXMF, RNS)
        self.router = r = cls.__new__(cls)
        r.direct_links = {}
        r.validated_peer_links = {}
        r.active_propagation_links = []
        r.outbound_processing_lock = threading.Lock()
        r.outbound_propagation_link = None
        r.propagation_transfer_state = LXMF.LXMRouter.PR_COMPLETE

    def link(self, key, pending=True, idle=0):
        link = NS(link_id=key, status=RNS.Link.PENDING if pending else RNS.Link.ACTIVE,
                  last_data=0 if pending else 1, teardown=Mock())
        link.no_data_for = lambda: idle if link.last_data else 1000000
        self.router.direct_links[key] = link
        return link

    def sweep(self, t):
        with patch.object(m.time, "monotonic", return_value=t):
            self.router.clean_links()

    def test_staggered_pending_peers_do_not_protect_stale_links_or_block_maintenance(self):
        r = self.router
        a = self.link(b"a")
        live = self.link(b"live", False, LXMF.LXMRouter.LINK_MAX_INACTIVITY)
        stale = self.link(b"old", False, LXMF.LXMRouter.LINK_MAX_INACTIVITY + 1)
        r.validated_peer_links = {key: True for key in r.direct_links}
        prop = NS(no_data_for=lambda: LXMF.LXMRouter.P_LINK_MAX_INACTIVITY + 1, teardown=Mock())
        r.active_propagation_links.append(prop)
        r.outbound_propagation_link = NS(status=RNS.Link.CLOSED)
        self.sweep(0)
        stale.teardown.assert_called_once()
        prop.teardown.assert_called_once()
        self.assertEqual(r.active_propagation_links, [])
        self.assertIsNone(r.outbound_propagation_link)
        self.assertEqual(r.propagation_transfer_state, LXMF.LXMRouter.PR_IDLE)
        self.assertEqual(set(r.validated_peer_links), {b"a", b"live"})
        b = self.link(b"b")
        self.sweep(19)
        a.teardown.assert_not_called()
        self.sweep(21)
        self.sweep(38)
        self.assertEqual(set(r.direct_links), {b"b", b"live"})
        a.teardown.assert_called_once()
        self.assertEqual(set(r.validated_peer_links), {b"live"})
        b.teardown.assert_not_called()
        self.sweep(39)
        self.sweep(40)
        live.teardown.assert_not_called()
        b.teardown.assert_called_once()
        self.assertEqual(r.direct_links, {b"live": live})

    def test_replacement_and_transition_to_live(self):
        old = self.link(b"k")
        data = self.link(b"d")
        ready = self.link(b"active")
        self.sweep(0)
        new = self.link(b"k")
        data.last_data = 100
        ready.status, ready.last_data = RNS.Link.ACTIVE, 120
        self.sweep(19)
        self.sweep(20)
        new.teardown.assert_not_called()
        self.sweep(39)
        new.teardown.assert_called_once()
        for link in (old, data, ready):
            link.teardown.assert_not_called()
        self.assertEqual(set(self.router.direct_links), {b"d", b"active"})

    def test_replacement_during_teardown_survives_the_old_pop(self):
        r = self.router
        stale = self.link(b"k", False, 9999)
        entered = threading.Event()
        done = threading.Event()
        replaced = []

        def swap():
            if entered.wait(3):
                with r.outbound_processing_lock:
                    replaced.append(self.link(b"k"))
                done.set()

        def teardown():
            entered.set()
            self.assertTrue(done.wait(3), "teardown must not hold the outbound lock")

        stale.teardown.side_effect = teardown
        other = threading.Thread(target=swap)
        other.start()
        try:
            self.sweep(0)
        finally:
            other.join(4)
        self.assertIs(r.direct_links[b"k"], replaced[0])
        self.sweep(40)
        replaced[0].teardown.assert_not_called()
        self.sweep(60)
        replaced[0].teardown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
