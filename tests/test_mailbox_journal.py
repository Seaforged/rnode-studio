"""Temporary private profiles only. The journal never opens a radio or starts Reticulum."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / "messenger"
sys.path.insert(0, str(LIB))
import mailbox_journal as journal
import messenger


class Outstanding(unittest.TestCase):
    sender, recipient, node = b"s"*16, b"r"*16, b"n"*16
    scope = sender, recipient, node
    msg = b"m"*32

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.j = journal.Journal(self.folder)

    def run_child(self, before_rename=False):
        code = """
import os, sys
sys.path.insert(0, sys.argv[1])
from mailbox_journal import Journal
if sys.argv[3] == 'stage':
    os.rename = lambda *args: os._exit(29)
Journal(sys.argv[2]).reserve(b's'*16, b'r'*16, b'n'*16, b'm'*32)
os._exit(23)
"""
        child = subprocess.run([sys.executable, "-IB", "-c", code, str(LIB), str(self.folder),
                                "stage" if before_rename else "commit"],
                               capture_output=True, timeout=30)
        self.assertEqual(child.returncode, 29 if before_rename else 23)

    def test_exit_before_first_commit_leaves_only_discardable_staging(self):
        self.run_child(before_rename=True)
        self.assertIsNone(self.j.pending(*self.scope))
        token = self.j.reserve(*self.scope, self.msg)
        self.assertEqual(self.j.pending(*self.scope), token)

    def test_process_exit_before_result_and_scope(self):
        self.run_child()
        token = self.j.pending(*self.scope)
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        raw = self.j.file.read_bytes()
        for value in (*self.scope, self.msg):
            self.assertNotIn(value, raw)
            self.assertNotIn(value.hex().encode(), raw)
        # Creating a new LXMF ID cannot escape an unresolved decision.
        with self.assertRaises(journal.AlreadyPending):
            self.j.reserve(*self.scope, b"x"*32)
        for item in ((b"a"*16, self.recipient, self.node), (self.sender, b"b"*16, self.node),
                     (self.sender, self.recipient, b"c"*16)):
            self.assertIsNone(self.j.pending(*item))
            self.j.reserve(*item, self.msg)
            self.assertFalse(self.j.resolve(*item, token))
        self.assertTrue(self.j.resolve(*self.scope, token))
        self.assertIsNone(self.j.pending(*self.scope))
        second = self.j.reserve(*self.scope, self.msg)
        self.assertNotEqual(second, token)
        self.assertFalse(self.j.resolve(*self.scope, token))
        self.assertEqual(journal.Journal(self.folder).pending(*self.scope), second)
        self.assertFalse((self.folder / "history.json").exists())

    def test_concurrent_reservations_share_inbox_lock(self):
        barrier = Barrier(8)
        with messenger._exclusive(self.folder) as handle:
            def attempt(n):
                view = journal.Journal(self.folder, handle=handle)
                barrier.wait(timeout=10)
                try:
                    return view.reserve(*self.scope, bytes([n])*32)
                except journal.AlreadyPending:
                    return None

            with ThreadPoolExecutor(max_workers=8) as pool:
                tokens = [t for t in pool.map(attempt, range(8)) if t]
            self.assertEqual(len(tokens), 1)
            with self.assertRaises(journal.JournalError):
                self.j.pending(*self.scope)
        with self.assertRaises(journal.JournalError):
            journal.Journal(self.folder, handle=handle).pending(*self.scope)
        self.assertEqual(self.j.pending(*self.scope), tokens[0])

    def test_limit_and_invalid_inputs_never_evict(self):
        for bad in (None, bytearray(self.node), b"", b"x"*17, self.sender):
            with self.assertRaises(journal.JournalError):
                self.j.reserve(self.sender, self.recipient, bad, self.msg)
        for bad in (b"", self.sender, self.msg.hex()):
            with self.assertRaises(journal.JournalError):
                self.j.reserve(*self.scope, bad)
        items = [(self.sender, self.recipient, bytes([i])*16) for i in range(journal._LIMIT)]
        tokens = [self.j.reserve(*key, self.msg) for key in items]
        self.assertLessEqual(self.j.file.stat().st_size, journal._MAX_BYTES)
        with self.assertRaises(journal.JournalError):
            self.j.reserve(*self.scope, self.msg)
        self.assertEqual([self.j.pending(*key) for key in items], tokens)
        self.assertTrue(self.j.resolve(*items[-1], tokens[-1]))
        self.j.reserve(*self.scope, self.msg)

    def test_corruption_and_missing_state_are_not_an_empty_journal(self):
        token = self.j.reserve(*self.scope, self.msg)
        raw = self.j.file.read_bytes()
        for bad in (b"", raw[:-1], raw[:-1]+bytes([raw[-1]^1]), raw*30):
            self.j.file.write_bytes(bad)
            with self.assertRaises(journal.JournalError):
                self.j.pending(*self.scope)
            with self.assertRaises(journal.JournalError):
                self.j.resolve(*self.scope, token)
            with self.assertRaises(journal.JournalError):
                self.j.reserve(*self.scope, self.msg)
            self.assertEqual(self.j.file.read_bytes(), bad)
        self.j.file.unlink()
        with self.assertRaises(journal.JournalError):
            journal.Journal(self.folder).reserve(*self.scope, self.msg)

    def test_failed_write_readback_and_sync(self):
        original = self.j.reserve(*self.scope, self.msg)
        other = self.sender, self.recipient, b"a"*16
        with patch.object(journal.os, "fsync", side_effect=OSError):
            with self.assertRaises(journal.JournalError):
                self.j.reserve(*other, self.msg)
        self.assertEqual(self.j.pending(*self.scope), original)
        self.assertIsNone(self.j.pending(*other))
        # Rename may succeed before a reported failure. Never issue a grant.
        with patch.object(journal, "_sync", side_effect=OSError):
            with self.assertRaises(journal.JournalError):
                self.j.reserve(*other, self.msg)
        with self.assertRaises(journal.AlreadyPending):
            self.j.reserve(*other, self.msg)
        with patch.object(journal.os, "replace", return_value=None):
            with self.assertRaises(journal.JournalError):
                self.j.resolve(*self.scope, original)
        self.assertEqual(self.j.pending(*self.scope), original)

    def test_shared_file_is_unsafe(self):
        token = self.j.reserve(*self.scope, self.msg)
        try:
            os.link(self.j.file, self.folder / "link")
        except OSError:
            self.skipTest("hard links unsupported")
        with self.assertRaises(journal.JournalError):
            self.j.resolve(*self.scope, token)

    def test_v2_payload_survives_abrupt_process_exit_and_coexists_with_v1(self):
        code = """
