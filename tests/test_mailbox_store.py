"""Disposable profiles only. No Reticulum instance or network."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
from threading import Barrier
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import mailbox_store as store
import messenger as m
from mailbox_receive import MailboxItem


def persist(inbox, item):
    return store.persist(inbox, item, authorized=lambda: True)


class MailboxStore(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.folder = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.item = MailboxItem(b"r"*16, b"s"*16, b"m"*32, b"t"*32, "α\nplain text")
        self.handle = self.stack.enter_context(m._exclusive(self.folder))
        self.inbox = self.load()
        self.stack.enter_context(patch.object(m, "_session", self.inbox))

    def load(self):
        inbox = m._Inbox(self.folder, "test")
        inbox.handle = self.handle
        inbox.dest = NS(hash=self.item.recipient)
        inbox.R = NS(Transport=NS(STAMP_DESTINATIONS=False, interfaces=[]))
        return inbox

    def rejected(self, item):
        self.assertIsNone(persist(self.inbox, item))
        self.assertFalse(store.present(self.inbox, item))

    def test_commit_restart_and_relisted_envelope(self):
        ident = self.item.message_id.hex()
        self.inbox.held[ident] = object()
        self.assertFalse(store.present(self.inbox, self.item))
        first = persist(self.inbox, self.item)
        self.assertEqual(first, self.item)
        self.assertIsNot(first, self.item)
        self.assertNotIn(ident, self.inbox.held)
        self.assertTrue(store.present(self.inbox, first))
        raw = self.inbox.file.read_bytes()
        self.assertEqual(json.loads(raw)["seen"], [ident])
        self.assertNotIn(self.item.transient_id.hex(), raw.decode())
        self.assertNotIn(self.item.transient_id.hex(), self.inbox.snapshot())
        restored = self.load()
        self.assertEqual(restored.rows, self.inbox.rows)
        self.assertEqual(len(restored.rows), 1)
        again = replace(self.item, transient_id=b"u"*32)
        with patch.object(m, "_session", restored), patch.object(m, "_write") as write:
            self.rejected(self.item)
            second = persist(restored, again)
            self.assertEqual(second, again)
            self.assertIsNot(second, again)
            self.assertTrue(store.present(restored, second))
            write.assert_not_called()
        self.assertEqual(raw, self.inbox.file.read_bytes())

    def test_missing_history_after_first_mailbox_commit_is_not_an_empty_profile(self):
        self.assertEqual(persist(self.inbox, self.item), self.item)
        self.inbox.file.unlink()
        with patch.object(m, "_write", side_effect=OSError):
            self.inbox.add("a"*64, self.item.sender, "next", False)
            failed = json.loads(m.status())
        self.assertEqual(failed["history"], "unsaved")
        entries = failed["history_rows"]["by_id"]
        self.assertEqual(set(entries), {self.item.message_id.hex(), "a"*64})
        self.assertTrue(all(row["storage"] == "unknown" for row in entries.values()))
        self.assertFalse(store.present(self.inbox, self.item))

    def test_direct_copy_and_stable_id_conflicts(self):
        self.inbox.add(self.item.message_id.hex(), self.item.sender, self.item.text, False)
        with patch.object(m, "_write") as write:
            self.assertEqual(persist(self.inbox, self.item), self.item)
            for kw in (dict(sender=b"x"*16), dict(recipient=b"y"*16), dict(text="changed")):
                self.rejected(replace(self.item, **kw))
            write.assert_not_called()

    def test_concurrent_direct_receipts_and_replay_keep_each_message_once(self):
        self.inbox.L = NS(LXMessage=NS(DIRECT=1, OPPORTUNISTIC=2))
        start = Barrier(4, timeout=5)

        def direct(item):
            start.wait()
            self.inbox.incoming(NS(method=1, signature_validated=True,
                                   destination_hash=item.recipient, source_hash=item.sender,
                                   hash=item.message_id, content=item.text.encode()))

        def fetched(item):
            start.wait()
            return persist(self.inbox, item)

        replay = replace(self.item, transient_id=b"u"*32)
        other = replace(self.item, message_id=b"n"*32, text="direct")
        with ThreadPoolExecutor(max_workers=4) as workers:
            receipts = [workers.submit(direct, item) for item in (self.item, other)]
            commits = [workers.submit(fetched, item) for item in (self.item, replay)]
            for receipt in receipts:
                receipt.result()
            self.assertEqual([result.result() for result in commits], [self.item, replay])
        self.assertCountEqual([row["text"] for row in self.inbox.rows], [self.item.text, other.text])
        self.assertEqual(self.inbox.rows, self.load().rows)
        self.assertEqual(len(self.inbox.seen), 2)

    def test_outgoing_or_missing_dedup_record_is_ineligible(self):
        self.inbox.add(self.item.message_id.hex(), self.item.sender, self.item.text, True)
        self.rejected(self.item)
        self.inbox.rows[0].update(outgoing=False, state="received")
        self.inbox.seen.clear()
        self.assertTrue(self.inbox.save())
        self.rejected(self.item)
        self.assertEqual(len(self.inbox.rows), 1)

    def test_rotation_preserves_pending_and_rejects_evicted_replay(self):
        with patch.object(m, "MAX_HISTORY", 2):
            self.inbox.add("0"*64, self.item.sender, "sending", True)
            self.assertEqual(persist(self.inbox, self.item), self.item)
            another = replace(self.item, message_id=b"n"*32, text="new")
            self.assertEqual(persist(self.inbox, another), another)
            self.assertEqual([row["text"] for row in self.inbox.rows], ["sending", "new"])
            self.assertEqual(self.inbox.rows[0]["state"], "queued")
            self.assertEqual(json.loads(self.inbox.file.read_bytes())["rows"], self.inbox.rows)
            self.assertIn(self.item.message_id.hex(), self.inbox.seen)
            self.rejected(self.item)
            self.assertTrue(store.present(self.inbox, another))

    def test_no_room_beyond_pending_sends(self):
        with patch.object(m, "MAX_HISTORY", 1):
            self.inbox.add("0"*64, self.item.sender, "sending", True)
            self.rejected(self.item)
            self.assertEqual(self.inbox.seen, ["0"*64])

    def test_bad_types_addresses_and_text(self):
        for kw in (dict(sender=self.item.recipient), dict(sender=b"x"*15),
                   dict(recipient=b"x"*16), dict(message_id=b"x"*31),
                   dict(transient_id=bytearray(32)), dict(text="\x00"),
                   dict(text="  "), dict(text="é"*1025), dict(text=b"text")):
            self.rejected(replace(self.item, **kw))
        self.rejected(None)
        self.assertFalse(self.inbox.file.exists())

    def test_profile_and_storage_checks_before_commit_and_at_cleanup(self):
        for saved in (False, True):
            if saved:
                self.assertEqual(persist(self.inbox, self.item), self.item)
            with patch.object(m, "_session", self.load()):
                self.rejected(self.item)
            with patch.object(self.inbox.dest, "hash", b"x"*16):
                self.rejected(self.item)
            for attr in ("stopped", "storage_error"):
                with patch.object(self.inbox, attr, True):
                    self.rejected(self.item)
            self.inbox.closing.set()
            self.rejected(self.item)
            self.inbox.closing.clear()
            with tempfile.TemporaryDirectory() as other, m._exclusive(Path(other)) as handle:
                with patch.object(self.inbox, "handle", handle):
                    self.rejected(self.item)
            self.assertEqual(self.inbox.file.exists(), saved)
        self.handle.close()
        self.rejected(self.item)

    def test_disk_divergence_never_overwritten_or_accepted(self):
        self.assertEqual(persist(self.inbox, self.item), self.item)
        old = json.loads(self.inbox.file.read_bytes())
        old["rows"][0]["text"] = "different on disk"
        for data in (json.dumps(old).encode(), b"truncated", None):
            if data is None:
                self.inbox.file.unlink()
            else:
                self.inbox.file.write_bytes(data)
            with patch.object(m, "_write") as write:
                self.rejected(self.item)
                self.rejected(replace(self.item, message_id=b"n"*32))
                write.assert_not_called()

    def test_failed_write_preserves_history_order_and_dedup(self):
        self.inbox.add("0"*64, self.item.sender, "keep", False)
        original = self.inbox.file.read_bytes()
        with patch.object(m, "MAX_HISTORY", 1):
            for operation in ("fsync", "replace"):
                with patch.object(m.os, operation, side_effect=OSError("storage")):
                    self.rejected(self.item)
                self.assertEqual(self.inbox.file.read_bytes(), original)
                self.assertEqual(self.inbox.rows, json.loads(original)["rows"])
                self.assertEqual(self.inbox.seen, ["0"*64])
                self.assertEqual(self.inbox.order, {"0"*64: 1})
                self.assertEqual(self.inbox.arrival_number, 1)
            self.assertEqual(persist(self.inbox, self.item), self.item)

    def test_failed_post_replace_read_cannot_erase_mail_on_next_direct_save(self):
        load = store._history
        def first_read_only(inbox):
            if inbox is not self.inbox:
                raise OSError("readback")
            return load(inbox)

        with patch.object(store, "_history", side_effect=first_read_only):
            self.assertIsNone(persist(self.inbox, self.item))
        self.assertEqual(self.load().seen, [self.item.message_id.hex()])
        with patch.object(m, "_write") as write:
            self.inbox.add("a"*64, self.item.sender, "direct", False)
            with self.assertRaisesRegex(m.UserError, "reopen"):
                self.inbox.snapshot()
            self.assertFalse(self.inbox.save())
            write.assert_not_called()
        self.assertIn(self.item.message_id.hex(), self.load().seen)
        self.assertEqual(self.load().rows[0]["text"], self.item.text)

    def test_transient_readback_failure_preserves_both_messages_without_cleanup(self):
        load = store._history
        first = True
        def fail_once(inbox):
            nonlocal first
            if inbox is not self.inbox and first:
                first = False
                raise OSError("readback")
            return load(inbox)

        with patch.object(store, "_history", side_effect=fail_once):
            self.assertIsNone(persist(self.inbox, self.item))
        self.inbox.add("a"*64, self.item.sender, "direct", False)
        self.assertEqual([row["text"] for row in self.load().rows], [self.item.text, "direct"])

    def test_flush_failure_after_replace_leaves_replayable_row(self):
        with patch.object(store, "_sync_directory", side_effect=OSError("flush")):
            self.rejected(self.item)
        self.assertEqual(self.load().rows, self.inbox.rows)
        self.assertEqual(len(self.inbox.rows), 1)
        with patch.object(m, "_write") as write:
            self.assertEqual(persist(self.inbox, self.item), self.item)
            write.assert_not_called()

    def test_readback_and_active_session_are_required_after_replace(self):
        def switch(folder):
            m._session = self.load()

        with patch.object(store, "_sync_directory", side_effect=switch):
            self.rejected(self.item)
        self.assertEqual(len(self.load().rows), 1)

    def test_silent_write_failure_cannot_authorize_cleanup(self):
        with patch.object(m, "_write", return_value=None):
            self.rejected(self.item)
        self.assertFalse(self.inbox.file.exists())
        self.assertFalse(self.inbox.rows)
        self.assertFalse(self.inbox.seen)
        self.assertEqual(persist(self.inbox, self.item), self.item)

    def test_posix_directory_flush_closes_descriptor_even_on_error(self):
        with patch.object(store, "os") as os:
            os.name = "posix"
            os.open.return_value = 23
            os.fsync.side_effect = OSError("flush")
            self.assertRaises(OSError, store._sync_directory, self.folder)
            os.open.assert_called_once_with(self.folder, os.O_RDONLY | os.O_DIRECTORY)
            os.fsync.assert_called_once_with(23)
            os.close.assert_called_once_with(23)


if __name__ == "__main__":
    unittest.main()
