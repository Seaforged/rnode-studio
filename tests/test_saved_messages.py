"""Saved messages must work before the single-use Reticulum session starts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import messenger as m


class SavedMessagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve() / "profile"

    def read(self):
        return json.loads(m.saved_messages(str(self.folder)))

    def seed(self):
        self.folder.mkdir(mode=0o700)
        (self.folder / "identity").write_bytes(b"x"*64)
        with m._exclusive(self.folder):
            inbox = m._Inbox(self.folder, "Test")
            inbox.add("a"*64, b"a"*16, "Received ☃\nsecond line", False)
            inbox.add("b"*64, b"a"*16, "Waiting", True)
            inbox.add("c"*64, b"a"*16, "Acknowledged", True)
            inbox.mark("c"*64, "delivered")
        return inbox.file

    def test_absent_and_empty_are_read_only(self):
        self.assertEqual(self.read(), dict(ok=True, messages=[]))
        self.assertFalse(self.folder.exists())
        self.folder.mkdir(mode=0o700)
        self.assertEqual(self.read(), dict(ok=True, messages=[]))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_snapshot_does_not_start_or_rewrite(self):
        history = self.seed()
        record = json.loads(history.read_bytes())
        record["rows"][0]["private"] = "never return"
        history.write_text(json.dumps(record))
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        with patch.object(m, "_write", side_effect=AssertionError("unexpected write")):
            result = self.read()
            self.assertEqual(self.read(), result)
        self.assertEqual(set(result), {"ok", "messages"})
        rows = result["messages"]
        self.assertEqual([r["state"] for r in rows], ["received", "unconfirmed", "delivered"])
        self.assertEqual(rows[0]["text"], "Received ☃\nsecond line")
        self.assertEqual(set(rows[0]), {"peer", "timestamp", "text", "state", "outgoing"})
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir()})
        self.assertFalse(m._started)
        self.assertIsNone(m._session)

    def test_live_or_locked_profile_is_not_a_snapshot(self):
        self.seed()
        with m._exclusive(self.folder):
            self.assertFalse(self.read()["ok"])
        with patch.object(m, "_started", True):
            self.assertFalse(self.read()["ok"])
        self.assertTrue(self.read()["ok"])

    def test_restored_profile_does_not_gain_a_runtime_marker(self):
        self.seed()
        marker = self.folder / ".instance"
        marker.unlink()
        self.assertEqual(len(self.read()["messages"]), 3)
        self.assertFalse(marker.exists())

    def test_invalid_history_or_missing_identity_is_not_empty(self):
        history = self.seed()
        original = history.read_bytes()
        for data in (b'{"private":', b" " * 4_000_001, b'{"version":true,"rows":[],"seen":[]}'):
            history.write_bytes(data)
            result = self.read()
            self.assertFalse(result["ok"])
            self.assertNotIn("messages", result)
            self.assertNotIn(str(history), result["error"])
            self.assertEqual(history.read_bytes(), data)
        history.write_bytes(original)
        (self.folder / "identity").unlink()
        self.assertFalse(self.read()["ok"])
        self.assertFalse((self.folder / "identity").exists())

    def test_unexpected_history_path(self):
        history = self.seed()
        history.unlink()
        history.mkdir()
        self.assertFalse(self.read()["ok"])
        self.assertFalse(json.loads(m.saved_messages("relative"))["ok"])
