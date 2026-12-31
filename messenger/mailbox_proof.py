"""Acknowledgment policy of the project's own private LXMF operator.

Install once on a new router, before enable_propagation(). Pinned LXMF 0.9.4
proves every stamp-valid deposit packet, whatever its store call did. Here the
proof that LXMF asks for is sent only when the envelope passes the commit
check below. A proof from this operator therefore means: this exact envelope
is in the store. It never means that a recipient has it.

The commit boundary, per envelope: the router's index names a file directly in
its own message store, the file holds exactly the bytes the sender sent (LXMF
data and propagation stamp), and that file was flushed to the storage device,
outside Windows together with its folder. Nothing else counts.

RNS proves a completed Resource itself, before LXMF sees its bytes, so a
Resource deposit gets no proof from this policy. When such an envelope fails
the commit check, the operator closes the link at once. That is the signal the
sender's client already watches for, and it arrives only if the close reaches
the sender within the client's settle window.
"""
import os
from threading import Lock, RLock, Timer
import time

import LXMF
from LXMF import LXStamper
import RNS
import RNS.vendor.umsgpack as msgpack


_DELAY = 4.0
# Largest stored envelope, in bytes: a 2,048-byte text with LXMF overhead and stamp fits with room to spare.
# The operator announces the same bound as its transfer limit.
LIMIT = 16 * 1000
# Envelopes in the store, so at most 16 MB with LIMIT. A full store refuses new mail and never drops stored mail.
STORED = 1000
_TO = LXMF.LXMessage.DESTINATION_LENGTH


def _envelope(data):
    """The one envelope of a client deposit, as the client sent it, or None for anything else."""
    try:
        value = msgpack.unpackb(data)
    except Exception:
        return None
    if type(value) is not list or len(value) != 2 or type(value[1]) is not list or len(value[1]) != 1:
        return None
    envelope = value[1][0]
    if type(envelope) is not bytes or not LXMF.LXMessage.LXMF_OVERHEAD + LXStamper.STAMP_SIZE < len(envelope) <= LIMIT:
        return None
    return envelope


def _transient_id(envelope):
    return RNS.Identity.full_hash(envelope[:-LXStamper.STAMP_SIZE])


def _aside(storagepath, path):
    """Move a file out of the message store, where the router neither indexes nor serves it. Never deletes it
    unless it cannot be moved."""
    try:
        folder = os.path.join(storagepath, "set-aside")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.replace(path, os.path.join(folder, f"{os.path.basename(path)}.{time.time_ns()}"))
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            RNS.log("The mailbox operator could not move a damaged envelope out of its store", RNS.LOG_ERROR)


def verify_store(router):
    """Before enable_propagation(): move aside every file in the message store that is not an intact envelope
    under its own name, so that the router never indexes or serves it. Returns how many were moved."""
    store = os.path.join(router.storagepath, "messagestore")
    moved = 0
    for name in sorted(os.listdir(store)) if os.path.isdir(store) else ():
        path = os.path.join(store, name)
        try:
            with open(path, "rb") as stored:
                data = stored.read(LIMIT + 1)
            intact = (not os.path.islink(path) and len(data) <= LIMIT
                      and _transient_id(data).hex() == name.split("_")[0])
        except OSError:
            intact = False
        if not intact:
            _aside(router.storagepath, path)
            moved += 1
    return moved


