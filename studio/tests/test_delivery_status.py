"""Exercise sender JSON with an in-memory Link, synthetic fixes and a virtual clock."""
from contextlib import nullcontext
import json
import sys
from types import SimpleNamespace

import pytest

from test_gps_share import FIX, SEND, USB, gps


@pytest.mark.parametrize("stage,nth,error,unconfirmed,verified", [
    ("challenge", 1, "stopped", None, 0),
    ("usb", 1, "no_fix", None, 0),
    ("refused", 1, "request", True, 0),
    ("raises", 1, "transport", True, 0),
    ("interrupt", 1, "stopped", True, 0),
    ("silent", 1, "no_ack", True, 0),
    ("failed_receipt", 1, "no_ack", True, 0),
    ("poll_crossed_deadline", 2, "no_ack", True, 1),
    ("offline", 1, "offline", True, 0),
    ("bad_ack", 1, "bad_ack", True, 0),
    ("cleanup", 1, "transport", False, 1),
    ("cleanup_after_bad_ack", 2, "transport", True, 1),
    ("interrupt", 2, "stopped", True, 1),
    ("challenge", 2, "stopped", False, 1),
    ("usb", 2, "no_fix", False, 1),
    ("success", 1, None, None, 1),
    ("success", 2, None, None, 2),
])
def test_delivery(monkeypatch, tmp_path, capsys, stage, nth, error, unconfirmed, verified):
    identity = tmp_path / "sender"
    identity.write_bytes(b"x" * 64)
    argv = ["gps_share.py", *SEND, *USB, "--timeout", "3"]
    argv[argv.index("--identity") + 1] = str(identity)
    if nth == 2:
        argv += ["--count", "2", "--interval-seconds", "1"]
    interface = SimpleNamespace(online=True)
    seen = {"usb": 0, gps.CHALLENGE: 0, gps.PATH: 0}
    now = 1.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    def hit(name, key):
        return stage == name and seen[key] == nth

    def read_usb(*_):
        seen["usb"] += 1
        if hit("usb", "usb"):
            raise gps.Refused("no_fix")
        return FIX[:-1] + bytes([10 + seen["usb"]]), gps.now_ms(), now

    class Identity:
        def __init__(self, create_keys=False):
            pass

        @classmethod
        def from_bytes(cls, raw):
            return cls()

        def load_public_key(self, public):
            return True

    class Destination:
        OUT, SINGLE = 1, 2

        def __init__(self, *args):
            pass

    class Link:
        ACTIVE = status = 1

        def __init__(self, destination):
            pass

        def identify(self, identity):
            pass

        def teardown(self):
            if stage in ("cleanup", "cleanup_after_bad_ack"):
                raise OSError("private")

        def request(self, path, data, **_):
            seen[path] += 1
            if path == gps.CHALLENGE:
                if hit("challenge", path):
                    raise KeyboardInterrupt
                return SimpleNamespace(get_response=lambda: b"READY" + data)
            if hit("refused", path):
                return False
            if hit("raises", path):
                raise OSError("private")
            reply = gps.ACK + data[:gps.NONCE_LEN] + data[-32:]
            if hit("bad_ack", path) or hit("cleanup_after_bad_ack", path):
                reply = reply[:-1]
            if hit("silent", path) or hit("offline", path) or hit("failed_receipt", path):
                reply = None
            if hit("offline", path):
                interface.online = False

            def poll():
                if hit("interrupt", path):
                    raise KeyboardInterrupt
                if hit("poll_crossed_deadline", path):
                    sleep(2)  # The second fix returned at the three-second deadline.
                return reply
            return SimpleNamespace(get_response=poll, FAILED="failed",
                                   get_status=lambda: "failed" if hit("failed_receipt", path) else "sent")

    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setitem(sys.modules, "RNS", SimpleNamespace(Identity=Identity, Destination=Destination, Link=Link))
    monkeypatch.setattr(gps, "selected_config", lambda *_: b"")
    monkeypatch.setattr(gps, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep,
                                                    time_ns=lambda: int(now * 1_000_000_000)))
    monkeypatch.setattr(gps, "transport", lambda config: nullcontext(interface))
    monkeypatch.setattr(gps, "read_usb", read_usb)
    assert gps.main() == int(error is not None)
    out, err = capsys.readouterr()
    if error:
        expected = dict(ok=False, error=error)
        if unconfirmed is not None:
            expected.update(delivery_unconfirmed=unconfirmed, verified_count=verified)
    else:
        expected = dict(ok=True, mode="send", authenticated=True, bytes=32, ack_verified=True,
                        elapsed_ms=(nth - 1) * 1000)
        if nth > 1:
            expected["verified_count"] = nth
    assert not err and json.loads(out) == expected
    assert seen[gps.PATH] == verified + bool(unconfirmed)  # No replay.
    if stage == "failed_receipt":
        assert now == 1.0  # A terminal failure must not consume the remaining budget.
