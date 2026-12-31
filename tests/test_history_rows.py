"""One local readback per failed reply. No radio, real profiles or disk filling."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import messenger as m


class HistoryRows(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.box = m._Inbox(Path(self.tmp.name), "test")
        self.box.R = SimpleNamespace(Transport=SimpleNamespace(interfaces=[], STAMP_DESTINATIONS=False))
        self.box.dest = SimpleNamespace(hash=bytes(16))
        session = patch.object(m, "_session", self.box)
        session.start()
        self.addCleanup(session.stop)

    def add(self, n, outgoing=False):
        self.box.add("%064x" % n, bytes([1])*16, "sample", outgoing,
                     retry_ts=1000.25 if outgoing else None)

    def check(self, reply, *expected):
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["history"], "unsaved")
        self.assertTrue(self.box.storage_error)
        self.assertEqual(len(reply["messages"]), len(expected))
        self.assertEqual(reply["history_rows"], dict(version=1, by_id={
            row["id"]: dict(state=row["state"], storage=value)
            for row, value in zip(reply["messages"], expected)
        }))

    def test_mixed_and_ambiguous_writes_then_recovery(self):
        write = m._write
        for count in range(3):
            with self.subTest(saved=count):
                if count:
                    self.box.file.unlink(missing_ok=True)
                    self.box.rows.clear()
                    self.box.seen.clear()
                def fault(path, data):
                    if count == 2:
                        write(path, data)
                    raise OSError("simulated")
                with patch.object(m, "_write", fault if not count else write):
                    self.add(1)
                with patch.object(m, "_write", fault):
                    self.add(2)
                    failed = json.loads(m.status())
                self.check(failed, *(["matched"]*count + ["absent"]*(2-count)))
                self.assertEqual(len(m._Inbox(self.box.folder, "read").rows), count)
                good = json.loads(m.status())
                self.assertTrue(good["ok"])
                self.assertNotIn("history_rows", good)
                self.assertEqual(m._Inbox(self.box.folder, "read").rows, good["messages"])
                self.assertNotIn(b"history_rows", self.box.file.read_bytes())

    def test_delivery_state_queued_is_compared_before_restart_normalization(self):
        self.add(1, True)
        self.add(2, True)
        with patch.object(m, "_write", side_effect=OSError):
            self.box.mark("%064x" % 2, "unconfirmed")
            self.check(json.loads(m.status()), "matched", "different")
            self.box.mark("%064x" % 2, "delivered")
            self.check(json.loads(m.status()), "matched", "different")
        self.assertEqual([x["state"] for x in m._Inbox(self.box.folder, "reopen").rows],
                         ["unconfirmed", "unconfirmed"])

    def test_identity_or_fact_conflicts_never_mean_a_status_update(self):
        self.add(1, True)
        original = json.loads(self.box.file.read_bytes())
        self.box.storage_error = True
        for field, value in (("peer", "a"*32), ("text", "different"),
                             ("timestamp", 1), ("retry_ts", None), ("retry_ts", 2000.25),
                             ("outgoing", False)):
            with self.subTest(change=field), patch.object(m, "_write", side_effect=OSError):
                row = dict(original["rows"][0], state="unconfirmed")
                if value is None:
                    row.pop(field)
                else:
                    row[field] = value
                if field == "outgoing":
                    row.update(state="received")
                self.box.file.write_text(json.dumps(dict(original, rows=[row])))
                self.check(json.loads(m.status()), "unknown")

    def test_no_evidence_from_damaged_unreadable_or_oversized_history(self):
        self.add(1)
        self.box.storage_error = True
        good = self.box.file.read_bytes()
        for bad in (b"{", b"{}" + b" "*4_000_000, good.replace(b'"rows":', b'"rows":[],"rows":'),
                    good.replace(b'"version":1', b'"version":true'), b"[]" * 3):
            with patch.object(m, "_write", side_effect=OSError):
                self.box.file.write_bytes(bad)
                self.check(json.loads(m.status()), "unknown")
        self.box.file.unlink()
        self.box.file.mkdir()
        with patch.object(m, "_write", side_effect=OSError):
            self.check(json.loads(m.status()), "unknown")

    def test_disappearing_file_after_ambiguous_write_cannot_prove_absence(self):
        with patch.object(m, "_write", side_effect=OSError):
            self.add(1)
            self.box.file.write_bytes(b'{')
            self.check(json.loads(m.status()), "unknown")
            self.box.file.unlink()
            self.check(json.loads(m.status()), "unknown")

    def test_path_or_lock_replacement_cannot_confirm_current_history(self):
        with m._exclusive(self.box.folder) as handle:
            self.box.handle = handle
            self.add(1)
            with patch.object(m, "_write", side_effect=OSError):
                self.add(2)
                self.check(json.loads(m.status()), "matched", "absent")
                with patch.object(m.os.path, "samefile", return_value=False):
                    self.check(json.loads(m.status()), "unknown", "unknown")
                with patch.object(m.os.path, "samestat", return_value=False):
                    self.check(json.loads(m.status()), "unknown", "unknown")
                self.box.file.unlink()
                self.check(json.loads(m.status()), "unknown", "unknown")

    def test_profile_replaced_between_lock_check_and_history_sample(self):
        # The folder can change while the open lock still belongs to the old
        # profile. The replacement can have a different, valid empty history.
        with m._exclusive(self.box.folder) as handle:
            self.box.handle = handle
            self.add(1)
            original = self.box.folder
            original_file = self.box.file
            with tempfile.TemporaryDirectory() as replacement:
                other = m._Inbox(Path(replacement), "other")
                self.assertTrue(other.save())
                samefile = m.os.path.samefile

                def crossed(*args):
                    verified = samefile(*args)
                    self.box.folder, self.box.file = other.folder, other.file
                    return verified

                try:
                    with patch.object(m, "_write", side_effect=OSError):
                        self.add(2)
                        with patch.object(m.os.path, "samefile", crossed):
                            self.check(json.loads(m.status()), "unknown", "unknown")
                finally:
                    self.box.folder, self.box.file = original, original_file

    def test_real_size_limit_applies_before_open(self):
        self.add(1)
        with patch.object(m, "_write", side_effect=OSError):
            self.add(2)
            with self.box.file.open("wb") as dst:
                dst.truncate(4_000_001)
            with patch.object(m.os, "open") as opened:
                self.check(json.loads(m.status()), "unknown", "unknown")
            opened.assert_not_called()

    def test_one_bounded_read_after_rotation_and_no_retry_from_evidence(self):
        # Two evictions in memory while the first 200 rows remain on disk.
        with patch.object(self.box, "save", return_value=True):
            for i in range(200):
                self.add(i)
        self.assertTrue(self.box.save())
        with patch.object(m, "_write", side_effect=OSError), \
                patch.object(self.box, "_stored_rows", wraps=self.box._stored_rows) as read:
            self.add(200)
            self.add(201)
            read.assert_not_called()
            reply = json.loads(m.status())
            read.assert_called_once_with()
        self.check(reply, *(["matched"]*198 + ["absent"]*2))
        self.assertEqual(set(reply["history_rows"]["by_id"]), {row["id"] for row in self.box.rows})
        self.assertNotIn("%064x" % 0, reply["history_rows"]["by_id"])

    def test_evidence_failure_never_grants_a_save_or_changes_the_next_poll(self):
        self.add(1)
        with patch.object(m, "_write", side_effect=OSError):
            self.add(2)
            with patch.object(self.box, "_stored_rows", side_effect=RuntimeError("private detail")):
                raw = m.status()
                self.assertNotIn("private detail", raw)
                self.check(json.loads(raw), "unknown", "unknown")
            self.check(json.loads(m.status()), "matched", "absent")
        self.assertTrue(json.loads(m.status())["ok"])

    def test_ordinary_success_never_includes_metadata_or_reads_history(self):
        with patch.object(self.box, "_stored_rows") as read:
            self.add(1)
            for raw in (m.status(), self.box.snapshot()):
                reply = json.loads(raw)
                self.assertTrue(reply["ok"])
                self.assertNotIn("history_rows", reply)
            read.assert_not_called()

    def test_unverified_mailbox_stays_blocked_without_reading_or_writing(self):
        self.add(1)
        self.box.storage_error = self.box.history_blocked = True
        with patch.object(m, "_write") as write, patch.object(self.box, "_stored_rows") as read:
            reply = json.loads(m.status())
            self.assertEqual(reply, dict(ok=False, history="unverified", error=m._UNVERIFIED))
            write.assert_not_called()
            read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
