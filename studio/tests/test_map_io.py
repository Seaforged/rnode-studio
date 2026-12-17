"""Synthetic Studio map handoff under reader/writer contention, without radios."""
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gps_share as gps
import serve


PEER = b"x" * 16
FRAME = gps.FRAME.pack(b"GPS", 1, 7, 0, 1, 0, 25, 10000, -20000, 0, 0, 0, 1)
NAME = PEER.hex() + ".json"


def test_private_read_uses_one_metadata_check_and_skips_nonfiles(tmp_path, monkeypatch):
    record = tmp_path / NAME
    assert serve.read_private(record, 128) is None
    assert serve.read_private(tmp_path, 128) is None
    record.write_bytes(b'{"ok":true}')
    stat_calls = []
    original = Path.stat

    def observe(path, **kwargs):
        stat_calls.append((path, kwargs.get('follow_symlinks', True)))
        return original(path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, 'stat', observe)
        assert serve.read_private(record, 128) == {'ok': True}
    assert stat_calls == [(record, False)]


def busy(code=5):
    exc = PermissionError("reader")
    exc.winerror = code
    return exc


@pytest.fixture
def clock(monkeypatch):
    tick = SimpleNamespace(t=1., sleeps=[])

    def sleep(delay):
        tick.sleeps.append(delay)
        tick.t += delay

    monkeypatch.setattr(gps, "time", SimpleNamespace(monotonic=lambda: tick.t, sleep=sleep))
    monkeypatch.setattr(gps, "now_ms", lambda: int(tick.t * 1000))
    return tick


def test_replacement_pressure_is_bounded_and_does_not_ack_dropped_samples(tmp_path, monkeypatch, clock):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, 1000, 25)
        before = (tmp_path / NAME).read_bytes()

        def locked(*args):
            raise busy()

        with monkeypatch.context() as patch:
            patch.setattr(gps.os, "replace", locked)
            with pytest.raises(gps.Refused, match="map_busy"):
                session.publish(PEER, FRAME, 1100, 25)
            assert 0 < sum(clock.sleeps) <= .0601
            assert session.latest[PEER] == 975 and (tmp_path / NAME).read_bytes() == before
            assert not list(tmp_path.glob(".pending-*"))
            clock.t += 2
            with pytest.raises(OSError):
                session.publish(PEER, FRAME, 3400, 25)
        session.publish(PEER, FRAME, 3500, 25)
        assert not session.write_blocked and session.latest[PEER] == 3475


def test_replacement_cannot_refresh_expiring_fix_or_hide_disk_failure(tmp_path, monkeypatch, clock):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        errors = [busy(32), OSError("disk full")]

        def fail(*args):
            raise errors.pop(0)

        monkeypatch.setattr(gps.os, "replace", fail)
        with pytest.raises(gps.Refused, match="stale"):
            session.publish(PEER, FRAME, 6000, 4998)
        with pytest.raises(OSError, match="disk full"):
            session.publish(PEER, FRAME, 6001, 25)
        assert not clock.sleeps and not session.active and not list(tmp_path.glob(".pending-*"))


def test_expiry_defers_without_blocking_other_peers(tmp_path, monkeypatch, clock):
    other = b"y" * 16
    with gps.MapSession(tmp_path, [PEER, other]).open() as session:
        for peer in (PEER, other):
            session.publish(peer, FRAME, 1000, 25)
        clock.t += 5
        unlink = Path.unlink

        def held(path, *args, **kwargs):
            if path.name == NAME:
                raise busy(32)
            return unlink(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "unlink", held)
            session.expire()
            assert not clock.sleeps and list(session.active) == [PEER]
            assert (tmp_path / NAME).exists() and not serve.map_snapshot(tmp_path)["positions"]
            clock.t += 2
            with pytest.raises(gps.Refused, match="map_io"):
                session.expire()
        session.expire()
        assert not session.active and not (tmp_path / NAME).exists()


