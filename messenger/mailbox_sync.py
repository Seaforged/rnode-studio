"""One user-initiated LXMF collection on a dedicated, pinned link.

Experimental internal API. No scheduler, enrollment, node discovery, forwarding
or automatic fallback from the direct inbox. Call off the UI and RNS threads.
"""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from queue import Empty, Full, Queue
from threading import Event
import time
from typing import Callable, Optional, Tuple

import LXMF
from LXMF.LXMPeer import LXMPeer
import RNS
from RNS.vendor import umsgpack

import messenger
import mailbox_store
from mailbox_receive import receive_item


_MAX_LIST = 64
_MAX_FETCH = 3
_SECONDS = 60
# Caps for accepted list, envelopes and removal response, including framing
# headroom. The underlying transport allocates before invoking our callbacks.
_LIST_BYTES, _BODY_BYTES, _ACK_BYTES = 4096, 28000, 512
_fetch_lock = messenger._operations


def _now():
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


@dataclass(frozen=True, repr=False)
class Continuation:
    """Volatile list position only. This token grants no authority."""
    recipient: bytes
    sender: bytes
    node: bytes
    skipped: Tuple[bytes, ...]


@dataclass(frozen=True)
class FetchResult:
    status: str
    listed: int = 0
    requested: int = 0
    verified: int = 0  # Envelopes with confirmed rows, including exact replays.
    cleanup_attempted: int = 0  # Never evidence that the node deleted a copy.
    next_page: Optional[Continuation] = field(default=None, repr=False)


class _Stop(Exception):
    pass


def _valid_address(value):
    return type(value) is bytes and len(value) == LXMF.LXMessage.DESTINATION_LENGTH


def _matches(identity, aspect, address):
    return (isinstance(identity, RNS.Identity)
            and RNS.Destination.hash(identity, "lxmf", aspect) == address)


def _use(*addresses):
    """Record a confirmed operation's contacts as used, as a direct message does.

    The library soon drops a contact it has only heard. This is its ordinary,
    expiring use, not retention or trust. A shared Reticulum instance answers
    over a socket, so recheck consent afterwards.
    """
    for address in addresses:
        RNS.Identity.recall(address)


def _remaining(deadline):
    remaining = deadline - _now()
    if remaining <= 0:
        raise _Stop("expired")
    return remaining


def _request(link, data, limit, deadline, check, before_cleanup=None, mark_cleanup=None):
    """Return just this request's response, or fail without a retry."""
    # The callback may precede the return from request(). A late callback
    # can only address this private queue, never a new request or the inbox.
    completion = Queue(maxsize=1)

    def finish(receipt, success):
        try:
            completion.put_nowait((receipt, success))
        except Full:
            pass

    # Reserve verified rows during handoff, without holding a history lock
    # across request(), its callbacks, or any wait for a response.
    with before_cleanup() if before_cleanup else nullcontext():
        check()
        remaining = _remaining(deadline)
        if mark_cleanup is not None:
            mark_cleanup()
        pending = link.request(
            LXMPeer.MESSAGE_GET_PATH, data=data, timeout=remaining, max_response_size=limit,
            response_callback=lambda r: finish(r, True),
            failed_callback=lambda r: finish(r, False))
    if not pending:
        raise _Stop("request_failed")
    while True:
        check()
        try:
            receipt, success = completion.get(timeout=.1)
            break
        except Empty:
            continue
    check()
    if (not success or receipt is not pending or receipt.link is not link
            or receipt.status != RNS.RequestReceipt.READY):
        raise _Stop("request_failed")
    response = receipt.get_response()
    if type(response) is not list:
        raise _Stop("invalid_response")
    return response


