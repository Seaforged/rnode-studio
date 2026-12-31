"""Receive admission with real LXMF 0.9.4 packing and disposable identities."""
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import LXMF
import RNS
from RNS.vendor import umsgpack
import messenger
from mailbox_receive import MailboxItem, receive_item


class MailboxReceive(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(RNS.Transport, "register_destination", lambda dest: None))
        stack.enter_context(patch.object(RNS.Transport, "STAMP_DESTINATIONS", False))
        stack.enter_context(patch.object(RNS.Identity, "get_ratchet", return_value=None))
        self.discovery = stack.enter_context(patch.object(RNS.Transport, "request_path"))
        self.addCleanup(self.discovery.assert_not_called)

        def endpoint(identity, direction):
            return RNS.Destination(identity, direction, RNS.Destination.SINGLE, "lxmf", "delivery")

        self.local = endpoint(RNS.Identity(), RNS.Destination.IN)
        self.peer = endpoint(RNS.Identity(), RNS.Destination.IN)
        self.target = endpoint(self.local.identity, RNS.Destination.OUT)
        self.identities = {d.hash: d.identity for d in (self.local, self.peer)}
        stack.enter_context(patch.object(RNS.Identity, "recall",
                                         lambda address, **kw: self.identities.get(address)))
        self.persist = Mock(side_effect=replace)
        self.msg, self.envelope = self.pack("α\nhello")

    def pack(self, text, **kwargs):
        msg = LXMF.LXMessage(self.target, self.peer, text, desired_method=LXMF.LXMessage.PROPAGATED, **kwargs)
        msg.pack()
        envelope, = umsgpack.unpackb(msg.propagation_packed)[1]
        self.assertEqual(RNS.Identity.full_hash(envelope), msg.transient_id)
        return msg, envelope

    def receive(self, envelope=None, **kwargs):
        if envelope is None:
            envelope = self.envelope
        args = dict(transient_id=RNS.Identity.full_hash(envelope), destination=self.local,
                    recipient=self.local.hash, sender=self.peer.hash,
                    authorized=lambda: True, persist=self.persist)
        args.update(kwargs)
        return receive_item(envelope, **args)

    def test_durable_readback_precedes_cleanup_eligibility(self):
        self.assertEqual(self.receive(), self.msg.transient_id)
        expected = MailboxItem(recipient=self.local.hash, sender=self.peer.hash,
                               message_id=self.msg.hash, transient_id=self.msg.transient_id,
                               text="α\nhello")
        self.persist.assert_called_once_with(expected)
        self.assertNotIn("hello", repr(expected))

    def test_same_verified_message_has_one_stable_id_across_envelopes(self):
        self.assertEqual(self.receive(), self.msg.transient_id)
        self.msg.packed = None
        self.msg.pack(payload_updated=True)
        second, = umsgpack.unpackb(self.msg.propagation_packed)[1]
        self.assertEqual(self.receive(second), self.msg.transient_id)
        first, second = [entry.args[0] for entry in self.persist.call_args_list]
        self.assertNotEqual(first.transient_id, second.transient_id)
        self.assertEqual(first.message_id, second.message_id)

    def test_reject_unapproved_or_non_delivery_endpoints(self):
        other = RNS.Destination(self.local.identity, RNS.Destination.IN,
                                RNS.Destination.SINGLE, "lxmf", "propagation")
        for kw in (dict(sender=b"x"*16), dict(sender=self.local.hash),
                   dict(recipient=self.peer.hash), dict(transient_id=b"y"*32),
                   dict(destination=self.target), dict(destination=other),
                   dict(sender=bytearray(self.peer.hash))):
            self.assertIsNone(self.receive(**kw))
        self.identities.pop(self.peer.hash)
        self.assertIsNone(self.receive())
        self.identities[self.peer.hash] = self.local.identity
        self.assertIsNone(self.receive())
        self.persist.assert_not_called()

    def test_reject_before_decrypt_without_authority_or_matching_request(self):
        with patch.object(self.local, "decrypt") as decrypt:
            self.assertIsNone(self.receive(authorized=lambda: False))
            self.assertIsNone(self.receive(authorized=Mock(side_effect=RuntimeError())))
            self.assertIsNone(self.receive(transient_id=bytes(32)))
            self.assertIsNone(self.receive(self.peer.hash + self.envelope[16:]))
            decrypt.assert_not_called()
        self.persist.assert_not_called()

    def test_truncated_oversized_and_damaged_envelopes(self):
        for envelope in (b"", self.envelope[:32], self.envelope[:-1],
                         self.envelope + bytes(messenger.MAX_ENVELOPE)):
            self.assertIsNone(self.receive(envelope))
        # Repack a damaged synthetic message with the library's delivery endpoint.
        payload = bytearray(self.msg.packed[LXMF.LXMessage.DESTINATION_LENGTH:])
        payload[LXMF.LXMessage.DESTINATION_LENGTH] ^= 1
        self.assertIsNone(self.receive(self.local.hash + self.target.encrypt(bytes(payload))))
        self.persist.assert_not_called()

    def test_reject_unconsumed_material(self):
        clear = self.msg.packed[LXMF.LXMessage.DESTINATION_LENGTH:]
        offset = LXMF.LXMessage.DESTINATION_LENGTH + LXMF.LXMessage.SIGNATURE_LENGTH
        payload = umsgpack.unpackb(clear[offset:])
        extra = clear[:offset] + umsgpack.packb(payload[:4] + [b"", b"ignored"])
        for data in (clear + b"extra", extra):
            self.assertIsNone(self.receive(self.local.hash + self.target.encrypt(data)))
        self.persist.assert_not_called()

    def test_text_policy_and_unsupported_content(self):
        for body in ("", "\t ", "a\0b", b"\xff", "é"*1025):
            _, raw = self.pack(body)
            self.assertIsNone(self.receive(raw))
        for extra in (dict(title="extra"), dict(fields={1: b"metadata"})):
            _, raw = self.pack("hello", **extra)
            self.assertIsNone(self.receive(raw))
        self.persist.assert_not_called()
        msg, raw = self.pack("é"*1024)
        self.assertEqual(self.receive(raw), msg.transient_id)

    def test_no_eligibility_on_cancel_during_processing(self):
        for checks, writes in (([False], 0), ([True, False], 0), ([True, True, False], 1)):
            self.persist.reset_mock()
            self.assertIsNone(self.receive(authorized=Mock(side_effect=checks)))
            self.assertEqual(self.persist.call_count, writes)
        self.assertIsNone(self.receive(authorized=lambda: 1))

    def test_unconfirmed_or_mismatched_persistence_never_allows_cleanup(self):
        for output in (None, True, False, OSError("disk full")):
            self.assertIsNone(self.receive(persist=Mock(side_effect=[output])))
        self.assertIsNone(self.receive(persist=lambda item: item))
        self.assertIsNone(self.receive(persist=lambda item: replace(item, sender=bytearray(item.sender))))
        for field in ("recipient", "sender", "message_id", "transient_id", "text"):
            def mismatch(item):
                return replace(item, **{field: "different" if field == "text" else bytes(len(getattr(item, field)))})
            self.assertIsNone(self.receive(persist=mismatch))


if __name__ == "__main__":
    unittest.main()