@pytest.mark.parametrize("permanent", [False, True])
def test_cleanup_retries_as_a_group_and_reports_leftovers(tmp_path, monkeypatch, clock, permanent):
    unlink = Path.unlink
    attempts = {}

    def held(path, *args, **kwargs):
        if path.suffix == ".json":
            attempts[path] = attempts.get(path, 0) + 1
            if path.name == NAME and permanent:
                raise OSError("read-only")
            if attempts[path] <= 2:
                raise busy(32)
        return unlink(path, *args, **kwargs)

    def run():
        peers = [bytes([n]) * 16 for n in range(1, gps.MAX_PEERS)] + [PEER]
        with gps.MapSession(tmp_path, peers).open() as session:
            for peer in peers:
                session.publish(peer, FRAME, 1000, 25)
            monkeypatch.setattr(Path, "unlink", held)

    if permanent:
        with pytest.raises(gps.Refused, match="map_io"):
            run()
    else:
        run()
    assert len(clock.sleeps) == 2
    if permanent:
        assert set(tmp_path.iterdir()) == {tmp_path / NAME, tmp_path / ".gps-session"}
        # The failed cleanup retains its lease metadata for a later explicit recovery.
        monkeypatch.setattr(Path, "unlink", unlink)
        gps.MapSession.recover(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing semantics")
def test_real_studio_reader_overlaps_windows_replace(tmp_path, monkeypatch):
    """Pause the deployed read_private inside its actual open, force a real failed replace."""
    opened, release = threading.Event(), threading.Event()
    original_open, replace = Path.open, os.replace
    errors, snapshots = [], []

    def hold_one(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path.name == NAME and threading.current_thread() is reader:
            opened.set()
            if not release.wait(3):
                stream.close()
                raise AssertionError("writer never ran")
        return stream

    def replace_while_reading(*args):
        try:
            return replace(*args)
        except OSError as exc:
            errors.append(exc.winerror)
            release.set()
            reader.join(3)
            raise

    with gps.MapSession(tmp_path, [PEER]).open() as session:
        old = gps.now_ms() - 100
        session.publish(PEER, FRAME, old, 25)
        reader = threading.Thread(target=lambda: snapshots.append(serve.map_snapshot(tmp_path)))
        monkeypatch.setattr(Path, "open", hold_one)
        monkeypatch.setattr(gps.os, "replace", replace_while_reading)
        reader.start()
        try:
            assert opened.wait(3)
            session.publish(PEER, FRAME, old + 100, 25)
        finally:
            release.set()
            reader.join(3)
        assert not reader.is_alive() and errors and set(errors) <= {5, 32, 33}
        assert snapshots[0]["positions"][0]["fix_ms"] == old - 25
        assert serve.map_snapshot(tmp_path)["positions"][0]["fix_ms"] == old + 75
        assert json.loads((tmp_path / NAME).read_bytes())["received_ms"] == old + 100
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("blocked", [1, 2, 3, 4, 5])
def test_reader_handles_replace_overlap_without_caching(tmp_path, monkeypatch, blocked):
    # Windows can report EACCES from open() while the writer is replacing
    # a record, even though stat succeeded and the next open will work.
    other = b"y" * 16
    calls = []
    original = Path.open

    def overlap(path, *args, **kwargs):
        if path.name == NAME:
            calls.append(path)
            if len(calls) <= blocked:
                raise PermissionError(13, "busy")
        return original(path, *args, **kwargs)

    with gps.MapSession(tmp_path, [PEER, other]).open() as session:
        received = gps.now_ms()
        for peer in (PEER, other):
            session.publish(peer, FRAME, received, 25)
        assert len(serve.map_snapshot(tmp_path)["positions"]) == 2
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", overlap)
            result = serve.map_snapshot(tmp_path)
        expected = [other] if blocked == 5 else [PEER, other]
        assert [row["peer"] for row in result["positions"]] == [p.hex() for p in expected]
        assert len(calls) == min(5, blocked + 1)


def test_transient_reader_delay_never_revives_expired_position(tmp_path, monkeypatch):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, 1000, 25)
        original = Path.open
        clock = SimpleNamespace(ms=5974)
        opens = []

        def overlap(path, *args, **kwargs):
            if path.name == NAME:
                opens.append(path)
                if clock.ms == 5974:
                    clock.ms += 1
                    raise PermissionError(13, "busy")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", overlap)
        monkeypatch.setattr(serve, "time", SimpleNamespace(
            time_ns=lambda: clock.ms * 1_000_000, sleep=lambda _: None))
        assert not serve.map_snapshot(tmp_path)["positions"]
        assert clock.ms == 5975 and len(opens) == 2


def test_snapshot_uses_time_after_reading_all_positions(tmp_path, monkeypatch):
    """A replacement during a slow read can be newer than the start of the request."""
    clock = SimpleNamespace(ms=5900)
    a, b, c = (bytes([n]).hex() * 16 for n in (1, 2, 3))
    snapshots = {
        "roster.json": {"peers": [a, b, c]},
        a + ".json": dict(peer=a, lat=0, lon=0, fix_ms=1000, received_ms=1025),
        b + ".json": dict(peer=b, lat=1, lon=2, fix_ms=6075, received_ms=6100),
        c + ".json": dict(peer=c, lat=3, lon=4, fix_ms=6175, received_ms=6200),
    }

    def read(path, limit):
        if path.name == b + ".json":
            clock.ms = 6100
        if path.name == c + ".json":
            clock.ms = 6150
        return snapshots[path.name]

    monkeypatch.setattr(serve, "read_private", read)
    monkeypatch.setattr(serve, "time", SimpleNamespace(time_ns=lambda: clock.ms * 1_000_000))
    assert serve.map_snapshot(tmp_path)["positions"] == [
        dict(peer=b, lat=1, lon=2, fix_ms=6075, age=75)
    ]


def test_large_map_overlaps_bounded_reads_and_uses_one_final_cutoff(tmp_path, monkeypatch):
    peers = [f"{i:032x}" for i in range(64)]
    clock = SimpleNamespace(ms=5900)
    active = set()
    workers = set()
    lock = threading.Lock()
    wave = threading.Barrier(8, timeout=6)

    def read(path, limit):
        if path.name == "roster.json":
            return {"peers": peers}
        k = peers.index(path.stem)
        with lock:
            active.add(k)
            workers.add(threading.current_thread())
            assert len(active) <= 8
        try:
            if k < 8:
                wave.wait()
            if k == 4:
                raise FileNotFoundError
            if k == 5:
                return None
            if k == 63:
                clock.ms = 6050
            return dict(peer=path.stem, lat=0, lon=0, fix_ms=1000 if k == 0 else 5800,
                        received_ms=5850)
        finally:
            with lock:
                active.remove(k)

    monkeypatch.setattr(serve, "read_private", read)
    monkeypatch.setattr(serve, "time", SimpleNamespace(time_ns=lambda: clock.ms * 1_000_000))
    with serve.make_server(0, map_dir=tmp_path) as server:
        snapshot = serve.map_snapshot(tmp_path, server.map_readers)
        assert len(workers) == 8 and not active
        assert snapshot["peers"] == peers
        assert [p["peer"] for p in snapshot["positions"]] == peers[1:4] + peers[6:]
        assert {p["age"] for p in snapshot["positions"]} == {250}
    assert all(not thread.is_alive() for thread in workers)


def test_short_bursts_of_replacements_get_more_than_five_chances(tmp_path, monkeypatch, clock):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, 1000, 25)
        replace = os.replace
        attempts = []

        def contended(*args):
            attempts.append(1)
            if len(attempts) <= 10:
                raise busy(32)
            return replace(*args)

        monkeypatch.setattr(gps.os, "replace", contended)
        session.publish(PEER, FRAME, 1200, 25)
        assert len(attempts) == 11 and sum(clock.sleeps) <= .0601
        assert json.loads((tmp_path / NAME).read_bytes())["fix_ms"] == 1175


