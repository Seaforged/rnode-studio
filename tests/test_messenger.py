"""Local regression tests for the clients. No devices, network or persisted test identities."""
from pathlib import Path
import json
import sys
import tempfile
from types import SimpleNamespace as Object
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "messenger"), str(ROOT / "android/app/src/main/python")]
import messenger as m
import radio_runtime as r


class ClientTest(unittest.TestCase):
    def test_pending_cleanup_shield_is_bounded(self):
        class FakeRouter:
            def clean_links(self):
                return "ran"
        router = m._router_class(Object(LXMRouter=FakeRouter), Object(Link=Object(PENDING=1)))()
        link = Object(status=1, last_data=0)
        router.direct_links = {1: link}
        with patch.object(m.time, "monotonic", side_effect=[50, 69, 70, 71]):
            self.assertIsNone(router.clean_links())
            self.assertIsNone(router.clean_links())
            self.assertEqual(router.clean_links(), "ran")
            self.assertIsNone(router.clean_links())
            link.last_data = 1
            self.assertEqual(router.clean_links(), "ran")
            link.status, link.last_data = 3, 0
            self.assertEqual(router.clean_links(), "ran")

    def test_addresses_and_text(self):
        self.assertEqual(m._address(" Ab" + "00" * 15), b"\xab" + bytes(15))
        for invalid in ["ab", "zz" * 16, "00" * 17, 23]:
            self.assertRaises(m.UserError, m._address, invalid)
        for invalid in [" ", "\x00", "\ud800", "\u2603" * 683]:
            self.assertRaises(m.UserError, m._text, invalid, 2048, "message")
        for host in ("wrong\nname", "a:1234", "url.invalid/path", "999.999.999.999"):
            self.assertRaises(m.UserError, m._tcp, host, 80)
        self.assertIn(b"target_host = ::1", m._tcp("::1", 4321))

    def test_profile_lock_and_history(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            with m._exclusive(folder):
                self.assertRaises(m.UserError, m._exclusive, folder)
            inbox = m._Inbox(folder, "test")
            inbox.L = Object(LXMessage=Object(DIRECT=1, OPPORTUNISTIC=2, SOURCE_UNKNOWN=3))
            inbox.dest = Object(hash=bytes(16))
            msg = Object(method=1, signature_validated=False, destination_hash=bytes(16),
                         source_hash=b"a" * 16, hash=b"b" * 32, content=b"hello")
            inbox.incoming(msg)
            self.assertEqual(len(inbox.rows), 0)
            msg.signature_validated = True
            inbox.incoming(msg)
            inbox.incoming(msg)
            self.assertEqual(len(inbox.rows), 1)
            inbox.add("8"*64, msg.source_hash, "world", True)
            loaded = m._Inbox(folder, "test")
            self.assertEqual([i["state"] for i in loaded.rows], ["received", "unconfirmed"])
            # Storage already exists. A missing identity must not create a new one.
            self.assertFalse(json.loads(m.start(d, "localhost", 8080, "test"))["ok"])
            self.assertFalse((folder / "identity").exists())
            inbox.file.write_bytes(b"truncated")
            self.assertRaises(m.UserError, m._Inbox, folder, "test")


class RadioTest(unittest.TestCase):
    def setUp(self):
        # No global Reticulum instance in unit tests. The integration test
        # exercises the actual Interface constructor in two isolated processes.
        def init(port):
            port.detached = port.online = False
        mock = patch.object(r.Interface, "__init__", init)
        mock.start()
        self.addCleanup(mock.stop)

    def test_codec(self):
        raw = b"\xc0\x00\xdb\xdc\xdb\xdd\xc0"
        self.assertEqual(r.frame(0, b"\xc0\xdb"), raw)
        parser = r.Decoder()
        self.assertEqual([packet for n in raw for packet in parser.feed([n])], [(0, b"\xc0\xdb")])
        self.assertEqual(list(parser.feed(b"\xc0\x00\xdb\xdd\xdb\x03\xc0")), [])
        self.assertEqual(list(parser.feed(b"\xc0\x00" + b"x"*509 + raw)), [(0, b"\xc0\xdb")])

    def test_limits(self):
        for host in ("", "example.invalid", "127.0.0.1", "::1", "192.168.1.1:7633"):
            self.assertRaises(m.UserError, r.Wifi.address, host)
        for n in (0, 12, 15):
            self.assertRaises(m.UserError, r.radio_params, 915000000, 125000, 7, 5, n)

    def test_status_error_after_configuration_detaches_radio(self):
        session = Object(rns=Object(_add_interface=lambda radio: None))
        for confirmed in (True, False):
            with tempfile.TemporaryDirectory() as folder, \
                    patch.object(m, "start", return_value='{"ok":true}'), \
                    patch.object(m, "_active", return_value=session), \
                    patch.object(m, "status", return_value='{"ok":false}'), \
                    patch.object(m, "shutdown") as stop, patch.object(r, "Wifi"), \
                    patch.object(r, "Radio") as factory, patch.object(r, "_radio", None):
                radio = factory.return_value
                radio.online = radio.changed = True
                radio.standby = confirmed
                with patch.object(r.RNS.Transport, "interfaces", [radio]):
                    result = json.loads(r.start_radio(folder, "Test", "10.0.0.1", 915000000, 125000, 7, 5, 13))
                self.assertFalse(result["ok"])
                self.assertIn("storage" if confirmed else "Radio off not confirmed", result["error"])
                radio.detach.assert_called_once()
                stop.assert_called_once()
                self.assertIsNone(r._radio)

    def test_readback_and_failed_standby(self):
        sent = []
        reads = iter([b"\xc0\x08F\xc0", b"\xc0G?\xc0", b"\xc0P\x01V\xc0", b"\xc0\x06\x00\xc0"])
        port = Object(write=sent.append, close=lambda: None, poll=reads.__next__)
        params = r.radio_params(915000000, 125000, 7, 5, 13)
        prefix = list(reads)
        for state in (0, 1):
            entries = prefix[:3] + [r.frame(6, bytes([state]))]
            entries += [r.frame(cmd, val) for cmd, val in params]
            entries += [r.frame(6, b"\x01"), r.frame(*params[0]), r.frame(*params[1]), r.frame(3, b"\x0e")]
            port.poll = iter(entries).__next__
            sent.clear()
            radio = r.Radio(port, 5000)
            self.assertRaises(m.UserError, radio.configure, params)
            radio.detach()
            self.assertFalse(radio.standby)
            self.assertFalse(radio.online)
            if state:
                self.assertEqual(len(sent), 4)
            else:
                self.assertEqual(sent[-1], b"\xc0\x06\x00\xc0")

    def test_error_after_reply_is_retained(self):
        port = Object(write=lambda data: None, poll=lambda: b"\xc0\x08F\xc0\xc0\x90\x01\xc0")
        self.assertRaises(m.UserError, r.Radio(port, 5000).expect, 8, b"s", b"F")


if __name__ == "__main__":
    unittest.main()
