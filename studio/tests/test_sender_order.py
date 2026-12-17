"""Force a response worker to run before RNS registers a packet receipt."""
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gps_share as gps  # noqa: E402


@pytest.mark.parametrize("path", [gps.CHALLENGE, gps.PATH])
@pytest.mark.parametrize("case", ["unguarded", "valid", "wrong_id", "oversize", "send_error"])
def test_early_response(monkeypatch, path, case):
    rns = pytest.importorskip("RNS")
    if rns.__version__ != "1.6.2":
        pytest.skip("Specific to RNS 1.6.2 receipt ordering")
    nonce, frame = b"n" * gps.NONCE_LEN, b"x" * gps.FRAME.size
    payload, expected = ((nonce, b"READY" + nonce) if path == gps.CHALLENGE else
                         (nonce + bytes(8) + frame, gps.ACK + nonce + frame))
    request_id = b"i" * 16
    entered = threading.Event()
    workers, errors, waits, replies = [], [], [], []

    class RegistrationEvent(threading.Event):
        def wait(self, timeout=None):
            assert timeout is not None and 0 < timeout <= 5
            entered.set()
            released = super().wait(timeout)
            waits.append(released)
            return released

    def dispatch(link):
        try:
            assert not link.pending_requests
            ident = b"w" * 16 if case == "wrong_id" else request_id
            reply = expected + b"!" if case == "oversize" else expected
            link.handle_response(ident, reply, len(reply), len(reply),
                                 update_sizes=True, check_size=True)
        except BaseException as exc:
            errors.append(exc)
        finally:
            entered.set()  # The unguarded control returns without waiting.

    class MemoryPacket:
        DATA, REQUEST = rns.Packet.DATA, rns.Packet.REQUEST

        def __init__(self, link, packed, kind, context):
            assert (kind, context) == (self.DATA, self.REQUEST)
            self.link = link

        def send(self):
            worker = threading.Thread(target=dispatch, args=(self.link,), daemon=True)
            workers.append(worker)
            worker.start()
            # Hold request() in send until the worker reaches the registration
            # gate or completes the unguarded lookup. No schedule-dependent sleep.
            assert entered.wait(3)
            if case == "send_error":
                raise OSError("synthetic send failure")
            return SimpleNamespace(truncated_hash=request_id, callbacks=SimpleNamespace(delivery=None),
                                   set_timeout=lambda _: None, set_timeout_callback=lambda _: None)

    def init(link, destination):
        link.status, link.mdu, link.pending_requests = rns.Link.ACTIVE, rns.Link.MDU, []
        link.link_id = None

    monkeypatch.setattr(gps, "threading", SimpleNamespace(Event=RegistrationEvent, Lock=threading.Lock))
    monkeypatch.setattr(rns.Link, "__init__", init)
    monkeypatch.setattr(rns, "Packet", MemoryPacket)
    monkeypatch.setattr(rns, "Resource", None)
    link = rns.Link(None) if case == "unguarded" else gps._sender_link(rns, None)

    def request():
        return link.request(path, data=payload, timeout=5, max_response_size=len(expected),
                            response_callback=lambda r: replies.append(r.get_response()))

    try:
        if case == "send_error":
            with pytest.raises(OSError, match="synthetic send failure"):
                request()
        else:
            receipt = request()
    finally:
        for worker in workers:
            worker.join(3)
            assert not worker.is_alive()
    assert len(workers) == 1 and not errors
    assert waits == ([] if case == "unguarded" else [True])
    assert replies == ([expected] if case == "valid" else [])
    if case == "send_error":
        assert not link.pending_requests
        return
    assert type(receipt) is rns.RequestReceipt
    assert receipt.get_response() == (expected if case == "valid" else None)
    status = {"valid": receipt.READY, "oversize": receipt.FAILED}.get(case, receipt.SENT)
    assert receipt.get_status() == status
    assert link.pending_requests == ([receipt] if status == receipt.SENT else [])
