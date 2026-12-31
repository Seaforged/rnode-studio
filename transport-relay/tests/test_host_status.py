"""Host telemetry freshness and truthful labels; synthetic state, no devices."""
import contextlib
import io
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_relay import Workspace, relay


class HostStatus(unittest.TestCase):
    def setUp(self):
        self.space = Workspace()
        self.addCleanup(self.space.close)
        self.profile, _ = self.space.profile("relay")
        self.identity = SimpleNamespace(hash=bytes(16))

    def shown(self, record, now=100):
        out = io.StringIO()
        with mock.patch.object(relay, "_checked", return_value=self.identity), \
                mock.patch.object(relay, "_lock", return_value=None), \
                mock.patch.object(relay, "_reported", return_value=record), \
                mock.patch.object(relay.time, "monotonic", return_value=now), \
                contextlib.redirect_stdout(out):
            self.assertEqual(relay.status(self.profile), 0)
        return out.getvalue()

    def row(self, **changes):
        row = dict(state="running", ends=2000000000, interface="Local hub", port=4242,
                   clients=1, rx=2, tx=3, radio_present=True, radio_online=True,
                   listener_online=True, sample_monotonic=99, paths_total=3,
                   paths_sampled=3, paths_expired=1, paths_online_interface=1,
                   paths_unavailable_interface=1, paths_unknown=0, paths_truncated=False,
                   links_total=1, sample_complete=True)
        row.update(changes)
        return row

    def test_fresh_sample_does_not_promote_cached_paths_to_reachability(self):
        shown = self.shown(self.row())
        self.assertIn("Status sample age: 1.0 s", shown)
        self.assertIn("Cached path entries: 3", shown)
        self.assertIn("expired or marked: 1", shown)
        self.assertIn("Link-table entries: 1", shown)
        self.assertIn("not proof of reachability", shown)
        self.assertNotIn("Destinations with a known path", shown)
        self.assertNotIn("Links being carried", shown)

    def test_stale_or_clock_invalid_sample_cannot_claim_current_online_state(self):
        for stamp in (0, 101, float("nan"), float("inf"), "99", None):
            with self.subTest(stamp=stamp):
                shown = self.shown(self.row(sample_monotonic=stamp))
                self.assertIn("stale or unavailable", shown)
                self.assertNotIn("Relay: running", shown)
                self.assertNotIn("interface at sample: online", shown)
        old = self.row()
        del old["sample_monotonic"]
        self.assertIn("stale or unavailable", self.shown(old))

    def test_present_radio_is_not_promoted_when_offline_or_unknown(self):
        for value, label in ((False, "offline"), (None, "unknown")):
            with self.subTest(value=value):
                shown = self.shown(self.row(radio_online=value, sample_complete=False,
                                           paths_total=None, links_total=None))
                self.assertIn("Guarded USB RNode interface at sample: " + label, shown)
                self.assertIn("Cached path entries: unavailable", shown)
                self.assertIn("Topology sample complete: no", shown)

    def test_radio_only_record_keeps_its_distinctions_and_never_shows_a_listener(self):
        alone = dict(interface="Radio", port=None, clients=0, listener_online=None)
        for changes, expected in ((dict(), "interface at sample: online"),
                                  (dict(radio_online=False), "interface at sample: offline"),
                                  (dict(radio_online=None, sample_complete=False), "interface at sample: unknown"),
                                  (dict(sample_monotonic=0), "stale or unavailable")):
            with self.subTest(changes=changes):
                shown = self.shown(self.row(**alone, **changes))
                self.assertIn(expected, shown)
                current = "sample_monotonic" not in changes
                self.assertEqual("Interface: guarded USB RNode; no local TCP listener" in shown, current)
                self.assertEqual("Programs connected now: 0" in shown, current)
                self.assertEqual("Topology sample complete: yes" in shown, current and "sample_complete" not in changes)
                self.assertNotIn("TCP", shown.replace("no local TCP listener", ""))

    def test_unchanged_counters_get_a_new_heartbeat_and_atomic_record(self):
        found = dict(name="Local hub", port=4242)
        record = relay._Record(self.profile, found, 2000000000)
        server = SimpleNamespace(spawned_interfaces=[], online=True, detached=False, rxb=0, txb=0)
        transport = SimpleNamespace(path_table={}, link_table={}, path_table_lock=threading.Lock(),
                                    link_table_lock=threading.Lock(), interfaces_lock=threading.Lock(), interfaces=[server])
        with mock.patch.object(relay.RNS, "Transport", transport), \
                mock.patch.object(relay.time, "monotonic", return_value=100):
            record.tick(server)
        first = json.loads((self.profile / "status").read_bytes())
        with mock.patch.object(relay.RNS, "Transport", transport), \
                mock.patch.object(relay.time, "monotonic", return_value=103):
            record.tick(server)
        second = json.loads((self.profile / "status").read_bytes())
        self.assertEqual(first["sample_monotonic"], 100)
        self.assertEqual(second["sample_monotonic"], 103)
        self.assertEqual(first["rx"], second["rx"])
        self.assertFalse((self.profile / "status.new").exists())
        self.assertFalse(second["radio_present"])
        self.assertTrue(second["listener_online"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
