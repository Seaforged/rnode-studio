"""Offline receiver stamp checks. No interface, real identity or proof-of-work search."""
import io
import signal
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gps_share as gps  # noqa: E402

RNS = pytest.importorskip("RNS")
STAMPS = RNS.Stamps
STAMP = b"s" * RNS.Identity.STAMPLENGTH
OPTION = "--prepare-stamp-seconds"


@pytest.fixture
def receiver(monkeypatch, tmp_path):
    # Do not create a live Reticulum instance. Stand in for the two side
    # effects of constructing a Destination, registration and storage.
    monkeypatch.setattr(RNS.Reticulum, "storagepath", str(tmp_path))
    monkeypatch.setattr(RNS.Transport, "register_destination", lambda _: None)
    monkeypatch.setattr(RNS.Destination, "announce", lambda *a, **k: pytest.fail("announcement"))
    monkeypatch.setattr(RNS.Reticulum, "__init__", lambda *a, **k: pytest.fail("network"))
    return RNS.Identity()


def args(tmp_path, receiver):
    key = tmp_path / "test-key"
    key.write_bytes(receiver.get_private_key())
    config = tmp_path / "test-config"
    config.write_bytes(gps.local_config())
    return ["gps_share.py", "receive", "--allow-network", "--identity", str(key),
            "--config", str(config), "--interface", "GPS loopback", "--sender", "01"*16]


@pytest.mark.parametrize("values", [["0"], ["-1"], ["1801"], ["1.5"], ["1", OPTION, "2"]])
def test_invalid_or_repeated_budget(receiver, tmp_path, monkeypatch, values):
    monkeypatch.setattr(sys, "argv", [*args(tmp_path, receiver), OPTION, *values])
    with pytest.raises(gps.Refused, match="usage"):
        gps.options()


def test_worker_uses_public_material_and_default_cost(receiver, monkeypatch):
    dest = RNS.Destination(receiver, RNS.Destination.IN, RNS.Destination.SINGLE, *gps.APP)

    def job(cost, work, material, size):
        assert cost == STAMPS.cost_to_fp(25.0)
        assert work == material == dest.stamp_material()
        assert size == RNS.Identity.STAMPLENGTH
        return STAMP, 1

    monkeypatch.setattr(STAMPS, "job_simple", job)
    assert gps.stamp_worker(receiver.get_public_key()) == STAMP
    with pytest.raises(gps.Refused, match="stamp_prepare"):
        gps.stamp_worker(b"")


def test_refuse_version_drift(receiver, monkeypatch):
    monkeypatch.setattr(RNS, "__version__", "future")
    monkeypatch.setattr(gps.subprocess, "Popen", lambda *a, **k: pytest.fail("spawned"))
    with pytest.raises(gps.Refused, match="stamp_prepare"):
        gps.prepare_stamp(receiver, 1)


@pytest.mark.parametrize("interrupt", [False, True])
def test_stop_worker_on_timeout_and_interrupt(receiver, monkeypatch, interrupt):
    # Real process and pipe cleanup. Substitute a sleeper for the CPU worker.
    make_process = subprocess.Popen
    children = []

    def spawn(argv, **options):
        assert argv[-1] == "_prepare_stamp"
        proc = make_process([sys.executable, "-IB", "-c", "import time; time.sleep(30)"], **options)
        children.append(proc)
        if interrupt:
            wait = proc.wait

            def interrupt_once(*args, **kwargs):
                proc.wait = wait
                raise KeyboardInterrupt()

            proc.wait = interrupt_once
        return proc

    monkeypatch.setattr(gps.subprocess, "Popen", spawn)
    with pytest.raises(KeyboardInterrupt if interrupt else gps.Refused,
                       match=None if interrupt else "stamp_timeout"):
        gps.prepare_stamp(receiver, 0.1)
    proc, = children
    assert proc.poll() is not None and proc.stdin.closed and proc.stdout.closed


@pytest.mark.parametrize("case", ["late", "timeout", "corrupt", "worker_error", "low_value",
                                   "store_failed", "load_failed", "ok", "default"])
