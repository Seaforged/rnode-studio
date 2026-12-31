"""Android bridge tests with synthetic session state and no transport."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import RNS
import mailbox_api as api
import mailbox_sync as sync
import messenger


class MailboxApi(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.args = dict(recipient="a"*32, sender="b"*32, node="c"*32,
                         foreground=NS(allowed=Mock(return_value=True)))
        self.addresses = tuple(bytes.fromhex(self.args[k]) for k in ("recipient", "sender", "node"))
        local = NS(hash=self.addresses[0], identity=object(), direction=RNS.Destination.IN,
                   type=RNS.Destination.SINGLE)
        self.inbox = NS(dest=local, stopped=False, closing=Event(), storage_error=False, history_blocked=False,
                        handle=NS(closed=False), _online=lambda: True)
        self.runtime = NS(_radio=None, status=Mock())
        stack.enter_context(patch.dict(sys.modules, radio_runtime=self.runtime))
        stack.enter_context(patch.object(messenger, "_session", self.inbox))
        stack.enter_context(patch.object(api, "_pending", None))
        self.real_fetch = sync.check_mailbox
        self.fetch = stack.enter_context(patch.object(sync, "check_mailbox",
                                                      return_value=sync.FetchResult("empty")))
        link = stack.enter_context(patch.object(RNS, "Link"))
        discovery = stack.enter_context(patch.object(RNS.Transport, "request_path"))
        self.addCleanup(link.assert_not_called)
        self.addCleanup(discovery.assert_not_called)
        self.addCleanup(self.runtime.status.assert_not_called)
        self.page = sync.Continuation(*self.addresses, (b"x"*32,))
        self.partial = sync.FetchResult("partial", 4, 3, 1, 0, self.page)

    def check(self, **changes):
        return json.loads(api.check(**{**self.args, **changes}))

    def radio(self):
        self.runtime._radio = NS(port=object(), reconnects=2, online=True, detached=False,
                                 retry_until=0, heard=11, _elapsed=lambda: 12)
        return self.runtime._radio

    def test_positional_bridge_and_no_implicit_cleanup(self):
        self.assertEqual(self.check(), dict(ok=True, status="empty", listed=0, requested=0,
                                            verified=0, cleanup_attempted=0, more=False))
        self.fetch.assert_called_once()
        args, kw = self.fetch.call_args
        self.assertEqual(args, (self.inbox,))
        self.assertIs(kw["request_cleanup"], False)
        self.assertIsNone(kw["page"])
        self.assertEqual(tuple(kw[k] for k in ("recipient", "sender", "node")), self.addresses)
        self.assertTrue(kw["cancel"].is_set())
        self.assertFalse(kw["approved"]())
        self.fetch.return_value = sync.FetchResult("verified", 1, 1, 1, 1)
        result = json.loads(api.check("a"*32, "b"*32, "c"*32, True, self.args["foreground"], False))
        self.assertIs(self.fetch.call_args.kwargs["request_cleanup"], True)
        self.assertEqual(result["cleanup_attempted"], 1)

    def test_save_unconfirmed_is_a_failure(self):
        self.fetch.return_value = sync.FetchResult("save_unconfirmed", 4, 3, 1)
        self.assertEqual(self.check(cleanup=True), dict(ok=False, status="save_unconfirmed",
                         listed=4, requested=3, verified=1, cleanup_attempted=0, more=False))

    def test_strict_grant(self):
        for key in ("recipient", "sender", "node"):
            for bad in (None, "A"*32, "a"*31, "é"*32, b"x"*16, "a"*32+"\n", " "+"b"*32):
                self.assertEqual(self.check(**{key: bad})["status"], "invalid_grant")
        for bad in (dict(sender="a"*32), dict(node="b"*32), dict(foreground=None),
                    dict(foreground=NS(allowed=True)), dict(cleanup=1), dict(cleanup="false"),
                    dict(next_page=0)):
            self.assertEqual(self.check(**bad)["status"], "invalid_grant")
        self.fetch.assert_not_called()

    def test_profile_binding_before_sync(self):
        self.assertEqual(self.check(recipient="d"*32)["status"], "profile_unavailable")
        self.inbox.stopped = True
        self.assertEqual(self.check()["status"], "profile_unavailable")
        with patch.object(messenger, "_session", None):
            self.assertEqual(self.check()["status"], "profile_unavailable")
        self.fetch.assert_not_called()

    def test_profile_switch_at_return_invalidates_continuation(self):
        def switch(inbox, **kw):
            messenger._session = NS(**vars(inbox))
            return self.partial

        self.fetch.side_effect = switch
        result = self.check()
        self.assertEqual(result["status"], "profile_unavailable")
        self.assertFalse(result["more"])
        self.assertEqual(self.check(next_page=True)["status"], "invalid_page")
        self.fetch.assert_called_once()

    def test_actual_sync_requires_cached_sender_and_pinned_node(self):
        self.fetch.side_effect = self.real_fetch
        peer, node = object(), object()
        known = dict(zip(self.addresses, (self.inbox.dest.identity, peer, node)))

        def matches(identity, aspect, address):
            return identity is known[address] and aspect == (
                "propagation" if address == self.addresses[2] else "delivery")

        with patch.object(sync, "_matches", side_effect=matches), \
                patch.object(RNS.Identity, "recall", side_effect=[node, None, peer]) as recall:
            self.assertEqual(self.check()["status"], "unavailable")
            self.assertEqual(self.check()["status"], "unavailable")
            self.assertEqual(recall.call_args_list, [call(self.addresses[i], _no_use=True)
                                                     for i in (2, 1, 2)])

    def test_closed_or_throwing_grant_never_starts(self):
        for value in (1, False, None, RuntimeError("private")):
            result = self.check(foreground=NS(allowed=Mock(side_effect=[value])))
            self.assertEqual(result["status"], "cancelled")
            self.assertFalse(result["ok"])
        self.fetch.assert_not_called()

    def test_cancellation_is_permanent_and_preserves_attempt_counts(self):
        def revoke(inbox, *, approved, cancel, **kw):
            self.args["foreground"].allowed.return_value = False
            self.assertFalse(approved())
            self.args["foreground"].allowed.return_value = True
            self.assertTrue(cancel.is_set())
            self.assertFalse(approved())
            return sync.FetchResult("cancelled", 1, 1, 1, 1)

        self.fetch.side_effect = revoke
        self.assertEqual(self.check(cleanup=True), dict(ok=False, status="cancelled", listed=1,
                         requested=1, verified=1, cleanup_attempted=1, more=False))

    def test_manual_page_is_single_use_and_never_serialized(self):
        self.fetch.return_value = self.partial
        self.assertEqual(self.check(), dict(ok=True, status="partial", listed=4, requested=3,
                                            verified=1, cleanup_attempted=0, more=True))
        self.fetch.assert_called_once()
        self.fetch.return_value = sync.FetchResult("end_of_list")
        result = self.check(next_page=True, foreground=NS(allowed=lambda: True))
        self.assertTrue(result["ok"])
        self.assertFalse(result["more"])
        self.assertIs(self.fetch.call_args.kwargs["page"], self.page)
        self.assertEqual(self.check(next_page=True)["status"], "invalid_page")
        self.assertEqual(self.fetch.call_count, 2)

    def test_page_scope_and_cancellation(self):
        self.fetch.return_value = self.partial
        for change in (dict(sender="d"*32), dict(node="e"*32), dict(cleanup=True),
                       dict(foreground=NS(allowed=lambda: False))):
            self.assertTrue(self.check()["more"])
            self.assertFalse(self.check(next_page=True, **change)["ok"])
            self.assertEqual(self.check(next_page=True)["status"], "invalid_page")
        self.assertTrue(self.check()["more"])
        with patch.object(messenger, "_session", NS(**vars(self.inbox))):
            self.assertEqual(self.check(next_page=True)["status"], "invalid_page")
        radio = self.radio()
        self.assertTrue(self.check()["more"])
        radio.reconnects += 1
        self.assertEqual(self.check(next_page=True)["status"], "invalid_page")

    def test_radio_heartbeat_and_connection_required_without_recovery(self):
        radio = self.radio()
        for change in (dict(heard=6), dict(heard=13), dict(heard=0), dict(port=None),
                       dict(retry_until=60), dict(detached=True), dict(online=False)):
            with patch.multiple(radio, **change):
                self.assertEqual(self.check()["status"], "cancelled")
        self.fetch.assert_not_called()
        for heard in (6.001, 12):
            radio.heard = heard
            self.assertTrue(self.check()["ok"])

    def test_radio_loss_or_replacement_revokes_even_a_late_result(self):
        for change in (dict(port=object()), dict(reconnects=3), dict(heard=1),
                       dict(online=False), dict(detached=True), dict(retry_until=60), None):
            radio = self.radio()

            def revoke(inbox, *, approved, **kw):
                self.assertTrue(approved())
                if change is None:
                    self.runtime._radio = NS(**vars(radio))
                else:
                    vars(radio).update(change)
                self.assertFalse(approved())
                return self.partial

            self.fetch.side_effect = revoke
            result = self.check()
            self.assertEqual(result["status"], "cancelled")
            self.assertFalse(result["more"])
            self.assertFalse(self.check(next_page=True)["ok"])

    def test_busy_never_queues_and_network_wait_holds_no_messenger_lock(self):
        def observe():
            for lock in (messenger._actions, messenger._lock):
                self.assertTrue(lock.acquire(blocking=False))
                lock.release()
            return self.check()["status"]

        def fetch(inbox, **kw):
            with ThreadPoolExecutor(max_workers=1) as other:
                self.assertEqual(other.submit(observe).result(timeout=2), "busy")
            return sync.FetchResult("empty")

        self.fetch.side_effect = fetch
        self.assertTrue(self.check()["ok"])
        self.fetch.assert_called_once()

    def test_exceptions_do_not_escape_or_leak(self):
        self.fetch.side_effect = [RuntimeError("private"), sync.FetchResult("private"),
                                  sync.FetchResult("verified", listed="private")]
        for _ in range(3):
            self.assertEqual(self.check(), dict(ok=False, status="error", listed=0, requested=0,
                                                verified=0, cleanup_attempted=0, more=False))


if __name__ == "__main__":
    unittest.main()
