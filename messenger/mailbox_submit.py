"""One explicit Private-mode LXMF deposit, bound to an active profile and route.

The caller confirms the exact recipient and operator out of band and must
supply a live foreground grant. No discovery, implicit retry, direct fallback
or recipient-delivery claim. A pending exact envelope is encrypted to the
sender identity for one explicitly reviewed retry at a time.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from threading import Event, Lock, Thread
import time

import LXMF
from LXMF import LXStamper
from LXMF.LXMPeer import LXMPeer
import RNS
from RNS.vendor import umsgpack

import messenger
from mailbox_journal import AlreadyPending, Journal, JournalError
from mailbox_sync import _fetch_lock, _matches, _now, _use, _valid_address


_SECONDS = 180
# A short packet needs time for operator validation, a link proof and, on
# cooperating nodes, one delayed copy of that proof. Never extend consent.
_PROOF_RESERVE = 12
# Proof of work this client accepts to compute inside one approval. The
# reference node defaults to 16. Each further bit doubles the time.
_MAX_COST = 16
# A node sends no acceptance for a resource. It closes the link at once when
# it discards one, so watch the link for this long before reporting.
_SETTLE = 2
_OK = ("accepted", "transferred")
# One approval can be consumed by exactly one worker even if a competing
# operation is busy. No waiting or callbacks while consuming it.
_consume = Lock()


@dataclass(frozen=True, repr=False)
class RetryRecord:
    text: str
    message_id: bytes
    transient_id: bytes
    representation: int
    envelope: bytes


def _seal_retry(local, sender, recipient, node, text, message):
    """Use the identity library's encryption and signature for local storage."""
    body = umsgpack.packb([1, sender, recipient, node, text, message.message_id,
                          message.transient_id, message.representation, message.propagation_packed])
    return local.identity.encrypt(local.identity.sign(body) + body)


def review_retry(sender, recipient, node, token):
    """Read the original review locally. Never send or construct a new LXMF message."""
    inbox = messenger._session
    if (not all(_valid_address(v) for v in (sender, recipient, node))
            or len({sender, recipient, node}) != 3):
        raise JournalError()
    journal = _journal(inbox, sender)
    payload = journal.payload(sender, recipient, node, token)
    if payload is None:
        return None
    try:
        local = inbox.dest
        if not _usable(inbox, local, sender):
            raise JournalError()
        opened = local.identity.decrypt(payload)
        if type(opened) is not bytes or len(opened) < 64:
            raise JournalError()
        signature, body = opened[:64], opened[64:]
        if not local.identity.validate(signature, body):
            raise JournalError()
        value = umsgpack.unpackb(body)
        if (type(value) is not list or len(value) != 9 or value[:4] != [1,sender,recipient,node]
                or type(value[4]) is not str or not all(type(v) is bytes and len(v)==32 for v in value[5:7])
                or type(value[7]) is not int or value[7] not in (LXMF.LXMessage.PACKET,LXMF.LXMessage.RESOURCE)
                or type(value[8]) is not bytes or not 0 < len(value[8]) <= 4096):
            raise JournalError()
        messenger._text(value[4], messenger.MAX_TEXT, "message")
        envelope = umsgpack.unpackb(value[8])
        if (type(envelope) is not list or len(envelope) != 2 or type(envelope[0]) is not float
                or type(envelope[1]) is not list or len(envelope[1]) != 1):
            raise JournalError()
        stamped = envelope[1][0]
        if (type(stamped) is not bytes or len(stamped) <= LXStamper.STAMP_SIZE+16
                or stamped[:16] != recipient
                or RNS.Identity.full_hash(stamped[:-LXStamper.STAMP_SIZE]) != value[6]
                or (value[7] == LXMF.LXMessage.PACKET) != (len(value[8]) <= LXMF.LXMessage.LINK_PACKET_MAX_CONTENT)):
            raise JournalError()
        if journal.pending(sender, recipient, node) != token:
            raise JournalError()
        return RetryRecord(value[4],value[5],value[6],value[7],value[8])
    except JournalError:
        raise
    except Exception:
        raise JournalError() from None


def approve_retry(sender, recipient, node, token, foreground, seconds=_SECONDS):
    """Bind a new foreground tap to one persisted immutable envelope."""
    stored = review_retry(sender, recipient, node, token)
    if stored is None:
        return None
    grant = approve(sender, recipient, node, stored.text, foreground, seconds)
    if grant is not None:
        grant._retry_token = token
    return grant


def _journal(inbox, sender):
    if (inbox is None or messenger._session is not inbox or inbox.closing.is_set()
            or inbox.stopped or inbox.handle.closed or inbox.dest.hash != sender):
        raise JournalError()
    return Journal(inbox.folder, handle=inbox.handle)


