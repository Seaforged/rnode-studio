"""Linux USB approval regression tests. No real radio or transport constructor."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import RNS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
import messenger as m

USB = b"""[reticulum]
share_instance = no
enable_transport = no
[interfaces]
[[Reviewed]]
type = RNodeInterface
enabled = yes
port = /dev/serial/by-id/synthetic
frequency = 915000000
bandwidth = 125000
txpower = 13
spreadingfactor = 7
codingrate = 5
"""


class UsbStartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name).resolve() / "disposable"
        self.profile.mkdir(mode=0o700)
        self.source = self.profile / "reticulum" / "config"
        self.source.parent.mkdir(mode=0o700)
        self.source.write_bytes(USB)
        self.path = str(self.profile)
        self.opens = []
        self.at_open = lambda: None
        # Patch the constructor even for invalid argument cases. RNS never
        # creates threads, opens sockets or enumerates serial ports here.
        self.ret = self.replace(RNS, "Reticulum", side_effect=self.open_transport)
        cls = self.replace(m, "_router_class")
        dest = SimpleNamespace(hash=b"x" * 16, stamp=None)
        cls.return_value.return_value.register_delivery_identity.return_value = dest
        self.replace(RNS.Transport, "interfaces", new=[])
        self.replace(m, "_started", new=False)
        self.replace(m, "_session", new=None)
        self.addCleanup(self.finish)

    def replace(self, obj, key, **kwargs):
        ctx = patch.object(obj, key, **kwargs)
        self.addCleanup(ctx.stop)
        return ctx.start()

    def finish(self):
        if m._session is not None:
            m._session.handle.close()
        m._started = False
        m._session = None

    def open_transport(self, *, configdir, **kwargs):
        with self.assertRaises(m.UserError):
            with m._exclusive(self.profile):
                self.fail("profile lock lost before startup")
        self.at_open()
        cfg = Path(configdir) / "config"
        self.opens.append((cfg, cfg.read_bytes()))

    def start(self, data=USB):
        return json.loads(m.start_linux_usb(self.path, "Synthetic", data))

    def test_exact_snapshot_lock_cache_partition_and_history_upgrade(self):
        # Version 1 stores verified mailbox arrivals exactly like ordinary
        # inbound text. Make the old format independently of the active writer.
        key = RNS.Identity().get_private_key()
        (self.profile / "identity").write_bytes(key)
        rows = [dict(id=f"{i:064x}", peer="ab" * 16, text=f"saved {i}", outgoing=False,
                     state="received", timestamp=1000 + i) for i in range(6)]
        history = json.dumps(dict(version=1, rows=rows, seen=[r["id"] for r in rows])).encode()
        (self.profile / "history.json").write_bytes(history)
        self.at_open = lambda: self.source.write_bytes(b"changed")
        opened = self.start()
        self.assertTrue(opened["ok"], opened)
        self.assertEqual(opened["messages"], rows)
        self.assertEqual(self.source.read_bytes(), b"changed")
        cfg, payload = self.opens[0]
        self.assertEqual(payload, USB)
        self.assertEqual(cfg.parents[1], self.profile / "usb")
        if os.name != "nt":
            self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
            for p in (cfg.parent, cfg.parents[1], cfg.parent / "storage"):
                self.assertEqual(p.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.start()["ok"])
        self.finish()
        self.at_open = self.source.unlink
        self.assertTrue(self.start()["ok"])
        self.assertFalse(self.source.exists())
        self.assertEqual(self.opens[1], self.opens[0])
        self.finish()
        self.at_open = lambda: None
        other = USB.replace(b"125000", b"250000")
        self.assertTrue(self.start(other)["ok"])
        self.assertNotEqual(self.opens[2][0], cfg)
        self.assertEqual(self.opens[2][1], other)
        self.finish()
        self.assertEqual((self.profile / "identity").read_bytes(), key)
        self.assertEqual((self.profile / "history.json").read_bytes(), history)
        self.assertEqual(json.loads(m.saved_messages(self.path))["messages"],
                         [{k: v for k, v in r.items() if k != "id"} for r in rows])

    def test_malformed_incomplete_or_unreviewed_never_start(self):
        edits = [(b"[[Reviewed]]", b""), (b"share_instance = no", b"share_instance = yes"),
                 (b"share_instance = no", b"share_instance = %(enable_transport)s"),
                 (b"enable_transport = no", b""), (b"enabled = yes", b"enabled = no"),
                 (b"RNodeInterface", b"TCPClientInterface"), (b"915000000", b"10"),
                 (b"125000", b"125"), (b"13", b"99"), (b" = 7", b" = 14"),
                 (b" = 5", b" = none"), (b"/dev/", b"ble://"), (b"/dev/", b"/dev/../"),
                 (b"/dev/", b"/dev/tcp://"), (b"/dev/", b"./")]
        for data in [None, bytearray(USB), memoryview(USB), "", b"", b"\xff", b"\0",
                     USB + b"#" * 16384, USB + b"frequency = 863000000\n",
                     USB + b"target_host = X\n", USB + b"[[Second]]\n", USB + b"[extra]\n",
                     *[USB.replace(k, v) for k, v in edits]]:
            with self.subTest(size=len(data) if data is not None else None):
                result = self.start(data)
                self.assertFalse(result["ok"])
                self.assertNotIn("synthetic", result["error"])
        self.ret.assert_not_called()
        self.assertFalse((self.profile / "identity").exists())
        self.assertFalse(json.loads(m.start_linux_usb("relative", "Test", USB))["ok"])

    def test_optional_limits_survive_review_and_pinned_driver_conversion(self):
        for name in (b"airtime_limit_short", b"airtime_limit_long"):
            for bad in (b"nan", b"inf", b"-1", b"100.01", b"0.001", b"0.29", b"1, 2"):
                self.assertFalse(self.start(USB + name + b" = " + bad + b"\n")["ok"])
        self.ret.assert_not_called()
        for limits in (b"airtime_limit_short = 0\n", b"airtime_limit_long = 100\n",
                       b"airtime_limit_short = 10\nairtime_limit_long = 1.5\n"):
            self.assertTrue(self.start(USB + limits)["ok"])
            self.assertEqual(self.opens[-1][1], USB + limits)
            self.finish()

    def test_missing_or_changed_private_snapshot_never_opens_and_releases_lock(self):
        real = m._write
        for payload in (None, USB.replace(b"13", b"14")):
            def write(path, data):
                if path.name != "config":
                    real(path, data)
                elif payload is not None:
                    real(path, payload)
            with patch.object(m, "_write", side_effect=write):
                self.assertFalse(self.start()["ok"])
            with m._exclusive(self.profile):
                self.assertFalse(self.start()["ok"])
            self.ret.assert_not_called()
        self.assertTrue(self.start()["ok"])

    def test_path_parser_cannot_hide_required_settings_inside_comments(self):
        # A binary file splits only at LF. Decoding then splitlines() would
        # make these settings look active although RNS sees a single comment.
        for sep in (b"\r", b"\xc2\x85", b"\xe2\x80\xa8"):
            for key in (b"share_instance", b"enable_transport", b"frequency"):
                self.assertFalse(self.start(USB.replace(key, b"# comment" + sep + key))["ok"])
        self.ret.assert_not_called()
        self.assertTrue(self.start(USB.replace(b"\n", b"\r\n"))["ok"])

    def test_linked_storage_refused(self):
        try:
            (self.profile / "usb").symlink_to(self.source.parent, target_is_directory=True)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        self.assertFalse(self.start()["ok"])
        self.ret.assert_not_called()
        self.assertEqual(self.source.read_bytes(), USB)

    @unittest.skipIf(os.name == "nt", "requires POSIX mode bits")
    def test_permissive_cache_refused(self):
        root = self.profile / "usb"
        root.mkdir()
        root.chmod(0o755)
        self.assertFalse(self.start()["ok"])
        self.ret.assert_not_called()

    def test_prior_api_keeps_android_bootstrap_and_tcp_separate(self):
        empty = b"[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n"
        self.source.write_bytes(empty)
        self.assertFalse(self.start(empty)["ok"])
        self.assertTrue(json.loads(m.start(self.path, "", 0, "Test"))["ok"])
        self.assertEqual(self.opens[0], (self.source, empty))
        self.finish()
        self.assertTrue(json.loads(m.start(self.path, "127.0.0.1", 9001, "Test"))["ok"])
        self.assertEqual(self.opens[1][0], self.profile / "tcp" / "config")
        self.assertEqual(self.source.read_bytes(), empty)
        self.assertFalse((self.profile / "usb").exists())


if __name__ == "__main__":
    unittest.main()
