"""Exercise the Private Android deposit bridge without a JVM, radio or network."""
import json
from pathlib import Path
import sys
from threading import Lock
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "messenger")]
import test_mailbox_submit as fixture
import mailbox_deposit as bridge
import mailbox_journal as journal
import mailbox_submit
import messenger


class Tap:
    def __init__(self):
        self.live = True
        self.used = Lock()

    def consume(self):
        return self.used.acquire(False) and self.allowed()

    def allowed(self):
        return self.live


class AndroidDeposit(unittest.TestCase):
    def setUp(self):
        # Use the existing synthetic LXMF sender and reference node. RNS I/O
        # stays stubbed, the stamp, receive handler and journal run for real.
        self.f = f = fixture.MailboxSubmit()
        self.addCleanup(f.doCleanups)
        f.setUp()
        router = f.inbox.router
        router.stamp_gen_lock, router.outbound_processing_lock = Lock(), Lock()
        router.pending_outbound, router.pending_deferred_stamps = [], {}
        self.runtime = NS(_radio=None, status=Mock())
        self.enterContext(patch.dict(sys.modules, radio_runtime=self.runtime))
        self.addCleanup(self.runtime.status.assert_not_called)
        self.direct = self.enterContext(patch.object(messenger, "send"))
        self.addCleanup(self.direct.assert_not_called)
        self.ids = f.local.hash.hex(), f.peer.hash.hex(), f.node.hash.hex()
        self.text = "Synthetic private ☃\nSecond line"

    def call(self, action="leave", **overrides):
        own, peer, node = self.ids
        args = dict(own=own, peer=peer, node=node, text=self.text if action == "leave" else "",
                    marker="", foreground=Tap(), seconds=90.)
        args.update(overrides)
        reply = bridge.dispatch(action, *args.values())
        for value in (*self.ids, self.text, str(self.f.root)):
            self.assertNotIn(value, reply)
        data = json.loads(reply)
        self.assertEqual(reply, json.dumps(data, separators=(",", ":")))
        return data

    def radio(self):
        radio = self.runtime._radio = self.f.via
        radio.port, radio.reconnects = object(), 3
        radio.heard, radio._elapsed, radio.retry_until = 10, lambda: 11, 0
        return radio

    def test_inspect_never_submits_and_consumes_the_tap(self):
        tap = Tap()
        self.assertEqual(self.call("inspect", foreground=tap), dict(status="review", marker=None, retryable=False))
        self.assertEqual(self.call(foreground=tap), dict(status="invalid_grant", handed_over=False))
        self.assertFalse(self.f.links)
        self.assertFalse(self.f.routes.called)

    def test_radio_leave_exactly_once(self):
        self.radio()
        tap = Tap()
        self.assertEqual(self.call(foreground=tap), dict(status="accepted", handed_over=True))
        self.assertEqual(self.call(foreground=tap)["status"], "invalid_grant")
        self.assertEqual(len(self.f.sent), 1)
        self.assertEqual([m[0] for m in self.f.stored()], [self.text])
        self.assertEqual(self.f.inbox.rows, [])
        self.assertIsNone(self.f.marker())

    def test_ambiguous_deposit_stays_blocked_until_separate_exact_resolution(self):
        self.f.packet = "expired"
        self.assertEqual(self.call(), dict(status="no_receipt", handed_over=True))
        review = self.call("inspect")
        token = review["marker"]
        self.assertRegex(token, "^[a-f0-9]{64}$")
        self.assertEqual(token, self.f.marker())
        self.assertEqual(self.call(text="different")["status"], "unresolved")
        self.assertEqual(self.call("resolve", marker="0"*64), dict(status="unknown"))
        self.assertEqual(self.call("resolve", marker=token, peer=self.f.other.hash.hex()), dict(status="unknown"))
        self.assertEqual(self.f.marker(), token)
        self.assertEqual(self.call("resolve", marker=token), dict(status="resolved"))
        self.assertIsNone(self.f.marker())
        self.assertEqual(len(self.f.sent), 1)

    def test_shape_grants_and_scope(self):
        for bad in (dict(seconds=0), dict(seconds=-1), dict(seconds=True), dict(seconds=181),
                    dict(seconds=float("inf")), dict(seconds=float("nan")), dict(seconds="120"),
                    dict(foreground=None), dict(foreground=NS(allowed=lambda: True)),
                    dict(foreground=NS(consume=lambda: 1, allowed=lambda: True)),
                    dict(peer=self.ids[0]), dict(node=self.ids[1]), dict(own="A"*32),
                    dict(node="0"*31), dict(peer=b"x"*32), dict(marker="1"*64),
                    dict(text="\0"), dict(text=" "), dict(text=None), dict(text="🌊"*513)):
            self.assertEqual(self.call(**bad), dict(status="invalid_grant", handed_over=False))
        for action, args in (("inspect", dict(text=self.text)), ("inspect", dict(marker="a"*64)),
                             ("resolve", dict(marker="a"*64, text=self.text)), ("resolve", {}), ("other", {})):
            self.assertEqual(self.call(action, **args)["status"], "invalid_grant")
        self.assertFalse(self.f.links)
        self.assertIsNone(self.f.marker())

    def test_deadline_includes_validation_and_cannot_be_extended(self):
        t = [100.]
        tap = Tap()

        def elapsed():
            t[0] = 120.
            return True

        tap.consume = elapsed
        with patch.object(bridge, "_now", side_effect=lambda: t[0]), \
                patch.object(mailbox_submit, "approve", return_value=None) as approve:
            self.assertEqual(self.call(foreground=tap, seconds=180)["status"], "unavailable")
            self.assertEqual(approve.call_args.kwargs["seconds"], 160)
            t[0] = 100.
            self.assertEqual(self.call(foreground=tap, seconds=10)["status"], "cancelled")
            self.assertEqual(approve.call_count, 1)
        self.assertFalse(self.f.links)

    def test_missing_route_and_stale_profile(self):
        self.f.routes.return_value = False
        self.assertEqual(self.call()["status"], "unavailable")
        self.f.routes.return_value = True
        self.assertEqual(self.call(own=self.f.other.hash.hex())["status"], "profile_unavailable")
        self.f.inbox.history_blocked = True
        self.assertEqual(self.call("inspect")["status"], "profile_unavailable")
        self.assertFalse(self.f.links)

    def test_wrong_interface_or_stale_heartbeat(self):
        radio = self.radio()
        self.f.via = NS(online=True, detached=False)
        self.assertEqual(self.call()["status"], "unavailable")
        self.f.via = radio
        radio.heard = 5
        self.assertEqual(self.call()["status"], "cancelled")
        self.assertFalse(self.f.links)

    def test_link_replaced_or_tap_cancelled_before_preparation(self):
        radio = self.radio()
        original = mailbox_submit.approve
        tap = Tap()

        def moved(*args, **kwargs):
            result = original(*args, **kwargs)
            radio.port = object()
            return result

        with patch.object(mailbox_submit, "approve", side_effect=moved):
            self.assertEqual(self.call()["status"], "unavailable")
        tap.live = False
        self.assertFalse(self.call(foreground=tap)["handed_over"])
        self.assertFalse(self.f.links)

    def test_queued_direct_transfer_or_inflight_dispatch_blocks_leave(self):
        router = self.f.inbox.router
        for queue in (router.pending_outbound, self.f.inbox.rows):
            queue.append(dict(outgoing=True, state="queued", text="other", peer=self.f.other.hash.hex()))
            self.assertEqual(self.call()["status"], "busy")
            queue.clear()
        router.pending_deferred_stamps[0] = object()
        self.assertEqual(self.call()["status"], "busy")
        router.pending_deferred_stamps.clear()
        for lock in (router.outbound_processing_lock, router.stamp_gen_lock,
                     messenger._operations, bridge.mailbox_api._worker):
            with lock:
                self.assertEqual(self.call()["status"], "busy")
        self.f.inbox.rows.append(dict(outgoing=True, state="unconfirmed", text=self.text, peer=self.ids[1]))
        self.assertEqual(self.call()["status"], "unresolved")
        self.assertFalse(self.f.links)
        self.assertIsNone(self.f.marker())

    def test_unknowns_do_not_disclose_private_data_or_assert_non_delivery(self):
        with patch.object(mailbox_submit, "submit", side_effect=RuntimeError(self.text)):
            self.assertEqual(self.call(), dict(status="unknown"))
        with patch.object(mailbox_submit, "submit", return_value=NS(status=self.text, handed_over=True)):
            self.assertEqual(self.call(), dict(status="unknown"))
        with patch.object(mailbox_submit, "pending", return_value=self.text):
            self.assertEqual(self.call("inspect"), dict(status="storage_failed", handed_over=False))

    def unreadable_retry(self):
        saved = journal.Journal(self.f.root, handle=self.f.inbox.handle)
        token = saved.reserve(self.f.local.hash, self.f.peer.hash, self.f.node.hash,
                              b"x" * 32, b"unreadable retry payload")
        return saved, token

    def test_unreadable_retry_payload_keeps_valid_intent_clearable(self):
        _, token = self.unreadable_retry()
        self.assertEqual(self.call("inspect"), dict(status="review", marker=token, retryable=False))
        for action in ("review_retry", "retry"):
            self.assertEqual(self.call(action, marker=token), dict(status="unknown"))
        self.assertEqual(self.call("resolve", marker="0" * 64), dict(status="unknown"))
        self.assertEqual(self.call("resolve", marker=token, peer=self.f.other.hash.hex()),
                         dict(status="unknown"))
        self.assertEqual(self.f.marker(), token)
        self.assertFalse(self.f.links)
        self.assertFalse(self.f.routes.called)
        self.assertEqual(self.call("resolve", marker=token), dict(status="resolved"))
        self.assertIsNone(self.f.marker())
        self.assertEqual(self.call("inspect"), dict(status="review", marker=None, retryable=False))

    def test_corrupt_parent_journal_does_not_offer_clear(self):
        saved, token = self.unreadable_retry()
        damaged = bytearray(saved.file.read_bytes())
        damaged[-1] ^= 1
        saved.file.write_bytes(damaged)
        self.assertEqual(self.call("inspect"), dict(status="storage_failed", handed_over=False))
        self.assertEqual(self.call("resolve", marker=token), dict(status="unknown"))
        self.assertEqual(saved.file.read_bytes(), damaged)
        self.assertFalse(self.f.links)
        self.assertFalse(self.f.routes.called)

    def test_parent_damage_during_retry_review_still_fails_closed(self):
        saved, _ = self.unreadable_retry()
        original = mailbox_submit.review_retry

        def damage(*args):
            raw = bytearray(saved.file.read_bytes())
            raw[-1] ^= 1
            saved.file.write_bytes(raw)
            return original(*args)

        with patch.object(mailbox_submit, "review_retry", side_effect=damage):
            self.assertEqual(self.call("inspect"), dict(status="storage_failed", handed_over=False))
        self.assertFalse(self.f.links)
        self.assertFalse(self.f.routes.called)

    def test_replaced_intent_during_failed_review_is_not_clearable_as_old(self):
        saved, token = self.unreadable_retry()
        original = mailbox_submit.review_retry

        def replace(*args):
            try:
                return original(*args)
            except journal.JournalError:
                scope = self.f.local.hash, self.f.peer.hash, self.f.node.hash
                self.assertTrue(saved.resolve(*scope, token))
                saved.reserve(*scope, b"y" * 32, b"new unreadable retry")
                raise

        with patch.object(mailbox_submit, "review_retry", side_effect=replace):
            self.assertEqual(self.call("inspect"), dict(status="storage_failed", handed_over=False))
        replacement = self.f.marker()
        self.assertNotEqual(replacement, token)
        self.assertEqual(self.call("resolve", marker=token), dict(status="unknown"))
        self.assertEqual(self.f.marker(), replacement)
        self.assertEqual(self.call("inspect"), dict(status="review", marker=replacement, retryable=False))
        self.assertFalse(self.f.links)
        self.assertFalse(self.f.routes.called)


if __name__ == "__main__":
    unittest.main()
