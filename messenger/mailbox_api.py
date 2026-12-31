"""Android worker entry point for one explicit foreground mailbox check."""
import re
import sys
from threading import Event, Lock

import mailbox_sync
import messenger


# Protect the one volatile continuation. The sync layer also serializes
# transport operations with callers outside this bridge.
_worker = Lock()
_pending = None
_OK = ("verified", "partial", "empty", "end_of_list")
_STATUSES = _OK + ("invalid_grant", "invalid_page", "busy", "cancelled", "expired",
                   "profile_unavailable", "unsupported_version", "unavailable", "link_lost",
                   "request_failed", "invalid_list", "invalid_response", "readback_failed",
                   "save_unconfirmed", "close_failed", "stopped", "error")


def _reply(status, result=None, more=False):
    # Never serialize the continuation, addresses, exceptions or inbox.
    if type(status) is not str or status not in _STATUSES:
        status = "error"
    counts = {key: getattr(result, key) if result is not None else 0
              for key in ("listed", "requested", "verified", "cleanup_attempted")}
    if any(type(n) is not int or n < 0 for n in counts.values()):
        raise ValueError()
    return messenger._reply(ok=status in _OK, status=status, **counts, more=more)


def _radio():
    # TCP has no radio. Importing or polling the Android runtime here could
    # touch an unrelated session or trigger recovery.
    return getattr(sys.modules.get("radio_runtime"), "_radio", None)


def _connected(radio, port, reconnects):
    if radio is None:
        return _radio() is None
    heard = radio.heard
    return (heard > 0 and 0 <= radio._elapsed() - heard < 6
            and _radio() is radio and port is not None and radio.port is port
            and radio.reconnects == reconnects and radio.online is True
            and not radio.detached and not radio.retry_until)


def _available(inbox, recipient):
    return (inbox is not None and messenger._session is inbox and not inbox.stopped
            and not inbox.closing.is_set() and not inbox.storage_error
            and not inbox.handle.closed and inbox.dest.hash == recipient)


def check(recipient, sender, node, cleanup=False, foreground=None, next_page=False):
    """Consume a fresh grant for a single page. Never schedule another call.

    foreground.allowed() must be a nonblocking boolean check, permanently
    false once this tap has been cancelled. It can run under the history lock.
    """
    global _pending
    cancel = Event()
    if not _worker.acquire(blocking=False):
        return _reply("busy")
    previous, _pending = _pending, None
    try:
        addresses = recipient, sender, node
        allowed = getattr(foreground, "allowed", None)
        if (type(cleanup) is not bool or type(next_page) is not bool or not callable(allowed)
                or any(type(v) is not str or not re.fullmatch("[0-9a-f]{32}", v) for v in addresses)
                or len(set(addresses)) != 3):
            return _reply("invalid_grant")
        recipient, sender, node = map(bytes.fromhex, addresses)
        radio = _radio()
        port, reconnects = (radio.port, radio.reconnects) if radio is not None else (None, None)

        def approved():
            if cancel.is_set():
                return False
            try:
                if allowed() is True and _connected(radio, port, reconnects):
                    return True
            except Exception:
                pass
            cancel.set()
            return False

        if not approved():
            return _reply("cancelled")
        with messenger._lock:
            inbox = messenger._session
            if not _available(inbox, recipient):
                return _reply("profile_unavailable")
            local = inbox.dest

        page = None
        if next_page:
            if previous is None:
                return _reply("invalid_page")
            owner, dest, prior_radio, prior_port, generation, removal, page = previous
            if (owner is not inbox or dest is not local or prior_radio is not radio
                    or prior_port is not port or generation != reconnects or removal is not cleanup
                    or (page.recipient, page.sender, page.node) != (recipient, sender, node)):
                return _reply("invalid_page")

        # The pinned sync path checks the local identity, cached sender key,
        # propagation destination and existing route before opening any link.
        result = mailbox_sync.check_mailbox(
            inbox, recipient=recipient, sender=sender, node=node, request_cleanup=cleanup,
            approved=approved, cancel=cancel, page=page)
        if not approved():
            return _reply("cancelled", result)
        if not _available(inbox, recipient) or inbox.dest is not local:
            return _reply("profile_unavailable", result)
        if result.status == "partial" and result.next_page is not None:
            _pending = inbox, local, radio, port, reconnects, cleanup, result.next_page
        return _reply(result.status, result, more=_pending is not None)
    except Exception:
        _pending = None
        return _reply("error")
    finally:
        cancel.set()
        _worker.release()
