"""Offline, per-envelope admission for an explicitly authorized LXMF fetch.

This module owns no network or profile. It never invokes a router's automatic
download handler, which can request removal before local persistence.
"""
from dataclasses import dataclass
from io import BytesIO
from typing import Callable, Optional

import messenger


@dataclass(frozen=True, repr=False)
class MailboxItem:
    """Verified text and its bindings, with IDs stored as bytes."""
    recipient: bytes
    sender: bytes
    message_id: bytes
    transient_id: bytes
    text: str


def _text_only(packed, kind):
    # LXMF can unpack a prefix or ignore extra payload fields. Do not approve
    # deleting a delivery with parts that the text inbox cannot preserve.
    from RNS.vendor import umsgpack

    stream = BytesIO(packed[2 * kind.DESTINATION_LENGTH + kind.SIGNATURE_LENGTH:])
    payload = umsgpack.unpack(stream)
    return (type(payload) is list and len(payload) in (4, 5) and not stream.read(1)
            and type(payload[0]) in (int, float) and 0 < payload[0] < 253402300800
            and payload[1] == b"" and type(payload[2]) is bytes and payload[3] == {}
            and (len(payload) == 4 or type(payload[4]) is bytes))


def receive_item(envelope: bytes, *, transient_id: bytes, destination, recipient: bytes,
                 sender: bytes, authorized: Callable[[], bool],
                 persist: Callable[[MailboxItem], Optional[MailboxItem]]) -> Optional[bytes]:
    """Return one eligible transient ID, or None to leave the item remote.

    Use a single item from the node's get response and its requested ID.
    The caller binds authorized() to the exact enrollment, link, operation and
    deadline, and rechecks it before any cleanup. The trusted store must
    recheck authority at commit, deduplicate by verified message ID and
    return an independent readback of the durable row including this binding.
    A failed final check can leave a committed local item and a remote copy.
    """
    try:
        import LXMF
        import RNS

        kind = LXMF.LXMessage
        size = kind.DESTINATION_LENGTH
        if (type(envelope) is not bytes or not kind.LXMF_OVERHEAD <= len(envelope) <= messenger.MAX_ENVELOPE
                or type(transient_id) is not bytes or len(transient_id) != RNS.Identity.HASHLENGTH // 8
                or type(recipient) is not bytes or len(recipient) != size
                or type(sender) is not bytes or len(sender) != size or sender == recipient
                or authorized() is not True):
            return None
        if (not isinstance(destination, RNS.Destination) or destination.direction != RNS.Destination.IN
                or destination.type != RNS.Destination.SINGLE or destination.hash != recipient
                or RNS.Destination.hash(destination.identity, "lxmf", "delivery") != recipient
                or envelope[:size] != recipient or RNS.Identity.full_hash(envelope) != transient_id):
            return None

        # Mirror the pinned router's local delivery format without touching
        # its processed-ID cache. RNS and LXMF handle decryption and signatures.
        clear = destination.decrypt(envelope[size:])
        if type(clear) is not bytes or clear[:size] != sender:
            return None
        packed = recipient + clear
        if not _text_only(packed, kind):
            return None
        message = kind.unpack_from_bytes(packed, original_method=kind.PROPAGATED)
        if (message.signature_validated is not True or message.source_hash != sender
                or message.destination_hash != recipient):
            return None
        text = messenger._text(message.content.decode("utf-8"), messenger.MAX_TEXT, "message")
        item = MailboxItem(recipient, sender, message.hash, transient_id, text)
        if authorized() is not True:
            return None
        saved = persist(item)
        if (type(saved) is MailboxItem and saved is not item and type(saved.text) is str
                and all(type(value) is bytes for value in
                        (saved.recipient, saved.sender, saved.message_id, saved.transient_id))
                and saved == item and authorized() is True):
            return transient_id
    except Exception:
        # Unknown sender, malformed input, expired access, failed write or
        # absent readback: no cleanup. Never log an envelope or store error.
        pass
    return None