def test_completed_replace_at_deadline_cannot_renew_or_ack_fix(tmp_path, monkeypatch, clock):
    replace = os.replace

    def delayed(*args):
        clock.t += .125
        replace(*args)

    with gps.MapSession(tmp_path, [PEER]).open() as session:
        monkeypatch.setattr(gps.os, "replace", delayed)
        with pytest.raises(gps.Refused, match="stale"):
            session.publish(PEER, FRAME, 6000, 4875)
        assert session.latest[PEER] == 1125
        session.expire()
        assert not (tmp_path / NAME).exists()


@pytest.mark.parametrize("failure", ["stale", "wall_back", "timeout", "busy"])
def test_receiver_withholds_ack_when_publication_loses_freshness(monkeypatch, failure, clock):
    rns = pytest.importorskip("RNS")
    nonce = b"a"*gps.NONCE_LEN
    wall = SimpleNamespace(ms=10000)
    monkeypatch.setattr(gps, "now_ms", lambda: wall.ms)

    class Publisher:
        def publish(self, peer, frame, received, age):
            assert age == 375
            if failure == "stale":
                wall.ms += 4625
            elif failure == "wall_back":
                wall.ms -= 1
            elif failure == "timeout":
                clock.t += 1
            else:
                raise gps.MapSession.Busy("map_busy")

        def expire(self):
            pytest.fail("handler should complete before the sweep")

    class Destination:
        IN, SINGLE, ALLOW_LIST = 1, 2, 3

        def __init__(self, *args):
            pass

        def set_max_request_size(self, n):
            pass

        def set_link_established_callback(self, callback):
            pass

        def register_request_handler(self, path, handle, **kwargs):
            if path == gps.PATH:
                monkeypatch.setattr(gps, "report", lambda **info: submit(handle))

    def submit(handle):
        args = (None, b"link", SimpleNamespace(hash=PEER), None)
        assert handle(gps.CHALLENGE, nonce, *args) == b"READY" + nonce
        assert handle(gps.PATH, nonce + (9900).to_bytes(8, "big") + FRAME, *args) is None
        clock.t += 1

    monkeypatch.setattr(rns, "Destination", Destination)
    with pytest.raises(gps.Refused, match="receiver_timeout"):
        gps.receiver(None, PEER, SimpleNamespace(online=True), 1, False, Publisher())