import os,sys
sys.path.insert(0,sys.argv[1])
from mailbox_journal import Journal
Journal(sys.argv[2]).reserve(b's'*16,b'r'*16,b'n'*16,b'm'*32,b'ciphertext'*400)
os._exit(23)
"""
        child=subprocess.run([sys.executable,"-IB","-c",code,str(LIB),str(self.folder)],
                             capture_output=True,timeout=30)
        self.assertEqual(child.returncode,23)
        token=self.j.pending(*self.scope)
        self.assertEqual(self.j.payload(*self.scope,token),b"ciphertext"*400)
        self.assertIsNone(self.j.payload(*self.scope,"0"*64))
        other=self.sender,self.recipient,b"a"*16
        legacy=self.j.reserve(*other,self.msg)
        self.assertIsNone(self.j.payload(*other,legacy))
        self.assertEqual(self.j.pending(*self.scope),token)
        self.assertTrue(self.j.resolve(*self.scope,token))
        self.assertEqual(self.j.pending(*other),legacy)
        self.assertTrue(self.j.file.read_bytes().startswith(journal._MAGIC))
        self.assertLessEqual(self.j.file.stat().st_size,journal._MAX_BYTES)

    def test_v2_bound_and_fsync_failure_authorize_no_new_intent(self):
        token=self.j.reserve(*self.scope,self.msg,b"x"*journal._PAYLOAD_LIMIT)
        self.assertLessEqual(self.j.file.stat().st_size,journal._MAX_BYTES)
        other=self.sender,self.recipient,b"b"*16
        with self.assertRaises(journal.JournalError):
            self.j.reserve(*other,self.msg,b"x"*(journal._PAYLOAD_LIMIT+1))
        with patch.object(journal.os,"fsync",side_effect=OSError):
            with self.assertRaises(journal.JournalError):
                self.j.reserve(*other,self.msg,b"encrypted")
        self.assertEqual(self.j.pending(*self.scope),token)
        self.assertIsNone(self.j.pending(*other))


if __name__ == "__main__":
    unittest.main()