def pending(sender, recipient, node):
    """Return only an outstanding opaque token for this exact private pair."""
    return _journal(messenger._session, sender).pending(sender, recipient, node)


def resolve(sender, recipient, node, token):
    """An explicit local decision only. Never send a new message from here."""
    if not _fetch_lock.acquire(blocking=False):
        return False
    try:
        return _journal(messenger._session, sender).resolve(sender, recipient, node, token)
    finally:
        _fetch_lock.release()


def _route(node):
    via = RNS.Transport.next_hop_interface(node)
    if (RNS.Transport.has_path(node) and getattr(via, "online", False)
            and not getattr(via, "detached", False)):
        return via
    return None


class _Stop(Exception):
    pass


@dataclass(frozen=True)
class SubmitResult:
    """Never evidence that the recipient has, will get or has read the text."""
    status: str
    # All or part of the envelope was given to the transport for this node.
    handed_over: bool = False
    message_id: bytes = field(default=b"", repr=False)
    transient_id: bytes = field(default=b"", repr=False)
    resource: bool = False

    @property
    def ok(self):
        return self.status in _OK

    @property
    def uncertain(self):
        """The node may or may not hold a copy. Ask the recipient before sending again."""
        return self.handed_over and self.status not in ("accepted", "rejected")


class Approval:
    """One tap for one deposit. Holds a digest of what was shown, never the text."""
    __slots__ = ("_scope", "_owner", "_dest", "_allowed", "_deadline", "_spent", "_interface", "_profile", "_handle", "_retry_token")


def _scope(sender, recipient, node, text):
    # surrogatepass: a text that cannot be sent still gets a digest, which then matches no approval.
    return sha256(b"deposit" + sender + recipient + node + text.encode("utf8", "surrogatepass")).digest()


def _usable(inbox, local, sender):
    return (inbox is not None and messenger._session is inbox and not inbox.stopped
            and not inbox.closing.is_set() and not inbox.storage_error and not inbox.history_blocked
            and inbox.dest is local and local.direction == RNS.Destination.IN
            and local.type == RNS.Destination.SINGLE and local.hash == sender
            and _matches(local.identity, "delivery", sender)
            and not inbox.handle.closed and inbox._online())


def approve(sender, recipient, node, text, foreground, seconds=_SECONDS):
    """Record the user's approval of exactly this deposit, or return None.

    Call it for one deliberate tap on a review of these four values. The
    approval covers the open profile only and ends after `seconds`, counted on
    a clock that keeps running during sleep. foreground.allowed() must be a
    nonblocking, thread-safe boolean check that stays false once the tap has
    been cancelled, the review has lost the foreground or the transport is gone.
    """
    try:
        allowed = getattr(foreground, "allowed", None)
        if (not all(_valid_address(v) for v in (sender, recipient, node))
                or len({sender, recipient, node}) != 3 or not callable(allowed)
                or type(seconds) not in (int, float) or not 0 < seconds <= _SECONDS):
            return None
        if type(text) is not str:
            return None
        messenger._text(text, messenger.MAX_TEXT, "message")
        grant = Approval()
        grant._deadline = _now() + seconds
        grant._owner = inbox = messenger._session
        grant._dest = local = getattr(inbox, "dest", None)
        grant._scope = _scope(sender, recipient, node, text)
        grant._allowed = allowed
        grant._spent = False
        grant._profile = inbox.folder
        grant._handle = inbox.handle
        grant._interface = _route(node)
        grant._retry_token = None
        if (grant._interface is not None and _usable(inbox, local, sender)
                and allowed() is True and _now() < grant._deadline):
            return grant
        return None
    except Exception:
        return None


