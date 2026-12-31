"""Read-only status boundaries on synthetic objects; no RNS runtime or devices."""
import importlib.util
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import topology_status as topology


def transport(faces=(), paths=None, links=None):
    return SimpleNamespace(interfaces=list(faces), interfaces_lock=threading.Lock(),
                           path_table={} if paths is None else paths, path_table_lock=threading.Lock(),
                           link_table={} if links is None else links, link_table_lock=threading.Lock())


def entry(face, *, timestamp=900, expires=1100, hops=1):
    return [timestamp, b"next hop stays private", hops, expires, [b"private random blob"], face, b"packet", 1]


class TopologyStatus(unittest.TestCase):
    def sample(self, instance, **kwargs):
        with mock.patch.object(topology.time, "time", return_value=1000):
            return topology.snapshot(instance, now=50, **kwargs)

    def test_import_needs_no_rns_and_samples_nothing(self):
        spec = importlib.util.spec_from_file_location("_unstarted_topology", HERE.parent / "topology_status.py")
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"RNS": None}), \
                mock.patch.object(topology.time, "time", side_effect=AssertionError("clock at import")), \
                mock.patch.object(topology.time, "monotonic", side_effect=AssertionError("clock at import")):
            spec.loader.exec_module(module)
        self.assertEqual(module.MAX_SAMPLE, 512)

    def test_cache_categories_are_not_reachability_and_nothing_is_changed(self):
        online, offline, detached, removed = (SimpleNamespace(online=True), SimpleNamespace(online=False),
                                              SimpleNamespace(online=True, detached=True), object())
        paths = {b"online": entry(online), b"offline": entry(offline), b"removed": entry(removed),
                 b"expired": entry(online, expires=1000), b"marked": entry(online, timestamp=0),
                 b"local": entry(online, expires=1, hops=0), b"detached": entry(detached)}
        instance = transport([online, offline, detached], paths, {b"link": ["not treated as active"]})
        original = {key: list(row) for key, row in paths.items()}
        rows = self.sample(instance)
        self.assertEqual((rows["paths_total"], rows["paths_sampled"], rows["paths_online_interface"],
                          rows["paths_unavailable_interface"], rows["paths_expired"], rows["paths_unknown"]),
                         (7, 7, 2, 3, 2, 0))
        self.assertEqual(rows["links_total"], 1)
        self.assertTrue(rows["sample_complete"])
        self.assertIsNone(rows["radio_online"])
        self.assertIsNone(rows["listener_online"])
        self.assertEqual(paths, original)
        encoded = json.dumps(rows, allow_nan=False)
        for private in ("online", "next hop stays private", "private random blob", "packet"):
            self.assertNotIn('"' + private + '"', encoded)
        self.assertNotIn("reachable", rows)
        self.assertNotIn("delivered", rows)

    def test_radio_lost_detached_and_offline_are_not_presence(self):
        instance = transport()
        radio = SimpleNamespace(online=True, detached=False)
        lost = threading.Event()
        guard = SimpleNamespace(lost=lost)
        for offline, detached, lost_flag, expected in [(False, False, False, True),
                                                      (True, False, False, False),
                                                      (False, True, False, False),
                                                      (False, False, True, False)]:
            radio.online, radio.detached = not offline, detached
            lost.set() if lost_flag else lost.clear()
            row = self.sample(instance, radio=radio, guard=guard, server=SimpleNamespace(online=True))
            self.assertTrue(row["radio_present"])
            self.assertIs(row["radio_online"], expected)
            self.assertTrue(row["listener_online"])
        row = self.sample(instance, radio=SimpleNamespace(online=True), server=SimpleNamespace())
        self.assertIsNone(row["radio_online"])
        self.assertIsNone(row["listener_online"])
        self.assertFalse(row["sample_complete"])
        row = self.sample(instance, radio=SimpleNamespace(online=False), guard=SimpleNamespace())
        self.assertFalse(row["radio_online"])

    def test_radio_without_a_listener_is_complete_once_the_radio_is_classified(self):
        radio, lost = SimpleNamespace(online=True, detached=False), threading.Event()
        for radio_online, complete, guard in ((True, True, SimpleNamespace(lost=lost)),
                                              (False, True, SimpleNamespace(lost=lost)),
                                              (None, False, SimpleNamespace())):
            row = self.sample(transport([radio]), radio=radio, guard=guard)
            self.assertEqual((row["radio_present"], row["radio_online"], row["listener_online"], row["sample_complete"]),
                             (True, radio_online, None, complete))
            lost.set()

    def test_locks_are_separate_nonblocking_and_contention_is_unknown(self):
        held = []
        calls = []
        class CheckedLock:
            def __init__(self, name): self.name = name
            def acquire(self, blocking):
                self_test.assertFalse(blocking)
                self_test.assertFalse(held)
                calls.append(self.name)
                held.append(self.name)
                return True
            def release(self): self_test.assertEqual(held.pop(), self.name)
        self_test = self
        face = SimpleNamespace(online=True)
        instance = transport([face], {b"a": entry(face)})
        for name in ("interfaces_lock", "path_table_lock", "link_table_lock"):
            setattr(instance, name, CheckedLock(name))
        self.assertTrue(self.sample(instance)["sample_complete"])
        self.assertEqual(calls, ["interfaces_lock", "path_table_lock", "link_table_lock"])
        self.assertFalse(held)
        for name in ("interfaces_lock", "path_table_lock", "link_table_lock"):
            contested = transport([face], {b"a": entry(face)})
            lock = getattr(contested, name)
            with lock:
                row = self.sample(contested)
            self.assertFalse(row["sample_complete"])
            if name == "interfaces_lock": self.assertEqual(row["paths_unknown"], 1)
            if name == "path_table_lock": self.assertIsNone(row["paths_total"])
            if name == "link_table_lock": self.assertIsNone(row["links_total"])
            self.assertTrue(lock.acquire(False))
            lock.release()

    def test_malformed_rows_and_tables_are_unknown_not_empty_success(self):
        face = SimpleNamespace(online="yes")
        bad_rows = [None, [0], entry(face, timestamp=float("nan")), entry(face, expires="1100"), entry(face, hops=True)]
        instance = transport([face], {n: value for n, value in enumerate(bad_rows)})
        row = self.sample(instance)
        self.assertEqual((row["paths_sampled"], row["paths_unknown"]), (5, 5))
        self.assertFalse(row["sample_complete"])
        instance.path_table = []
        instance.link_table = []
        row = self.sample(instance)
        self.assertIsNone(row["paths_total"])
        self.assertIsNone(row["links_total"])
        self.assertFalse(row["sample_complete"])

    def test_sampling_has_a_visible_cap_and_preserves_the_tables(self):
        face = SimpleNamespace(online=True)
        instance = transport([face], {n: entry(face) for n in range(513)})
        before = {key: tuple(value) for key, value in instance.path_table.items()}
        row = self.sample(instance)
        self.assertEqual((row["paths_total"], row["paths_sampled"], row["paths_online_interface"]), (513, 512, 512))
        self.assertTrue(row["paths_truncated"])
        self.assertFalse(row["sample_complete"])
        self.assertEqual({key: tuple(value) for key, value in instance.path_table.items()}, before)

    def test_freshness_rejects_stale_future_nonfinite_and_missing_samples(self):
        self.assertTrue(topology.fresh({"sample_monotonic": 90.0}, now=100, max_age=10))
        self.assertFalse(topology.fresh({"sample_monotonic": 89.99}, now=100))
        self.assertFalse(topology.fresh({"sample_monotonic": 101.0}, now=100))
        for bad in (None, True, "100", float("nan"), float("inf"), float("-inf")):
            self.assertFalse(topology.fresh({"sample_monotonic": bad}, now=100))
            if bad is not None:
                self.assertFalse(topology.fresh({"sample_monotonic": 100.0}, now=bad))
        for record in ({}, None, []): self.assertFalse(topology.fresh(record, now=100))
        for maximum in (-1, float("inf"), True):
            self.assertFalse(topology.fresh({"sample_monotonic": 100.0}, now=100, max_age=maximum))

    def test_unchanged_counts_can_have_a_new_finite_heartbeat(self):
        instance = transport()
        with mock.patch.object(topology.time, "time", return_value=1000):
            first = topology.snapshot(instance, now=50)
            second = topology.snapshot(instance, now=52)
        self.assertNotEqual(first["sample_monotonic"], second["sample_monotonic"])
        first.pop("sample_monotonic"); second.pop("sample_monotonic")
        self.assertEqual(first, second)
        self.assertFalse(topology.fresh({"sample_monotonic": 50.0}, now=61))
        self.assertTrue(topology.fresh({"sample_monotonic": 52.0, "sample_complete": False}, now=61))
        with mock.patch.object(topology.time, "time", return_value=float("nan")):
            invalid = topology.snapshot(instance, now=float("inf"))
        self.assertFalse(invalid["sample_complete"])
        json.dumps(invalid, allow_nan=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
