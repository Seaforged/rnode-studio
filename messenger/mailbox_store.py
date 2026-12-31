"""Commit verified fetched text to the active direct inbox.

The caller owns authorization and envelope verification. Only the existing
history row and its stable ID are durable. The current transient ID belongs to
the verified envelope and never goes into history or a UI snapshot.
"""
import os
from typing import Callable, Optional

import messenger
from mailbox_receive import MailboxItem


def _live(inbox, item):
    if (type(item) is not MailboxItem or messenger._active() is not inbox
            or inbox.closing.is_set() or inbox.storage_error or inbox.history_blocked
            or type(item.text) is not str
            or any(type(value) is not bytes or len(value) != size for value, size in (
                (item.recipient, 16), (item.sender, 16),
                (item.message_id, 32), (item.transient_id, 32)))
            or item.sender == item.recipient or type(inbox.dest.hash) is not bytes
            or item.recipient != inbox.dest.hash):
        return False
    messenger._text(item.text, messenger.MAX_TEXT, "message")
    marker = inbox.folder / ".instance"
    return (not inbox.folder.is_symlink() and not marker.is_symlink()
            and inbox.file == inbox.folder / "history.json"
            and os.path.samefile(inbox.handle.fileno(), marker))


def _history(inbox):
    """Reject missing, corrupt or divergent history before replacing it."""
    disk = messenger._Inbox(inbox.folder, inbox.name)
    # The startup reader downgrades queued sends after a restart. Do not
    # propagate that change into the running session or its next write.
    expected = [dict(row, state="unconfirmed") if row["state"] == "queued" else row
                for row in inbox.rows]
    if disk.rows != expected or disk.seen != inbox.seen:
        return None
    return disk


def _sync_directory(folder):
    # _write fsyncs the temporary file before os.replace. Flush the rename
    # too, even on replay after a direct delivery or an interrupted commit.
    # Windows has no corresponding directory fsync in the Python stdlib.
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _readback(inbox, item, disk):
    ident = item.message_id.hex()
    if disk is None or ident not in disk.seen:
        return None
    for row in disk.rows:
        if row["id"] == ident and row["outgoing"] is False and row["state"] == "received":
            saved = MailboxItem(inbox.dest.hash, bytes.fromhex(row["peer"]),
                                bytes.fromhex(row["id"]), item.transient_id, row["text"])
            if saved != item:
                return None
            _sync_directory(inbox.folder)
            return saved if _live(inbox, item) else None
    return None


def evicted(inbox, item: MailboxItem) -> bool:
    """Called under the history lock. Only skip if memory and disk agree."""
    ident = item.message_id.hex()
    return (ident in inbox.seen and not any(row["id"] == ident for row in inbox.rows)
            and _live(inbox, item) and _history(inbox) is not None)


def persist(inbox, item: MailboxItem, *, authorized: Callable[[], bool]) -> Optional[MailboxItem]:
    """Return an independent durable readback, or withhold cleanup."""
    with messenger._lock:
        try:
            if not _live(inbox, item) or authorized() is not True:
                return None
            ident = item.message_id.hex()
            staged = _history(inbox)
            if staged is None:
                return None
            if ident in inbox.seen or any(row["id"] == ident for row in inbox.rows):
                return _readback(inbox, item, staged)
            if (len(inbox.rows) >= messenger.MAX_HISTORY
                    and all(row["state"] == "queued" for row in inbox.rows)):
                return None
            # Stage normal rotation and deduplication separately. A failed
            # write must not evict a row or create a seen-only entry.
            staged.rows = inbox.rows.copy()
            staged.order = inbox.order.copy()
            staged.arrival_number = inbox.arrival_number
            # Disk staging can outlast a foreground grant or a fetch deadline.
            if not _live(inbox, item) or authorized() is not True:
                return None
            # Even a reported write error can follow os.replace. Keep writes
            # blocked until the old or new history is independently confirmed.
            inbox.history_blocked = True
            staged.add(ident, item.sender, item.text, False)
            try:
                disk = _history(staged)
            except (OSError, messenger.UserError):
                disk = None
            confirmed = disk is not None and not staged.storage_error
            if disk is None:
                if _history(inbox) is not None:
                    inbox.history_blocked = False
                    return None
                # A transient read error may have hidden a successful replace.
                # Reconcile RAM, but never authorize removal on this attempt.
                disk = _history(staged)
                if disk is None:
                    return None
            inbox.rows, inbox.seen = staged.rows, staged.seen
            # The file may be the first in this profile, even if the replace raised.
            inbox._history_present = True
            inbox.order, inbox.arrival_number = staged.order, staged.arrival_number
            inbox.held.pop(ident, None)
            inbox.history_blocked = False
            return _readback(inbox, item, disk) if confirmed else None
        except Exception:
            # Storage or profile loss never authorizes remote removal.
            return None


def present(inbox, item: MailboxItem) -> bool:
    """Recheck both the live row and its durable copy just before cleanup."""
    with messenger._lock:
        try:
            return _live(inbox, item) and _readback(inbox, item, _history(inbox)) is not None
        except Exception:
            return False