def submit(approval, *, sender: bytes, recipient: bytes, node: bytes, text: str) -> SubmitResult:
    """Use one approval for one attempt. No direct row or automatic retry.

    The values must equal the approved ones. Cancellation cannot recall an
    envelope that has left: read `handed_over` and `uncertain` on the result.
    """
    with _consume:
        if type(approval) is not Approval or getattr(approval, "_spent", True):
            return SubmitResult("invalid_grant")
        approval._spent = True
    if not _fetch_lock.acquire(blocking=False):
        return SubmitResult("busy")
    intent = None
    retrying = approval._retry_token is not None
    handed = False
    link = resource = message = None
    revoked = Event()
    status = "stopped"
    try:
        if (type(text) is not str
                or not all(_valid_address(v) for v in (sender, recipient, node))
                or approval._scope != _scope(sender, recipient, node, text)):
            raise _Stop("invalid_grant")
        inbox, local, deadline = approval._owner, approval._dest, approval._deadline

        def approved():
            if revoked.is_set():
                return False
            try:
                if approval._allowed() is True:
                    return True
            except Exception:
                pass
            revoked.set()
            return False

        def check(active=True):
            if not approved():
                raise _Stop("cancelled")
            if _now() >= deadline:
                raise _Stop("expired")
            if (not _usable(inbox, local, sender) or inbox.handle is not approval._handle
                    or inbox.folder != approval._profile):
                raise _Stop("profile_unavailable")
            if active and (link.status != RNS.Link.ACTIVE or link.initiator is not True
                           or link.destination is not target or target.hash != node
                           or link.attached_interface is not approval._interface
                           or not _matches(link.get_remote_identity(), "propagation", node)):
                raise _Stop("link_lost")
            # Recheck after slow probes, stamp work, and the durable intent.
            if _route(node) is not approval._interface:
                raise _Stop("unavailable")
            if not approved():
                raise _Stop("cancelled")
            if (inbox.closing.is_set() or inbox.stopped or messenger._session is not inbox
                    or inbox.dest is not local or inbox.handle is not approval._handle
                    or inbox.handle.closed or inbox.storage_error or inbox.history_blocked):
                raise _Stop("profile_unavailable")
            if _now() >= deadline:
                raise _Stop("expired")

        def work(key, job):
            # Stamp generation blocks. Stop it as soon as the approval ends.
            done = Event()

            def watch():
                while not done.wait(.1):
                    try:
                        check(False)
                    except Exception:
                        revoked.set()
                        LXStamper.cancel_work(key)

            Thread(target=watch, daemon=True).start()
            try:
                stamp = job()
            finally:
                done.set()
            check(False)
            if not stamp:
                raise _Stop("stamp_failed")
            return stamp

        check(False)
        if (RNS.__version__, LXMF.__version__) != ("1.6.2", "0.9.4"):
            raise _Stop("unsupported_version")
        # A second copy of a text whose first handoff is unresolved would be
        # indistinguishable from it for the recipient.
        journal = _journal(inbox, sender)
        with messenger._lock:
            pending = any(row["outgoing"] and row["peer"] == recipient.hex() and row["text"] == text
                          and row["state"] in ("queued", "unconfirmed") for row in inbox.rows)
        marker = journal.pending(sender, recipient, node)
        if pending or (not retrying and marker is not None):
            raise _Stop("unresolved")
        stored = None
        if retrying:
            if marker != approval._retry_token:
                raise _Stop("invalid_grant")
            stored = review_retry(sender, recipient, node, marker)
            if stored is None or stored.text != text:
                raise _Stop("invalid_grant")

        # Cached identities, announce data and route only. Never ask for a path.
        keeper = RNS.Identity.recall(node, _no_use=True)
        reader = RNS.Identity.recall(recipient, _no_use=True)
        notice = RNS.Identity.recall_app_data(node, _no_use=True)
        if (not _matches(keeper, "propagation", node) or (not retrying and not _matches(reader, "delivery", recipient))
                or not LXMF.pn_announce_data_is_valid(notice)):
            raise _Stop("unavailable")
        notice = umsgpack.unpackb(notice)
        limit, cost = notice[3], notice[5][0]
        if (notice[2] is not True or type(limit) not in (int, float) or not 0 < limit < float("inf")
                or type(cost) is not int):
            raise _Stop("unavailable")
        price = inbox.router.outbound_stamp_costs.get(recipient)
        price = price[1] if price else None
        if not 0 < cost <= _MAX_COST or (price is not None and (type(price) is not int
                                                               or not 0 <= price <= _MAX_COST)):
            raise _Stop("unsupported_cost")
        target = RNS.Destination(keeper, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "propagation")
        endpoint = None if retrying else RNS.Destination(reader, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        if target.hash != node or (not retrying and endpoint.hash != recipient):
            raise _Stop("unavailable")
        check(False)
        # A retry may no longer know its recipient. Only a matching contact is used.
        _use(node, *([recipient] if _matches(reader, "delivery", recipient) else []))

        # The same steps as the pinned router's deferred stamps, without its
        # queue, retries, path requests or outbound node setting.
        if retrying:
            message = stored
            envelope = stored.envelope
        else:
            message = LXMF.LXMessage(endpoint, local, text, desired_method=LXMF.LXMessage.PROPAGATED)
            message.pack()
            check(False)
            if price:
                message.stamp_cost = price
                message.stamp = work(message.message_id, message.get_stamp)
                message.defer_stamp = False
                message.packed = None
                message.pack(payload_updated=True)
            work(message.transient_id, lambda: message.get_propagation_stamp(cost))
            message.packed = None
            message.pack()
            envelope = message.propagation_packed
        if (not retrying and message.method != LXMF.LXMessage.PROPAGATED) or len(envelope) > limit * 1000:
            raise _Stop("too_large")

        check(False)
        established, closed, refused = Event(), Event(), Event()

        def signal(data, packet):
            try:
                reply = umsgpack.unpackb(data)
                if type(reply) is list and reply[:1] == [LXMPeer.ERROR_INVALID_STAMP]:
                    refused.set()
            except Exception:
                pass

        def ended(wait):
            # The refusal and the close that follows arrive on separate threads.
            if refused.is_set() or (closed.is_set() and refused.wait(wait)):
                raise _Stop("rejected")
            return closed.is_set() or link.status == RNS.Link.CLOSED

        # Never identify on this link: the node has no need to learn the sender.
        check(False)
        link = RNS.Link(target, established_callback=lambda _: established.set(),
                        closed_callback=lambda _: closed.set())
        while not established.wait(.1):
            check(False)
            if link.status == RNS.Link.CLOSED:
                raise _Stop("link_lost")
        link.set_packet_callback(signal)
        check()
        if message.representation == LXMF.LXMessage.PACKET and deadline - _now() < _PROOF_RESERVE:
            raise _Stop("insufficient_time")
        intent = marker if retrying else journal.reserve(sender, recipient, node, message.message_id,
                _seal_retry(local,sender,recipient,node,text,message))
        if message.representation == LXMF.LXMessage.PACKET:
            packet = RNS.Packet(link, envelope)
            check()
            # A slow durable write can consume the remaining margin.
            if deadline - _now() < _PROOF_RESERVE:
                raise _Stop("insufficient_time")
            handed = True  # An exception inside send() can follow the transmission.
            receipt = packet.send()
            if not receipt:
                # An unproven handoff is ambiguous even on a local error.
                raise _Stop("link_lost")
            # The pinned default gives up after a few round trips, sooner
            # than a node can validate a stamp. Wait for the approval instead.
            receipt.set_timeout(max(.1, deadline - _now()))
            # Only this node's signed proof of this packet counts. It is sent
            # after the stamp check and the node's own store call.
            while True:
                # Validation runs on another thread. Two independent reads
                # can turn SENT -> DELIVERED into a spurious no_receipt.
                observed = receipt.status
                if observed == RNS.PacketReceipt.DELIVERED:
                    break
                if ended(.3):
                    raise _Stop("link_lost")
                if observed != RNS.PacketReceipt.SENT:
                    raise _Stop("no_receipt")
                try:
                    check()
                except _Stop as exc:
                    if str(exc) != "expired":
                        raise
                    # The envelope already left. An expired wait is ambiguous,
                    # unlike expiry before handoff. Keep the journal marker.
                    if receipt.status == RNS.PacketReceipt.DELIVERED:
                        break
                    raise _Stop("no_receipt") from None
                time.sleep(.05)
            status = "accepted"
        else:
            check()
            handed = True
            resource = RNS.Resource(envelope, link)
            while resource.status < RNS.Resource.COMPLETE:
                if ended(.3):
                    raise _Stop("link_lost")
                check()
                time.sleep(.05)
            if resource.status == RNS.Resource.REJECTED:
                handed = False  # The node declined the advertisement. No content was sent.
                raise _Stop("refused")
            if resource.status != RNS.Resource.COMPLETE:
                raise _Stop("no_receipt")
            # Complete means the node's transport has every byte. The node
            # checks the stamp afterwards and reports nothing when it keeps it.
            settled = min(deadline, _now() + _SETTLE)
            while _now() < settled:
                if ended(.3):
                    raise _Stop("closed_after_transfer")
                check()
                time.sleep(.05)
            status = "transferred"
    except _Stop as exc:
        status = str(exc)
    except AlreadyPending:
        status = "unresolved"
    except JournalError:
        status = "storage_failed"
    except Exception:
        # No addresses, text, profile paths or transport exceptions in results.
        status = "error"
    finally:
        try:
            if resource is not None and resource.status < RNS.Resource.COMPLETE:
                resource.cancel()  # Stop sending the remaining parts.
            if link is not None:
                link.teardown()
        except Exception:
            if status not in _OK:
                status = "close_failed"
        finally:
            try:
                # A packet proof acknowledges the link transaction, never the
                # recipient. A completed Resource has no such node proof.
                # A retry proof also cannot establish that the node still has
                # its stored copy. Keep the original until explicit resolution.
                if intent is not None and not retrying and (
                        status == "accepted" or not handed or status == "rejected"):
                    if not journal.resolve(sender, recipient, node, intent):
                        status = "storage_failed"
            except Exception:
                status = "storage_failed"
            finally:
                _fetch_lock.release()
    if not handed:
        return SubmitResult(status)
    return SubmitResult(status, True, message.message_id, message.transient_id,
                        message.representation == LXMF.LXMessage.RESOURCE)
