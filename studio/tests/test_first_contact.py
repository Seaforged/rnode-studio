"""Deterministic time for a cold routed receiver. No instance or network is opened."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gps_share as gps  # noqa: E402


@pytest.mark.parametrize("case,timeout,expected_calls,reason", [
    ("cold", 180, 4, "authenticated_boundary"),
    ("lost", 12, 1, "no_path"),
    ("lost", 21, 1, "no_path"),
    ("lost", 180, 9, "no_path"),
    ("lost", 86400, 9, "no_path"),
    ("offline", 180, 1, "offline"),
    ("learned", 180, 1, "authenticated_boundary"),
    ("slow", 90, 3, "no_path"),
])
def test_route_request_schedule(monkeypatch, case, timeout, expected_calls, reason):
    RNS = pytest.importorskip("RNS")
    receiver = RNS.Identity()
    target = RNS.Destination.hash(receiver, *gps.APP)
    sender = RNS.Identity()
    calls = []
    clock = SimpleNamespace(now=0.0)
    interface = SimpleNamespace(online=True)

    def tick(seconds):
        assert seconds >= 0
        clock.now = round(clock.now + seconds, 7)
        if case == "offline" and clock.now >= 9:
            interface.online = False

    def request(dest):
        assert dest == target and interface.online
        calls.append(clock.now)

    def known(dest):
        assert dest == target
        # A delayed response reached the relay after its first forwarding window.
        # Only another request after 55 s can bring the answer to this client.
        return ((case == "cold" and calls and calls[-1] >= 55) or
                (case == "learned" and clock.now >= 20))

    def link(dest):
        assert dest.hash == target and known(target)
        raise gps.Refused("authenticated_boundary")

    monkeypatch.setattr(gps, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=tick))
    monkeypatch.setattr(RNS.Transport, "request_path", request)
    monkeypatch.setattr(RNS.Transport, "has_path", known)
    monkeypatch.setattr(RNS, "Link", link)
    if case == "slow":
        monkeypatch.setattr(RNS.Transport, "PATH_REQUEST_MI", 35)
    with pytest.raises(gps.Refused, match=reason):
        gps.send_fix(sender, receiver.get_public_key(), interface,
                     lambda *_: pytest.fail("requested GPS before authentication"),
                     timeout, request_path=True)
    assert len(calls) == expected_calls
    assert all(y-x >= RNS.Transport.PATH_REQUEST_MI for x, y in zip(calls, calls[1:]))
    assert all(t < min(timeout, 180) for t in calls)
    assert clock.now <= min(timeout, 180)
    if case == "offline":
        assert clock.now < 10