def enable_backup_proof(router, recipients=None):
    """Install the policy on this operator's router, once, before enable_propagation().

    recipients is None or the LXMF delivery addresses (16 bytes each) whose mail this operator keeps. With a
    set, a deposit for anyone else is refused before the router stores it, and LXMF's own authentication
    switch lets only those addresses list and download. One identity always has one delivery address.
    A committed packet may get one more proof 4 seconds later while its link is still open, for a lost proof.
    """
    if (RNS.__version__, LXMF.__version__) != ("1.6.2", "0.9.4"):
        raise RuntimeError("Unsupported mailbox operator version")
    if router.propagation_node or "propagation_packet" in vars(router):
        raise RuntimeError("Install before enabling propagation, once only")
    if recipients is not None:
        recipients = frozenset(recipients)
        if not recipients or any(type(r) is not bytes or len(r) != _TO for r in recipients):
            raise ValueError("recipients must be delivery addresses")
        router.set_authentication(required=True)
        # message_get_request asks this for the identity the client proved on its link.
        router.identity_allowed = lambda identity: RNS.Destination.hash(identity, "lxmf", "delivery") in recipients
    packet_in, resource_in = router.propagation_packet, router.propagation_resource_concluded
    slot, busy = Lock(), RLock()

    def committed(envelope):
        entry = router.propagation_entries.get(_transient_id(envelope))
        store = getattr(router, "messagepath", None)
        if not entry or not store or entry[0] != envelope[:_TO]:
            return False
        path = entry[1]
        try:
            if os.path.dirname(path) != store or os.path.islink(path):
                return False
            with open(path, "rb+") as stored:  # Windows flushes only a handle that may write
                if stored.read(len(envelope) + 1) != envelope:
                    return False
                os.fsync(stored.fileno())
            if os.name != "nt":  # Windows cannot open a folder to flush its new entry
                folder = os.open(store, os.O_RDONLY)
                try:
                    os.fsync(folder)
                finally:
                    os.close(folder)
            return True
        except OSError:
            return False

    def unseen(envelope):
        tid = _transient_id(envelope)
        return tid not in router.propagation_entries and tid not in router.locally_processed_transient_ids

    def forget(envelope):
        # LXMF remembers an ID before it writes the file. For an envelope that was new here, undo a store call
        # that did not reach the boundary, so the same envelope can be stored when its sender retries it.
        tid = _transient_id(envelope)
        router.propagation_entries.pop(tid, None)
        router.locally_processed_transient_ids.pop(tid, None)
        try:
            left = [name for name in os.listdir(router.messagepath) if name.startswith(tid.hex() + "_")]
        except OSError:
            left = []
        for name in left:
            _aside(router.storagepath, os.path.join(router.messagepath, name))

    def refuse(link, why):
        RNS.log("Mailbox deposit not acknowledged: " + why, RNS.LOG_WARNING)
        try:
            link.teardown()  # the sender's client reports the closed link, never acceptance
        except Exception:
            pass

    def admitted(envelope, link):
        if envelope is None:
            refuse(link, "not one envelope of an allowed size")
            return False
        if recipients is not None and envelope[:_TO] not in recipients:
            refuse(link, "the recipient is not on this operator's list")
            return False
        if unseen(envelope) and len(router.propagation_entries) >= STORED:
            refuse(link, "the store holds its limit of envelopes")
            return False
        return True

    def schedule(packet):
        link = packet.link
        if link.initiator or link.status != RNS.Link.ACTIVE or not slot.acquire(False):
            return
        limit = time.monotonic() + _DELAY + 2

        def repeat():
            try:
                if (time.monotonic() <= limit and router.propagation_node
                        and packet.link is link and link.status == RNS.Link.ACTIVE):
                    packet.prove()
            except Exception:
                # A closing link cannot be recovered by another store or send.
                pass
            finally:
                slot.release()

        try:
            timer = Timer(_DELAY, repeat)
            timer.daemon = True
            timer.start()
        except Exception:
            slot.release()

    class Gate:
        # LXMF 0.9.4 propagation_packet uses only these two fields and
        # prove(). Leave the original RNS packet and link callbacks intact.
        def __init__(self, packet, envelope):
            self.destination_type = packet.destination_type
            self.link = packet.link
            self.packet, self.envelope, self.proved = packet, envelope, False

        def prove(self):
            if committed(self.envelope):
                self.proved = True
                self.packet.prove()
                schedule(self.packet)

    def receive(data, packet):
        if not (packet.destination_type == RNS.Destination.LINK and packet.packet_type == RNS.Packet.DATA
                and packet.context == RNS.Packet.NONE and getattr(packet, "link", None) is not None):
            return packet_in(data, packet)
        envelope = _envelope(data)
        with busy:
            if not admitted(envelope, packet.link):
                return
            new, gate = unseen(envelope), Gate(packet, envelope)
            packet_in(data, gate)
            if not gate.proved:
                if new:
                    forget(envelope)
                refuse(packet.link, "the envelope is not committed to the store")

    def concluded(resource):
        if resource.status != RNS.Resource.COMPLETE:
            return resource_in(resource)
        try:
            data = resource.data.read(LIMIT + 64)
            resource.data.seek(0)
        except Exception:
            data = None
        envelope = _envelope(data) if type(data) is bytes else None
        with busy:
            if not admitted(envelope, resource.link):
                return
            new = unseen(envelope)
            resource_in(resource)
            stored = committed(envelope)
            if not stored and new:
                forget(envelope)
        if not stored:
            refuse(resource.link, "the envelope is not committed to the store")

    router.propagation_packet = receive
    router.propagation_resource_concluded = concluded
