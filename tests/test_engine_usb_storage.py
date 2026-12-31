"""Linux USB startup with synthetic storage faults. Never open a port."""
import errno
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import RNS

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parent / "messenger"), str(here)]
import messenger as m
from test_engine_usb import USB


class UsbStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name).resolve()
        (self.profile / "identity").write_bytes(b"x" * 64)
        for change in (patch.object(m, "_started", False), patch.object(m, "_session", None),
                       patch.object(RNS.Identity, "from_file", return_value=object())):
            change.start()
            self.addCleanup(change.stop)
        transport = patch.object(RNS, "Reticulum", side_effect=OSError(errno.ENOSPC, "private detail"))
        self.opened = transport.start()
        self.addCleanup(transport.stop)

    def start(self):
        return json.loads(m.start_linux_usb(str(self.profile), "Test", USB))

    def refused(self, result, message="Cannot prepare the USB profile. Check free space and profile permissions."):
        self.opened.assert_not_called()
        self.assertFalse(m._started)
        self.assertEqual(result, dict(ok=False, started=False, error=message))
        with m._exclusive(self.profile):
            pass  # The same profile is available for a later explicit start.

    def test_full_disk_while_rewriting_an_identical_approval_stops_before_rns(self):
        target = m._usb_snapshot(self.profile, USB) / "config"
        with patch.object(m.os, "fsync", side_effect=OSError(errno.ENOSPC, "private detail")) as sync:
            result = self.start()
        sync.assert_called_once()
        self.refused(result)
        self.assertEqual(target.read_bytes(), USB)
        self.assertFalse(list(target.parent.glob(".config-*")))

    def test_profile_open_and_configuration_replace_errors_are_private(self):
        fault = PermissionError(errno.EACCES, "private detail", str(self.profile))
        with patch.object(m, "_exclusive", side_effect=fault):
            result = self.start()
        self.refused(result)
        with patch.object(m.os, "replace", side_effect=fault):
            self.refused(self.start())

    def test_unsafe_approval_keeps_its_own_error(self):
        with patch.object(m, "_write") as write:
            result = json.loads(m.start_linux_usb(str(self.profile), "Test", USB + b"[extra]\n"))
        write.assert_not_called()
        self.refused(result, "Review one dedicated USB radio configuration before connecting.")

    def test_transport_error_cannot_claim_the_radio_was_untouched(self):
        # A constructor failure can leave the lock held for the process lifetime.
        with m._exclusive(self.profile) as lock, patch.object(m, "_exclusive", return_value=lock):
            result = self.start()
        self.opened.assert_called_once()
        self.assertTrue(m._started)
        self.assertFalse(result["ok"])
        self.assertNotIn("started", result)
        self.assertNotIn("private detail", result["error"])
        self.assertNotIn("started", self.start())

    def test_non_usb_mode_keeps_its_previous_error_contract(self):
        with patch.object(m, "_exclusive", side_effect=OSError("private detail")):
            result = json.loads(m.start(str(self.profile), "127.0.0.1", 9001, "Test"))
        self.opened.assert_not_called()
        self.assertEqual(result, dict(ok=False, error="Messenger operation failed (OSError)."))


if __name__ == "__main__":
    unittest.main()
