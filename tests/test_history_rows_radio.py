"""Offline Android bridge checks for per-row history evidence."""
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as Object
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "messenger"), str(ROOT / "android/app/src/main/python")]
import radio_runtime as r


QUEUED, RECEIVED, PROOF = ("a" * 64, "b" * 64, "c" * 64)


def snapshot(*, accepted=False):
    messages = [dict(id=QUEUED, state="queued", outgoing=True),
                dict(id=RECEIVED, state="received", outgoing=False),
                dict(id=PROOF, state="delivered", outgoing=True)]
    by_id = {row["id"]: dict(state=row["state"], storage=storage)
             for row, storage in zip(messages, ("matched", "absent", "different"))}
    notice = dict(warning="Send status may be incomplete.") if accepted else dict(error="Cannot save history.")
    return dict(ok=accepted, history="unsaved", messages=messages, **notice,
                history_rows=dict(version=1, by_id=by_id))


class RadioHistoryRows(unittest.TestCase):
    def test_status_mixed_rows_and_late_proof_survive_detach(self):
        prior = snapshot()
        with patch.object(r, "_radio", Object(detached=True)), \
                patch.object(r.messenger, "status", return_value=json.dumps(prior)) as status:
            result = json.loads(r.status())
        status.assert_called_once_with()
        prior["connected"] = False
        prior["messages"][0]["state"] = "unconfirmed"
        prior["history_rows"]["by_id"][QUEUED] = dict(state="unconfirmed", storage="unknown")
        self.assertEqual(result, prior)

    def test_accepted_send_keeps_warning_with_or_without_counters(self):
        prior = snapshot(accepted=True)
        for available in (True, False):
            radio = Object(online=True, detached=False, retry_until=0)

            def report(port):
                port.retry_until = 100
                if not available:
                    raise OSError("private")
                return dict(reconnecting=False)

            with patch.object(r, "_radio", radio), patch.object(r, "_prep", Object(report=report)), \
                    patch.object(r.messenger, "send", return_value=json.dumps(prior)) as send, \
                    patch.object(r.messenger, "status") as status:
                result = json.loads(r.send("test", "synthetic", QUEUED))
            send.assert_called_once_with("test", "synthetic", retry_id=QUEUED)
            status.assert_not_called()
            self.assertTrue(radio.uncertain_send)
            expected = deepcopy(prior)
            expected["connected"] = False
            if available:
                expected["reconnecting"] = True
            expected["messages"][0]["state"] = "unconfirmed"
            expected["history_rows"]["by_id"][QUEUED] = dict(state="unconfirmed", storage="unknown")
            self.assertEqual(result, expected)

    def test_projection_does_not_mutate_source_or_assert_any_storage_outcome(self):
        for token in ("matched", "different", "absent", "unknown"):
            prior = snapshot()
            prior["history_rows"]["by_id"][QUEUED]["storage"] = token
            original = deepcopy(prior)
            with patch.object(r, "_radio", Object(retry_until=1)):
                result = json.loads(r._radio_reply(prior))
            self.assertEqual(prior, original)
            self.assertEqual(result["history_rows"]["by_id"][QUEUED],
                             dict(state="unconfirmed", storage="unknown"))

    def test_missing_metadata_stays_missing(self):
        prior = snapshot()
        del prior["history_rows"]["by_id"][QUEUED]
        with patch.object(r, "_radio", Object(detached=True)):
            partial = json.loads(r._report(json.dumps(prior)))
            self.assertEqual(partial["history_rows"], prior["history_rows"])
            del prior["history_rows"]
            legacy = json.loads(r._report(json.dumps(prior)))
            self.assertNotIn("history_rows", legacy)
            self.assertEqual(legacy["messages"][0]["state"], "unconfirmed")

    def test_invalid_evidence_cannot_be_repaired_by_projection(self):
        prior = snapshot(accepted=True)
        entry = dict(state="queued", storage="matched")
        for invalid in (None, [], {}, dict(version=1, by_id=[]), dict(version=True, by_id={}),
                        dict(version=1.0, by_id={}), dict(version=2, by_id={}),
                        dict(version=1, by_id={}, other=True),
                        dict(version=1, by_id={QUEUED.upper(): entry}),
                        dict(version=1, by_id={"d" * 64: entry}),
                        dict(version=1, by_id={QUEUED: []}),
                        dict(version=1, by_id={QUEUED: dict(entry, other=True)}),
                        dict(version=1, by_id={QUEUED: dict(entry, storage=[])}),
                        dict(version=1, by_id={QUEUED: dict(entry, state="unconfirmed")}),
                        dict(version=1, by_id={QUEUED: entry, RECEIVED: entry})):
            prior["history_rows"] = invalid
            with patch.object(r, "_radio", Object(detached=True)):
                result = json.loads(r._report(json.dumps(prior)))
            self.assertNotIn("history_rows", result)
            self.assertTrue(result["ok"])
            self.assertEqual(result["history"], "unsaved")
            self.assertEqual(result["warning"], prior["warning"])
            self.assertEqual(result["messages"][0]["state"], "unconfirmed")

    def test_duplicate_or_invalid_ids_and_oversized_map(self):
        prior = snapshot()
        with patch.object(r, "_radio", None):
            for bad in (QUEUED, "A" * 64, "g" * 64, "a" * 63, []):
                prior["messages"][1]["id"] = bad
                prior["history_rows"]["by_id"] = {QUEUED: dict(state="queued", storage="matched")}
                self.assertNotIn("history_rows", json.loads(r._report(json.dumps(prior))))
            for count in (200, 201):
                rows = [dict(id=f"{i:064x}", state="queued", outgoing=True) for i in range(count)]
                prior["messages"] = rows
                prior["history_rows"]["by_id"] = {row["id"]: dict(state="queued", storage="matched")
                                                  for row in rows}
                result = json.loads(r._report(json.dumps(prior)))
                self.assertEqual("history_rows" in result, count == 200)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], prior["error"])
                if count == 200:
                    with patch.object(r, "_radio", Object(detached=True)):
                        projected = json.loads(r._report(json.dumps(prior)))
                    self.assertEqual(projected["history_rows"]["by_id"], {
                        row["id"]: dict(state="unconfirmed", storage="unknown") for row in rows})
                    self.assertEqual(projected["error"], prior["error"])

    def test_invalid_message_shape_keeps_submission_and_global_failure(self):
        prior = snapshot(accepted=True)
        for invalid in (None, {}, [None], [{}], [dict(id=[], outgoing=True, state="queued")]):
            radio = Object(online=True, detached=True)
            prior["messages"] = invalid
            with patch.object(r, "_radio", radio), patch.object(r, "_prep", None), \
                    patch.object(r.messenger, "send", return_value=json.dumps(prior)) as send:
                result = json.loads(r.send("test", "synthetic"))
            send.assert_called_once_with("test", "synthetic")
            self.assertNotIn("history_rows", result)
            self.assertTrue(result["ok"])
            self.assertEqual(result["history"], "unsaved")
            self.assertEqual(result["warning"], prior["warning"])

    def test_evidence_only_on_failed_status_or_accepted_incomplete_send(self):
        with patch.object(r, "_radio", None), patch.object(r, "_prep", None):
            for accepted in (True, False):
                prior = snapshot(accepted=accepted)
                self.assertEqual(json.loads(r._report(json.dumps(prior))), prior)
                for history in ("unverified", None):
                    other = dict(prior, history=history)
                    self.assertNotIn("history_rows", json.loads(r._report(json.dumps(other))))
            complete = snapshot(accepted=True)
            del complete["warning"]
            self.assertNotIn("history_rows", json.loads(r._report(json.dumps(complete))))


if __name__ == "__main__":
    unittest.main()