def test_prepare_then_connect(case, receiver, monkeypatch, tmp_path):
    argv = args(tmp_path, receiver)
    monkeypatch.setattr(sys, "argv", argv if case == "default" else argv + [OPTION, "300"])
    events = []
    clock = [0]
    monkeypatch.setattr(gps, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    class Worker:
        def __init__(self, command, **kwargs):
            events.append("worker")
            assert command == [sys.executable, "-IB", str(Path(gps.__file__).resolve()), "_prepare_stamp"]
            self.stdout, self.stdin = io.BytesIO(), io.BytesIO()
            self.returncode = 1 if case == "worker_error" else 0

        def poll(self):
            return self.returncode

        def wait(self, timeout):
            assert timeout == 300
            assert self.stdin.getvalue() == receiver.get_public_key().hex().encode("ascii")
            if case == "timeout":
                raise subprocess.TimeoutExpired("worker", 300)
            clock[0] += 300 if case == "late" else 1.5
            self.stdout = io.BytesIO(b"invalid" if case == "corrupt" else STAMP.hex().encode("ascii"))
            return self.returncode

    def validate(stamp, cost, work):
        assert stamp == STAMP and work == gps.stamp_material(receiver)
        if not events or events[-1] == "worker":
            assert cost == 25.0
        events.append("checked")
        return case != "low_value"

    @gps.contextlib.contextmanager
    def transport(config):
        events.append("interface")
        yield SimpleNamespace(online=True)

    class Ready(Exception):
        pass

    def report(**fields):
        assert fields.pop("ready_scope") == "local_interface"
        assert fields.pop("mode") == "receive" and fields.pop("ready") is True
        assert fields.pop("port") is None
        assert fields == ({} if case == "default" else {"stamp_prepared": True, "preparation_ms": 1500})
        raise Ready()

    monkeypatch.setattr(gps, "report", report)
    monkeypatch.setattr(gps.subprocess, "Popen", Worker)
    monkeypatch.setattr(gps, "transport", transport)
    monkeypatch.setattr(STAMPS, "stamp_valid", validate)
    monkeypatch.setattr(STAMPS, "stamp_value", lambda *_: 25.0)
    if case == "store_failed":
        monkeypatch.setattr(STAMPS, "store_destination_stamp", lambda *_: False)
    if case == "load_failed":
        monkeypatch.setattr(STAMPS, "store_destination_stamp", lambda *_: True)
    if case in ("default", "ok"):
        with pytest.raises(Ready):
            gps.explicit_peer(gps.options())
        assert events == (["interface"] if case == "default" else
                          ["worker", "checked", "interface", "checked"])
    else:
        with pytest.raises(gps.Refused, match="stamp_timeout" if case in ("late", "timeout")
                           else "stamp_prepare"):
            gps.explicit_peer(gps.options())
        assert ("interface" in events) == (case in ("store_failed", "load_failed"))


@pytest.mark.parametrize("kind", ["used", "file", "missing_parent", "claimed_during_prep"])
def test_map_dir_checked_before_and_after_preparation(kind, receiver, monkeypatch, tmp_path):
    path = tmp_path / "map"
    if kind == "missing_parent":
        path = path / "child"
    if kind == "used":
        path.mkdir()
        (path / "keep").write_text("busy")
    if kind == "file":
        path.write_text("file")
    monkeypatch.setattr(sys, "argv", [*args(tmp_path, receiver), "--map-dir", str(path), OPTION, "10"])
    calls = []

    def prepare(*_):
        calls.append(True)
        assert kind == "claimed_during_prep"
        assert not path.exists()
        path.mkdir()
        (path / "keep").write_text("busy")

    monkeypatch.setattr(gps, "prepare_stamp", prepare)
    with pytest.raises(gps.Refused, match="map_directory"):
        gps.explicit_peer(gps.options())
    assert bool(calls) == (kind == "claimed_during_prep")
    if path.is_dir():
        assert sorted(path.iterdir()) == [path / "keep"]
        assert (path / "keep").read_text() == "busy"


def test_orphan_worker_stops_on_pipe_eof(receiver):
    # Emulate the parent disappearing mid-job, without depending on actual hash speed.
    script = """
import sys, time
sys.path.insert(0, sys.argv.pop(1))
import gps_share
def slow(public):
    print('working', flush=True)
    time.sleep(30)
gps_share.stamp_worker = slow
sys.exit(gps_share.main())
"""
    with subprocess.Popen([sys.executable, "-IB", "-c", script, str(Path(gps.__file__).parent),
                           "_prepare_stamp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        try:
            worker.stdin.write(receiver.get_public_key().hex().encode("ascii"))
            worker.stdin.flush()
            output = []
            thread = threading.Thread(target=lambda: output.append(worker.stdout.readline()), daemon=True)
            thread.start()
            thread.join(4)
            assert output in ([b"working\n"], [b"working\r\n"])
            worker.stdin.close()
            assert worker.wait(timeout=3) != 0
        finally:
            if worker.poll() is None:
                worker.kill()
            worker.wait(timeout=3)


def test_interrupt_unwinds_transport_and_restores_handlers(receiver, monkeypatch, tmp_path):
    old = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    cleaned = []

    def init(self, **kw):
        self.is_standalone_instance = True
        for s in old:
            signal.signal(s, signal.SIG_IGN)

    from RNS.Interfaces.Interface import Interface
    monkeypatch.setattr(RNS.Reticulum, "__init__", init)
    monkeypatch.setattr(RNS.Reticulum, "exit_handler", staticmethod(lambda: cleaned.append(True)))
    monkeypatch.setattr(RNS.Transport, "interfaces", [SimpleNamespace(mode=Interface.MODE_FULL)])
    try:
        with pytest.raises(KeyboardInterrupt), gps.MapSession(tmp_path, [receiver.hash]).open(), \
                gps.transport(gps.local_config()):
            assert all(signal.getsignal(s) == signal.default_int_handler for s in old)
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        assert cleaned == [True] and not list(tmp_path.iterdir())
        assert all(signal.getsignal(s) == handler for s, handler in old.items())
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)
