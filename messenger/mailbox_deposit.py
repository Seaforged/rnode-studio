"""Private Android worker for one local action or one deposit per foreground grant."""
import re
from threading import Event

import mailbox_api
import mailbox_submit
from mailbox_sync import _now
import messenger


# This is the entire wire vocabulary. In particular, never serialize a
# SubmitResult, an exception, the peer addresses, or either identifier.
_STATUSES = (
    "accepted", "transferred", "invalid_grant", "busy", "cancelled", "expired",
    "profile_unavailable", "link_lost", "unavailable", "stamp_failed", "unsupported_version",
    "unresolved", "unsupported_cost", "too_large", "rejected", "insufficient_time",
    "no_receipt", "refused", "closed_after_transfer", "storage_failed", "error",
    "close_failed", "stopped",
)


def _blocked(reason):
    return messenger._reply(status=reason, handed_over=False)


def _drained(inbox):
    # LXMF can still hold a send after the UI has marked it unconfirmed.
    # Follow the Android radio's lock order, including the stamp -> queue gap.
    router = inbox.router
    if not router.stamp_gen_lock.acquire(False):
        return False
    try:
        if not router.outbound_processing_lock.acquire(False):
            return False
        try:
            with messenger._lock:
                return (not router.pending_outbound and not router.pending_deferred_stamps
                        and not any(row["state"] == "queued" for row in inbox.rows))
        finally:
            router.outbound_processing_lock.release()
    finally:
        router.stamp_gen_lock.release()


class _Grant:
    def __init__(self, foreground, deadline, inbox, own):
        self.foreground, self.deadline = foreground, deadline
        self.inbox, self.dest, self.own = inbox, inbox.dest, own
        self.radio = radio = mailbox_api._radio()
        self.port, self.generation = (radio.port, radio.reconnects) if radio is not None else (None, None)
        self.closed = Event()
        self.check_queue = self.busy = False

    def allowed(self):
        if self.closed.is_set():
            return False
        try:
            # submit() takes messenger._operations before its first grant
            # check. At this point no direct send can slip past our sample.
            if self.check_queue:
                self.busy = not _drained(self.inbox)
                self.check_queue = False
            if (not self.busy and self.foreground.allowed() is True
                    and mailbox_api._connected(self.radio, self.port, self.generation)
                    and mailbox_api._available(self.inbox, self.own) and self.inbox.dest is self.dest
                    and not self.inbox.history_blocked and _now() < self.deadline):
                return not self.closed.is_set()
        except Exception:
            pass
        self.closed.set()
        return False


def dispatch(action, own, peer, node, text, marker, foreground, seconds):
    """One explicit UI operation. seconds is the remaining Java grant, including preparation.

    consume() atomically spends the tap. allowed() never becomes true again
    after cancellation. Both are nonblocking, including on the stamp watcher.
    """
    grant = None
    acquired = False
    try:
        started = _now()
        if (not callable(getattr(foreground, "consume", None)) or foreground.consume() is not True
                or not callable(getattr(foreground, "allowed", None))
                or type(seconds) not in (int, float) or not 0 < seconds <= 180
                or not all(type(v) is str for v in (action, own, peer, node, text, marker))
                or not all(re.fullmatch("[0-9a-f]{32}", v) for v in (own, peer, node))
                or len({own, peer, node}) != 3):
            return _blocked("invalid_grant")
        if action == "leave" and not marker:
            try:
                messenger._text(text, messenger.MAX_TEXT, "message")
            except messenger.UserError:
                return _blocked("invalid_grant")
        elif not (action == "inspect" and not text and not marker
                  or action in ("resolve","review_retry","retry") and not text and re.fullmatch("[0-9a-f]{64}", marker)):
            return _blocked("invalid_grant")

        acquired = mailbox_api._worker.acquire(False)
        if not acquired:
            return _blocked("busy")
        scope = tuple(bytes.fromhex(v) for v in (own, peer, node))
        with messenger._lock:
            inbox = messenger._session
            if (not mailbox_api._available(inbox, scope[0]) or inbox.history_blocked
                    or not inbox._online()):
                return _blocked("profile_unavailable")
            grant = _Grant(foreground, started + seconds, inbox, scope[0])
        if not grant.allowed():
            return _blocked("cancelled")

        if action == "inspect":
            try:
                prior = mailbox_submit.pending(*scope)
            except mailbox_submit.JournalError:
                return _blocked("storage_failed")
            if prior is not None and (type(prior) is not str or not re.fullmatch("[0-9a-f]{64}", prior)):
                return _blocked("storage_failed")
            if not grant.allowed():
                return _blocked("cancelled")
            try:
                retryable = prior is not None and mailbox_submit.review_retry(*scope, prior) is not None
            except mailbox_submit.JournalError:
                # The encrypted original can be unreadable while its intent is
                # still valid. Offer only explicit clearing of that exact intent.
                # Revalidate the parent journal, profile and token so corruption
                # or a changed intent cannot become a clearable stale review.
                try:
                    if mailbox_submit.pending(*scope) != prior:
                        return _blocked("storage_failed")
                except mailbox_submit.JournalError:
                    return _blocked("storage_failed")
                retryable = False
            if not grant.allowed():
                return _blocked("cancelled")
            return messenger._reply(status="review", marker=prior, retryable=retryable)

        if action == "review_retry":
            saved = mailbox_submit.review_retry(*scope, marker)
            if saved is None:
                return _blocked("unavailable")
            if not grant.allowed():
                return _blocked("cancelled")
            # Deliberate local review only. Never emit this value in a log.
            return messenger._reply(status="retry_review", marker=marker, text=saved.text,
                                    message_id=saved.message_id.hex())

        if action == "resolve":
            if mailbox_submit.resolve(*scope, marker) is True:
                return messenger._reply(status="resolved")
            return messenger._reply(status="unknown")

        remaining = grant.deadline - _now()
        if remaining <= 0:
            return _blocked("expired")
        if action == "retry":
            saved = mailbox_submit.review_retry(*scope, marker)
            if saved is None:
                return _blocked("unavailable")
            text = saved.text
            approval = mailbox_submit.approve_retry(*scope, marker, grant, seconds=remaining)
        else:
            approval = mailbox_submit.approve(*scope, text, grant, seconds=remaining)
        if (approval is None or not grant.allowed()
                or (grant.radio is not None and approval._interface is not grant.radio)):
            return _blocked("unavailable")
        grant.check_queue = True
        outcome = mailbox_submit.submit(approval, sender=scope[0], recipient=scope[1], node=scope[2], text=text)
        if (type(outcome.status) is not str or outcome.status not in _STATUSES
                or type(outcome.handed_over) is not bool):
            return messenger._reply(status="unknown")
        if grant.busy and not outcome.handed_over:
            return _blocked("busy")
        return messenger._reply(status=outcome.status, handed_over=outcome.handed_over)
    except Exception:
        # In particular a write or a transfer may have happened before an error.
        return messenger._reply(status="unknown")
    finally:
        if grant is not None:
            grant.closed.set()
        if acquired:
            mailbox_api._worker.release()
