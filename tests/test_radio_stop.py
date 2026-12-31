"""Shutdown and interrupted Send over the Android Python bridge, no hardware."""
from pathlib import Path
from types import SimpleNamespace as NS
import json
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"messenger"), str(ROOT/"android/app/src/main/python")]
import radio_runtime as r


class RadioShutdown(unittest.TestCase):
    def run_stop(self, reply, *, stuck=False, detach_failure=False, standby=False):
        prep = NS(stop=Mock(side_effect=RuntimeError("private") if stuck else None))
        radio = NS(standby=standby, detach=Mock(side_effect=OSError("private") if detach_failure else None))
        with patch.object(r, "_prep", prep), patch.object(r, "_radio", radio), \
                patch.object(r.messenger, "shutdown", return_value=reply) as shutdown:
            result = json.loads(r.shutdown())
        prep.stop.assert_called_once_with()
        radio.detach.assert_called_once_with()
        shutdown.assert_called_once_with()
        self.assertNotIn("private", str(result))
        return result

    def test_combined_failures_keep_both_warnings_and_standby(self):
        for history in ("unsaved", "unverified"):
            for standby in (False, True):
                for cleanup in (None, "failed"):
                    prior = dict(ok=False, history=history, error="History problem.")
                    if cleanup:
                        prior["cleanup"] = cleanup
                    result = self.run_stop(json.dumps(prior), stuck=True, standby=standby)
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["history"], history)
                    self.assertEqual(result.get("cleanup"), cleanup)
                    self.assertIn("History problem.", result["error"])
                    self.assertIn("stamp preparation", result["error"])
                    self.assertIs(result["standby_confirmed"], standby)

    def test_detach_failure_preserves_engine_result_and_does_not_claim_standby(self):
        for prior in [dict(ok=True), dict(ok=False, history="unsaved", error="History problem.")]:
            result = self.run_stop(json.dumps(prior), detach_failure=True, standby=True)
            self.assertFalse(result["ok"])
            self.assertFalse(result["standby_confirmed"])
            self.assertEqual(result["cleanup"], "failed")
            self.assertEqual(result.get("history"), prior.get("history"))
            self.assertIn(prior.get("error", "Shutdown incomplete"), result["error"])

    def test_invalid_stop_reply_keeps_cleanup_and_standby_separate(self):
        for raw in ("missing", "null", "{}", "[]", '{"ok":"yes"}'):
            result = self.run_stop(raw, standby=True)
            self.assertFalse(result["ok"])
            self.assertTrue(result["standby_confirmed"])
            self.assertEqual(result["cleanup"], "failed")
            self.assertNotIn("history", result)

    def test_startup_cleanup_keeps_bluetooth_denial_and_storage_error(self):
        bridge = NS(write=Mock(side_effect=OSError("private")), writeNotPermitted=lambda: True,
                    close=Mock())
        for state in ("unsaved", "unverified"):
            failure = json.dumps(dict(ok=False, history=state, cleanup="failed", error="private"))
            def init(port):
                port.online = port.detached = False
                port.rxb = port.txb = port.frxb = 0
            with patch.object(r.Interface, "__init__", init), \
                    patch.object(r, "_start_inbox", return_value='{"ok":true}'), \
                    patch.object(r.messenger, "shutdown", return_value=failure) as end, \
                    patch.object(r, "_radio", None):
                reply = json.loads(r.start_radio("unused", "Test", bridge, 915000000, 125000, 7, 5, 13))
            end.assert_called_once_with()
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["history"], state)
            self.assertEqual(reply["cleanup"], "failed")
            for expected in ("status 3", "No radio settings", "Shutdown incomplete", state):
                self.assertIn(expected, reply["error"])
            self.assertNotIn("private", str(reply))
        self.assertEqual(bridge.write.call_count, 2)
        self.assertEqual(bridge.close.call_count, 2)

    def test_failed_setup_does_not_conflate_history_with_the_board(self):
        for standby in (True, False):
            for history in ("unsaved", "unverified"):
                radio = NS(changed=True, claimed=True, standby=standby)
                engine = json.dumps(dict(ok=False, history=history, cleanup="failed"))
                with patch.object(r.messenger, "shutdown", return_value=engine) as close:
                    raw = r._failed_start("Connection failed.")
                    result = json.loads(r._startup(raw, direct=True, radio=radio))
                close.assert_called_once_with()
                self.assertEqual(result["history"], history)
                self.assertEqual(result["cleanup"], "failed")
                self.assertIs(result["standby_confirmed"], standby)
                self.assertIn("Radio standby confirmed" if standby else "Radio off not confirmed", result["error"])

    def test_offline_preparation_retains_history_failure(self):
        with patch.object(r, "_start_inbox", return_value='{"ok":true}'), \
                patch.object(r.RNS.Transport, "interfaces", [object()]), \
                patch.object(r.messenger, "shutdown", return_value='{"ok":false,"history":"unsaved"}') as end:
            reply = json.loads(r.prepare("unused", "Test"))
        end.assert_called_once_with()
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["history"], "unsaved")
        self.assertNotIn("cleanup", reply)
        self.assertIn("empty interface", reply["error"])
        self.assertIn("unsaved", reply["error"])

    def test_legacy_success_and_clean_reopen_remain_unchanged(self):
        self.assertEqual(self.run_stop('{"ok":true}', standby=True), dict(ok=True, standby_confirmed=True))
        self.assertEqual(self.run_stop('{"ok":false,"error":"Storage error."}'),
                         dict(ok=False, error="Storage error.", standby_confirmed=False))

    def test_interrupted_reply_does_not_send_again_or_hide_storage_warning(self):
        for accepted, history in [(True, "unsaved"), (True, "unverified"), (False, "unsaved")]:
            radio = NS(online=True, detached=False, retry_until=0, uncertain_send=False)
            reply = dict(ok=accepted, history=history)
            if accepted:
                reply.update(warning="Delivery uncertain.", messages=[dict(outgoing=True, state="queued")])
            else:
                reply["error"] = "Message not sent."
            def invoke(*args):
                radio.online, radio.retry_until = False, 100
                return json.dumps(reply)
            prep = NS(report=Mock(side_effect=OSError("private")))
            with patch.object(r, "_radio", radio), patch.object(r, "_prep", prep), \
                    patch.object(r.messenger, "send", side_effect=invoke) as send:
                result = json.loads(r.send("test", "synthetic"))
            send.assert_called_once_with("test", "synthetic")
            self.assertIs(result["ok"], accepted)
            self.assertEqual(result["history"], history)
            self.assertIs(radio.uncertain_send, accepted)
            self.assertFalse(result["connected"])
            if accepted:
                self.assertEqual(result["messages"][0]["state"], "unconfirmed")
            else:
                self.assertEqual(result["error"], reply["error"])
                self.assertNotIn("messages", result)


if __name__ == "__main__":
    unittest.main()