def _envelopes(response, wanted):
    # The reference node can omit unavailable rows or change the order.
    # Validate batch bounds and duplicate IDs before writing its first item.
    # One unusable item must not prevent independent requested items from being
    # verified. Unusable items never enter the cleanup candidate set.
    wanted = set(wanted)
    if type(response) is not list or len(response) > len(wanted):
        raise _Stop("invalid_response")
    try:
        oversized = len(umsgpack.packb(response)) > _BODY_BYTES
    except Exception:
        raise _Stop("invalid_response") from None
    if oversized:
        raise _Stop("invalid_response")
    seen = set()
    found = {}
    for envelope in response:
        if type(envelope) is not bytes:
            continue
        ident = RNS.Identity.full_hash(envelope)
        if ident in seen:
            raise _Stop("invalid_response")
        seen.add(ident)
        if ident not in wanted or not 0 < len(envelope) <= messenger.MAX_ENVELOPE:
            continue
        found[ident] = envelope
    return found


def check_mailbox(inbox, *, recipient: bytes, sender: bytes, node: bytes,
                  approved: Callable[[], bool], cancel: Event,
                  request_cleanup: bool = False,
                  page: Optional[Continuation] = None) -> FetchResult:
    """Check one enrolled (profile, recipient, sender, node) grant once.

    The caller must supply fresh consent for this exact operation, including
    optional removal. approved() is a fast, nonblocking foreground/permission
    check. Set cancel permanently on loss of consent, connection or profile.
    Never reuse a grant. Cancellation cannot recall a request already sent.
    """
    deadline = _now() + _SECONDS
    if (not all(_valid_address(v) for v in (recipient, sender, node))
            or len({recipient, sender, node}) != 3 or type(request_cleanup) is not bool
            or not callable(approved) or not isinstance(cancel, Event)):
        return FetchResult("invalid_grant")
    if page is not None and (
            type(page) is not Continuation
            or (page.recipient, page.sender, page.node) != (recipient, sender, node)
            or type(page.skipped) is not tuple or len(page.skipped) > _MAX_LIST
            or any(type(x) is not bytes or len(x) != 32 for x in page.skipped)):
        return FetchResult("invalid_page")
    if not _fetch_lock.acquire(blocking=False):
        return FetchResult("busy")
    listed = requested = attempted = 0
    committed = {}
    next_page = None
    link = None
    status = "stopped"
    try:
        local = inbox.dest

        def check(active=True):
            if cancel.is_set() or approved() is not True:
                raise _Stop("cancelled")
            if _now() >= deadline:
                raise _Stop("expired")
            if (messenger._session is not inbox or inbox.stopped or inbox.closing.is_set()
                    or inbox.storage_error or inbox.dest is not local
                    or local.direction != RNS.Destination.IN or local.type != RNS.Destination.SINGLE
                    or local.hash != recipient or not _matches(local.identity, "delivery", recipient)
                    or inbox.handle.closed or not inbox._online()):
                raise _Stop("profile_unavailable")
            if active and (link.status != RNS.Link.ACTIVE or link.initiator is not True
                           or link.destination is not target or target.hash != node
                           or target.direction != RNS.Destination.OUT or target.type != RNS.Destination.SINGLE
                           or not _matches(link.get_remote_identity(), "propagation", node)):
                raise _Stop("link_lost")
            # Profile and link probes can outlast foreground consent. Recheck
            # after them, especially at the final removal handoff.
            if approved() is not True or cancel.is_set():
                raise _Stop("cancelled")
            _remaining(deadline)

        def authorized():
            check()
            return True

        @contextmanager
        def before_cleanup():
            pins = {row.message_id.hex() for row in committed.values()}
            with messenger._lock:
                if not all(mailbox_store.present(inbox, row) for row in committed.values()):
                    raise _Stop("readback_failed")
                inbox.pinned_rows.update(pins)
            try:
                yield
            finally:
                with messenger._lock:
                    inbox.pinned_rows.difference_update(pins)

        def mark_cleanup():
            nonlocal attempted
            attempted = len(committed)

        if inbox.history_blocked:
            raise _Stop("save_unconfirmed")
        check(False)
        if (RNS.__version__, LXMF.__version__) != ("1.6.2", "0.9.4"):
            raise _Stop("unsupported_version")
        identity = RNS.Identity.recall(node, _no_use=True)
        if (not _matches(identity, "propagation", node)
                or not _matches(RNS.Identity.recall(sender, _no_use=True), "delivery", sender)):
            raise _Stop("unavailable")
        target = RNS.Destination(identity, RNS.Destination.OUT, RNS.Destination.SINGLE,
                                 "lxmf", "propagation")
        if target.hash != node:
            raise _Stop("unavailable")
        check(False)
        # A fresh leaf process reloads contacts, but not its old radio paths.
        # This explicit fetch may ask once for this already validated node.
        # Spend the original operation budget; never discover the sender,
        # reset the deadline, retry a request, or open a link after revocation.
        if not RNS.Transport.has_path(node):
            check(False)
            RNS.Transport.request_path(node)
            while not RNS.Transport.has_path(node):
                check(False)
                cancel.wait(.1)
        check(False)
        _use(sender, node)
        check(False)
        # A node only accepts the first identification on a link. Never take
        # one from a pool, even when the peer and local profile appear right.
        established = Event()
        link = RNS.Link(target, established_callback=lambda _: established.set())
        # ACTIVE precedes the RTT handshake in the pinned implementation.
        while not established.wait(.1):
            check(False)
            if link.status == RNS.Link.CLOSED:
                raise _Stop("link_lost")
        check()
        link.identify(local.identity)
        ids = _request(link, [None, None], _LIST_BYTES, deadline, check)
        if (len(ids) > _MAX_LIST
                or any(type(x) is not bytes or len(x) != RNS.Identity.HASHLENGTH // 8 for x in ids)
                or len(set(ids)) != len(ids)):
            raise _Stop("invalid_list")
        listed = len(ids)
        if not listed:
            raise _Stop("empty")
        skipped = set(page.skipped if page else ()).intersection(ids)
        available = [x for x in ids if x not in skipped]
        if not available:
            raise _Stop("end_of_list")
        wanted = available[:_MAX_FETCH]
        requested = len(wanted)
        if requested < len(available):
            skipped.update(wanted)
            next_page = Continuation(recipient, sender, node, tuple(skipped))
        # LXMF uses decimal kilobytes here. The second field must stay empty
        # until each local write has been independently confirmed.
        bodies = _request(link, [wanted, [], 25], _BODY_BYTES, deadline, check)
        for ident, envelope in _envelopes(bodies, wanted).items():
            check()
            saved = []

            def save(item):
                # Mark the attempt before storage I/O. An exception is a
                # failed save even if the envelope handler catches it.
                saved.append(None)
                with messenger._lock:
                    if mailbox_store.evicted(inbox, item):
                        saved.clear()  # Known replay with no remaining row.
                        return None
                    saved[-1] = mailbox_store.persist(inbox, item, authorized=authorized)
                return saved[-1]

            eligible = receive_item(envelope, transient_id=ident, destination=local,
                                    recipient=recipient, sender=sender,
                                    authorized=authorized, persist=save)
            check()
            if saved:
                if len(saved) != 1 or eligible != ident or saved[0] is None:
                    raise _Stop("save_unconfirmed")
                committed[ident] = saved[0]

        # Saving later rows can rotate an earlier replay out of a full inbox.
        # Keep its remote copy and exclude it from this page's verified count.
        # before_cleanup still rechecks all candidates at the actual handoff.
        with messenger._lock:
            for ident, row in list(committed.items()):
                if mailbox_store.evicted(inbox, row):
                    del committed[ident]

        if request_cleanup and committed:
            reply = _request(link, [None, list(committed)], _ACK_BYTES, deadline, check,
                             before_cleanup=before_cleanup, mark_cleanup=mark_cleanup)
            if reply:
                raise _Stop("invalid_response")
        check()
        status = "verified" if len(committed) == requested and not next_page else "partial"
    except _Stop as exc:
        status = str(exc)
    except Exception:
        # No addresses, text, profile paths or transport exceptions in results.
        status = "error"
    finally:
        try:
            if link is not None:
                link.teardown()
        except Exception:
            status = "close_failed"
        finally:
            _fetch_lock.release()
    return FetchResult(status, listed, requested, len(committed), attempted,
                       next_page if status == "partial" else None)
