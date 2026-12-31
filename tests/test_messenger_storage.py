"""Storage failures around Send and Stop, alone, with late LXMF callbacks and with shutdown.
Temporary profiles, the pinned LXMF packing and callbacks, a router that never transmits. No network."""
import errno
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parent / "messenger"), str(here)]
import LXMF
import RNS
import messenger as m
import test_delivery_edges as edges  # its fixture only: a module attribute, so its tests are not collected here

UNSAVED_STOP = "Stopped with unsaved history. Check storage before restarting."
UNVERIFIED_STOP = "Stopped with unverified history. Check storage before restarting."
INCOMPLETE_STOP = "Shutdown incomplete. Check message history after reopening."
REFUSED = "Message not sent. Could not save history. Check storage and retry."


def shown(rows):
    return [(row["text"], row["state"]) for row in rows]


class StorageTests(unittest.TestCase):
    _setup_inbox = edges.DeliveryEdges._setup_inbox
    _lost_proof = edges.DeliveryEdges._lost_proof

    def setUp(self):
        self.writes = []
        write = m._write

        def guarded(path, data):  # the profile's disk, full while self.full is set
            self.writes.append(path.name)
            if self.full:
                raise OSError(errno.ENOSPC, "private detail")
            write(path, data)

        change = patch.object(m, "_write", guarded)
        change.start()
        self.addCleanup(change.stop)
        self.fresh()

    def fresh(self):
        self.full = False  # a failed subtest must not leave the next one's disk full
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self._setup_inbox(Path(temp.name))

    def disk(self):
        return shown(json.loads(self.inbox.file.read_bytes())["rows"]) if self.inbox.file.exists() else []

    def sent(self, text):
        result = json.loads(m.send(self.address.hex(), text))
        self.assertTrue(result["ok"], result)
        self.assertNotIn("warning", result)
        return self.inbox.router.pending_outbound[-1]

    def stop(self, router=None, transport=None):
        with patch.object(self.inbox.router, "exit_handler", side_effect=router) as first, \
                patch.object(RNS.Reticulum, "exit_handler", side_effect=transport) as second:
            result = json.loads(m.shutdown())
        first.assert_called_once_with()
        second.assert_called_once_with()
        self.assertNotIn("private", json.dumps(result))
        return result

    def send_during_proof(self, earlier, text="next"):
        """The disk fills, then the earlier message's proof arrives on another thread while LXMF takes this one."""
        dispatch, done = self.inbox.router.handle_outbound, []

        def handoff(msg):
            self.full = True
            earlier.state = LXMF.LXMessage.DELIVERED
            worker = threading.Thread(target=earlier._LXMessage__delivery_callback, args=(earlier,))
            worker.start()
            worker.join(timeout=2)
            done.append(not worker.is_alive())  # Send holds no history lock while LXMF takes a message
            dispatch(msg)

        with patch.object(self.inbox.router, "handle_outbound", handoff):
            result = json.loads(m.send(self.address.hex(), text))
        self.assertEqual(done, [True])
        self.assertTrue(result["ok"], result)
        self.assertNotIn("error", result)
        self.assertIn("before resending", result["warning"])
        return result

    # G1: Stop tries both exit handlers and the final save, and reports a failed cleanup beside the history state.

    def test_stop_keeps_a_failed_cleanup_beside_every_history_state(self):
        raised = ((None, None), (ValueError("private peer"), None), (None, RuntimeError("private transport")),
                  (ValueError("private peer"), RuntimeError("private transport")))
        for history in ("saved", "recovered", "unsaved", "unverified"):
            for router, transport in raised:
                with self.subTest(history=history, router=router, transport=transport):
                    self.fresh()
                    self.full = history != "saved"
                    self.inbox.add("a"*64, self.address, "arrival", False)
                    self.full = history in ("unsaved", "unverified")
                    self.inbox.history_blocked = history == "unverified"  # a mailbox commit left unconfirmed
                    del self.writes[:]
                    expected = (dict(ok=True) if history in ("saved", "recovered") else
                                dict(ok=False, history=history, error=UNSAVED_STOP if history == "unsaved"
                                     else UNVERIFIED_STOP))
                    if router or transport:
                        expected.update(ok=False, cleanup="failed")
                        expected.setdefault("error", INCOMPLETE_STOP)
                    self.assertEqual(self.stop(router, transport), expected)
                    # One final save for history held only in memory. Never one over a blocked history.
                    self.assertEqual(len(self.writes), dict(saved=0, recovered=1, unsaved=1, unverified=0)[history])
                    self.assertEqual(self.disk(), [("arrival", "received")] if history in ("saved", "recovered")
                                     else [])

    def test_stop_records_a_proof_that_arrives_during_cleanup(self):
        for storage in ("saving works", "disk full"):
            with self.subTest(storage=storage):
                self.fresh()
                msg, done = self.sent("earlier"), []

                def proof():  # LXMF can still settle a message while its router stops
                    self.full = storage == "disk full"
                    msg.state = LXMF.LXMessage.DELIVERED
                    worker = threading.Thread(target=msg._LXMessage__delivery_callback, args=(msg,))
                    worker.start()
                    worker.join(timeout=2)
                    done.append(not worker.is_alive())

                result = self.stop(router=proof, transport=RuntimeError("private transport"))
                self.assertEqual(done, [True])
                self.assertEqual(shown(self.inbox.rows), [("earlier", "delivered")])
                if storage == "disk full":
                    self.assertEqual(result, dict(ok=False, history="unsaved", cleanup="failed", error=UNSAVED_STOP))
                    self.assertEqual(self.disk(), [("earlier", "queued")])
                else:
                    self.assertEqual(result, dict(ok=False, cleanup="failed", error=INCOMPLETE_STOP))
                    self.assertEqual(self.disk(), [("earlier", "delivered")])

    # G2: an accepted send whose rows memory changed after the last save says so.

    def test_accepted_send_says_its_rows_are_unsaved(self):
        earlier = self.sent("earlier")
        result = self.send_during_proof(earlier)
        self.assertEqual(result.get("history"), "unsaved")
        # The proof is kept, so the stronger state shows, but only memory has it.
        self.assertEqual(shown(result["messages"]), [("earlier", "delivered"), ("next", "queued")])
        first, second = result["messages"]
        self.assertEqual(result["history_rows"]["by_id"], {
            first["id"]: dict(state="delivered", storage="different"),
            second["id"]: dict(state="queued", storage="matched")})
        self.assertEqual(self.disk(), [("earlier", "queued"), ("next", "queued")])
        status = json.loads(m.status())
        self.assertEqual((status["ok"], status.get("history"), status["error"]), (False, "unsaved", m._UNSAVED))
        self.assertEqual(shown(status["messages"]), shown(result["messages"]))
        self.full = False
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertEqual(self.disk(), [("earlier", "delivered"), ("next", "queued")])
        # LXMF has each message once. Nothing was resent.
        self.assertEqual([msg.hash.hex() for msg in self.inbox.router.pending_outbound],
                         [row["id"] for row in result["messages"]])

    def test_late_callbacks_after_an_unsaved_handoff(self):
        earlier = self.sent("earlier")
        self.assertEqual(self.send_during_proof(earlier).get("history"), "unsaved")
        following = self.inbox.router.pending_outbound[-1]
        # Still full: the new message's proof arrives, and a late failure cannot weaken the earlier proof.
        following.state = LXMF.LXMessage.DELIVERED
        following._LXMessage__delivery_callback(following)
        earlier.state = LXMF.LXMessage.FAILED
        earlier.failed_callback(earlier)
        status = json.loads(m.status())
        self.assertEqual((status["ok"], status.get("history")), (False, "unsaved"))
        self.assertEqual(shown(status["messages"]), [("earlier", "delivered"), ("next", "delivered")])
        self.assertEqual(self.disk(), [("earlier", "queued"), ("next", "queued")])
        self.full = False
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertEqual(self.disk(), [("earlier", "delivered"), ("next", "delivered")])

    def test_stop_after_an_unsaved_handoff(self):
        for storage in ("saving works", "disk full"):
            with self.subTest(storage=storage):
                self.fresh()
                earlier = self.sent("earlier")
                self.assertEqual(self.send_during_proof(earlier).get("history"), "unsaved")
                self.full = storage == "disk full"
                if self.full:
                    self.assertEqual(self.stop(), dict(ok=False, history="unsaved", error=UNSAVED_STOP))
                    self.assertEqual(self.disk(), [("earlier", "queued"), ("next", "queued")])
                else:
                    self.assertEqual(self.stop(), dict(ok=True))
                    self.assertEqual(self.disk(), [("earlier", "delivered"), ("next", "queued")])

    def test_accepted_send_reports_only_what_is_known_of_history(self):
        dispatch = self.inbox.router.handle_outbound

        def blocked(msg):
            dispatch(msg)
            with m._lock:  # a mailbox commit left unconfirmed, while saving also fails
                self.inbox.history_blocked = self.inbox.storage_error = True

        with patch.object(self.inbox.router, "handle_outbound", blocked):
            result = json.loads(m.send(self.address.hex(), "unverified"))
        self.assertTrue(result["ok"])
        self.assertIn("before resending", result["warning"])
        self.assertEqual(result.get("history"), "unverified")
        self.assertNotIn("messages", result)
        self.assertNotIn("history_rows", result)
        self.inbox.history_blocked = self.inbox.storage_error = False
        # A refresh that fails for another reason says nothing about history. Older clients see the same shape.
        with patch.object(self.inbox, "snapshot", side_effect=RuntimeError("private exception")):
            result = json.loads(m.send(self.address.hex(), "unknown"))
        self.assertTrue(result["ok"])
        self.assertIn("before resending", result["warning"])
        self.assertNotIn("history", result)
        self.assertNotIn("private", json.dumps(result))

    # G3: a first write that fails before dispatch leaves a storage failure the next status reports.

    def test_accepted_snapshot_reports_only_original_rows_after_rotation(self):
        dispatch = self.inbox.router.handle_outbound
        self.inbox.add("a"*64, self.address, "oldest", False)

        def rotate(msg):
            dispatch(msg)
            self.inbox.add("b"*64, self.address, "replaces oldest", False)
            self.full = True
            self.inbox.add("c"*64, self.address, "held only in memory", False)

        with patch.object(m, "MAX_HISTORY", 2), patch.object(self.inbox.router, "handle_outbound", rotate):
            reply = json.loads(m.send(self.address.hex(), "next"))
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["history"], "unsaved")
        self.assertEqual(shown(reply["messages"]), [("oldest", "received"), ("next", "queued")])
        sent_id = reply["messages"][1]["id"]
        self.assertEqual(reply["history_rows"]["by_id"], {
            "a"*64: dict(state="received", storage="absent"),
            sent_id: dict(state="queued", storage="matched")})
        self.assertEqual(self.disk(), [("next", "queued"), ("replaces oldest", "received")])
        self.assertEqual(len(self.inbox.router.pending_outbound), 1)

    def test_failed_evidence_read_preserves_acceptance_and_late_proof(self):
        earlier = self.sent("earlier")
        with patch.object(self.inbox, "_stored_rows", side_effect=OSError("private")) as read:
            reply = self.send_during_proof(earlier)
        read.assert_called_once_with()
        self.assertEqual(reply["history"], "unsaved")
        self.assertNotIn("private", json.dumps(reply))
        self.assertEqual([r["state"] for r in reply["messages"]], ["delivered", "queued"])
        self.assertEqual([row["storage"] for row in reply["history_rows"]["by_id"].values()],
                         ["unknown", "unknown"])
        self.assertEqual(len(self.inbox.router.pending_outbound), 2)
        self.full = False
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertEqual(self.disk(), [("earlier", "delivered"), ("next", "queued")])

    def test_refused_first_write_stays_reported_until_a_save_succeeds(self):
        self.inbox.add("a"*64, self.address, "earlier", False)
        saved = self.inbox.file.read_bytes()
        router, peer, ids = self.inbox.router, self.address.hex(), []
        pack = LXMF.LXMessage.pack

        def packed(msg, *args, **kwargs):
            pack(msg, *args, **kwargs)
            ids.append(msg.hash.hex())

        with patch.object(LXMF.LXMessage, "pack", packed):
            self.full = True
            self.assertEqual(json.loads(m.send(peer, "draft")), dict(ok=False, error=REFUSED))
            status = json.loads(m.status())
            self.assertEqual((status["ok"], status.get("history"), status.get("error")),
                             (False, "unsaved", m._UNSAVED))
            self.assertEqual(status["address"], self.inbox.dest.hash.hex())
            self.assertEqual(shown(status["messages"]), [("earlier", "received")])
            # The draft never reached LXMF, and neither it nor its ID stays in memory. The earlier rows are intact.
            self.assertEqual(router.pending_outbound, [])
            self.assertEqual(self.inbox.seen, ["a"*64])
            self.assertNotIn(ids[-1], [row["id"] for row in self.inbox.rows])
            self.assertEqual(self.inbox.file.read_bytes(), saved)
            # Free space alone is no success. Send stays refused until a write succeeds.
            for full in (True, False):
                self.full = full
                self.assertEqual(json.loads(m.send(peer, "draft")), dict(ok=False, error=m._UNSAVED))
            self.assertEqual(router.pending_outbound, [])
            self.assertTrue(json.loads(m.status())["ok"])
            self.assertFalse(self.inbox.storage_error)
            sent = json.loads(m.send(peer, "draft"))
        self.assertTrue(sent["ok"], sent)
        self.assertNotIn("warning", sent)
        msg, = router.pending_outbound
        ident = msg.hash.hex()
        self.assertEqual(self.inbox.seen, ["a"*64, ident])
        self.assertEqual([(row["text"], row["id"]) for row in self.inbox.rows if row["outgoing"]], [("draft", ident)])
        self.assertEqual(self.disk(), [("earlier", "received"), ("draft", "queued")])

    def test_retry_after_recovery_reuses_only_its_own_id(self):
        original = self._lost_proof()
        ident, peer, router = original.hash.hex(), self.address.hex(), self.inbox.router
        self.full = True
        self.assertEqual(json.loads(m.send(peer, "draft")), dict(ok=False, error=REFUSED))
        self.full = False
        with patch.object(router, "handle_outbound") as submit:
            for key in (ident, "0"*64):  # before a good status check, no ID is retried
                self.assertEqual(json.loads(m.send(peer, "manual retry", key)), dict(ok=False, error=m._UNSAVED))
            self.assertTrue(json.loads(m.status())["ok"])
            self.assertFalse(json.loads(m.send(peer, "manual retry", "0"*64))["ok"])
            submit.assert_not_called()
        result = json.loads(m.send(peer, "manual retry", ident))
        self.assertTrue(result["ok"], result)
        retry, = router.pending_outbound
        self.assertEqual((retry.hash, retry.timestamp), (original.hash, original.timestamp))
        self.assertEqual([(row["id"], row["state"]) for row in self.inbox.rows], [(ident, "queued")])

    def test_late_proof_after_a_refused_send(self):
        earlier, peer = self.sent("earlier"), self.address.hex()
        self.full = True
        self.assertEqual(json.loads(m.send(peer, "draft")), dict(ok=False, error=REFUSED))
        self.assertEqual(json.loads(m.status()).get("history"), "unsaved")
        earlier.state = LXMF.LXMessage.DELIVERED
        earlier._LXMessage__delivery_callback(earlier)
        earlier.state = LXMF.LXMessage.FAILED
        earlier.failed_callback(earlier)
        status = json.loads(m.status())
        self.assertEqual((status["ok"], status.get("history")), (False, "unsaved"))
        self.assertEqual(shown(status["messages"]), [("earlier", "delivered")])
        self.assertEqual(self.disk(), [("earlier", "queued")])
        self.full = False
        self.assertTrue(json.loads(m.status())["ok"])
        self.assertEqual(self.disk(), [("earlier", "delivered")])
        self.assertTrue(json.loads(m.send(peer, "draft"))["ok"])
        self.assertEqual(len(self.inbox.router.pending_outbound), 2)
        self.assertEqual(self.disk(), [("earlier", "delivered"), ("draft", "queued")])

    def test_stop_after_a_refused_send(self):
        cases = (("disk full", None, dict(ok=False, history="unsaved", error=UNSAVED_STOP)),
                 ("disk full", RuntimeError("private transport"),
                  dict(ok=False, history="unsaved", cleanup="failed", error=UNSAVED_STOP)),
                 ("saving works", None, dict(ok=True)))
        for storage, transport, expected in cases:
            with self.subTest(storage=storage, cleanup_raises=transport is not None):
                self.fresh()
                self.inbox.add("a"*64, self.address, "earlier", False)
                saved = self.inbox.file.read_bytes()
                self.full = True
                self.assertEqual(json.loads(m.send(self.address.hex(), "draft")), dict(ok=False, error=REFUSED))
                self.full = storage == "disk full"
                self.assertEqual(self.stop(transport=transport), expected)
                self.assertEqual(self.inbox.file.read_bytes(), saved)
                self.assertEqual(self.inbox.router.pending_outbound, [])


if __name__ == "__main__":
    unittest.main()
