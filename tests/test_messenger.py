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
                return tuple(self.direct_links)
        router = m._router_class(Object(LXMRouter=FakeRouter), Object(Link=Object(PENDING=1)))()
        link = Object(status=1, last_data=0)
        router.direct_links = {1: link}
        with patch.object(m.time, "monotonic", side_effect=[50, 69, 70, 71, 72, 73]):
            self.assertEqual(router.clean_links(), ())
            self.assertEqual(router.clean_links(), ())
            self.assertEqual(router.clean_links(), (1,))
            self.assertEqual(router.clean_links(), (1,))
            link.last_data = 1
            self.assertEqual(router.clean_links(), (1,))
            link.status, link.last_data = 3, 0
            self.assertEqual(router.clean_links(), (1,))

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
            port.rxb = port.frxb = port.txb = 0
        mock = patch.object(r.Interface, "__init__", init)
        mock.start()
        self.addCleanup(mock.stop)

    def test_radio_send_preserves_the_post_dispatch_warning(self):
        response = dict(ok=True, address="ab"*16, connected=True,
                        messages=[dict(outgoing=True, state="unconfirmed")],
                        warning="Check the conversation before resending.")
        radio = Object(online=True)
        prep = Object(report=lambda port: dict(stamp="ready", announce_writes=1))
        with patch.object(r, "_radio", radio), patch.object(r, "_prep", prep), \
                patch.object(m, "send", return_value=json.dumps(response)) as send:
            actual = json.loads(r.send("de"*16, "test"))
        send.assert_called_once_with("de"*16, "test")
        self.assertEqual(actual, dict(response, stamp="ready", announce_writes=1))

    def test_radio_counters_cannot_change_the_send_outcome(self):
        def unavailable(port):
            raise RuntimeError("private detail")
        with patch.object(r, "_radio", Object(online=True)), patch.object(r, "_prep", Object(report=unavailable)):
            for response in [dict(ok=True, messages=[dict(outgoing=True, state="queued")]),
                             dict(ok=True, messages=[], warning="Already submitted"),
                             dict(ok=False, error="Path requested")]:
                with patch.object(m, "send", return_value=json.dumps(response)) as send:
                    actual = json.loads(r.send("de"*16, "test"))
                send.assert_called_once()
                if response["ok"] and "warning" not in response:
                    self.assertIn("before resending", actual.pop("warning"))
                self.assertEqual(actual, response)

    def test_disconnect_changes_only_the_view_of_queued_messages(self):
        radio = r.Radio(Object(close=lambda: None), 5000)
        radio.online = True
        with tempfile.TemporaryDirectory() as d, patch.object(r, "_radio", radio):
            inbox = m._Inbox(Path(d), "test")
            inbox.R = Object(Transport=Object(interfaces=[radio], STAMP_DESTINATIONS=False))
            inbox.dest = Object(hash=bytes(16))
            for i, state in enumerate(("received", "queued", "delivered", "failed", "unconfirmed")):
                ident = str(i)*64
                inbox.add(ident, b"a"*16, state, i > 0)
                if i > 1:
                    inbox.mark(ident, state)
            original = inbox.file.read_bytes()
            with patch.object(m, "_session", inbox):
                self.assertEqual(json.loads(r.status())["messages"], inbox.rows)
                radio.detach()
                view = json.loads(r.status())
                self.assertFalse(view["connected"])
                self.assertEqual([row["state"] for row in view["messages"]],
                                 ["received", "unconfirmed", "delivered", "failed", "unconfirmed"])
                self.assertEqual(inbox.file.read_bytes(), original)
                self.assertEqual(inbox.rows[1]["state"], "queued")
                # An in-flight receipt can land after the local interface stops.
                inbox.mark("1"*64, "delivered")
                self.assertEqual(json.loads(r.status())["messages"][1]["state"], "delivered")
                self.assertEqual(m._Inbox(Path(d), "test").rows[1]["state"], "delivered")

    def test_detach_during_send_report_preserves_submission(self):
        response = dict(ok=True, connected=True, messages=[dict(outgoing=True, state="queued")])
        # Neither offline stamp preparation nor temporarily unavailable
        # connectivity is a permanent direct-radio shutdown.
        waiting = dict(response, connected=False)
        for port in (None, r.Radio(Object(), 5000)):
            with patch.object(r, "_radio", port):
                self.assertEqual(json.loads(r._report(json.dumps(waiting))), waiting)
        for counters_ok in (True, False):
            radio = r.Radio(Object(close=lambda: None), 5000)
            radio.online = True

            def report(port):
                port.detach()
                if not counters_ok:
                    raise RuntimeError("unavailable")
                return dict(stamp="ready")

            with patch.object(r, "_radio", radio), patch.object(r, "_prep", Object(report=report)), \
                    patch.object(m, "send", return_value=json.dumps(response)) as send:
                result = json.loads(r.send("de"*16, "test"))
                send.assert_called_once()
                self.assertTrue(result["ok"])
                self.assertFalse(result["connected"])
                self.assertEqual(result["messages"][0]["state"], "unconfirmed")
                if not counters_ok:
                    self.assertIn("before resending", result["warning"])
                failed = dict(ok=False, error="Storage error")
                self.assertEqual(json.loads(r._report(json.dumps(failed))), failed)

    def test_recoverable_loss_during_report_keeps_retry_visible(self):
        radio = r.Radio(Object(close=lambda: None), 5000)
        radio.online = True
        response = dict(ok=True, connected=True, messages=[dict(outgoing=True, state="queued")])

        def report(port):
            counters = port.traffic()
            # Receive sees EOF after traffic() sampled the old, connected session.
            port.retry_until = port._elapsed() + 120
            port._close_port()
            return counters

        with patch.object(r, "_radio", radio), patch.object(r, "_prep", Object(report=report)), \
                patch.object(m, "send", return_value=json.dumps(response)) as send:
            result = json.loads(r.send("de"*16, "test"))
            send.assert_called_once()
            self.assertFalse(result["connected"])
            self.assertTrue(result["reconnecting"])
            self.assertEqual(result["messages"][0]["state"], "unconfirmed")
            # A later terminal close must also override a stale in-progress flag.
            radio.detach()
            final = json.loads(r._radio_reply(result))
            self.assertFalse(final["connected"] or final["reconnecting"])
            self.assertNotIn("reconnecting", json.loads(r._radio_reply(response)))
            failed = dict(ok=False, history="unsaved", messages=[dict(outgoing=True, state="queued")])
            partial = json.loads(r._report(json.dumps(failed)))
            self.assertFalse(partial["ok"] or partial["connected"])
            self.assertEqual(partial["history"], "unsaved")
            self.assertEqual(partial["messages"][0]["state"], "unconfirmed")

    def test_codec(self):
        raw = b"\xc0\x00\xdb\xdc\xdb\xdd\xc0"
        self.assertEqual(r.frame(0, b"\xc0\xdb"), raw)
        parser = r.Decoder()
        self.assertEqual([packet for n in raw for packet in parser.feed([n])], [(0, b"\xc0\xdb")])
        self.assertEqual(list(parser.feed(b"\xc0\x00\xdb\xdd\xdb\x03\xc0")), [])
        self.assertEqual(list(parser.feed(b"\xc0\x00" + b"x"*509 + raw)), [(0, b"\xc0\xdb")])

    def test_radio_traffic_counts_data_once_including_short_and_filtered(self):
        # Queue a frame at configuration, then interleave a control reply, DATA
        # and a split escape. Transport may accept, filter or omit accounting.
        def classify(data, interface):
            if data[0] == 1:
                interface.rxb += len(data)
            elif data[0] == 2:
                interface.frxb += len(data)
        good = b"\x01" * 18 + b"\xc0"
        short = b"\x02" * 18
        raw = r.frame(r.DETECT,b"F") + r.frame(r.DATA, short) + r.frame(r.DATA,good) + r.frame(r.DATA,b"\x03"*20)
        chunks = iter([raw[:raw.index(b"\xdb")+1], raw[raw.index(b"\xdb")+1:]])
        radio = r.Radio(Object(poll=chunks.__next__, close=lambda:None),5000)
        radio.online = True
        radio.early = [(good, False)]
        radio.owner = Object(inbound=classify)
        radio.receive()
        s = radio.traffic()
        self.assertEqual([s[k] for k in ("rx_bytes","rx_frames","rx_accepted","rx_filtered","rx_unclassified",
                                         "short_frames","short_bytes")], [76,4,38,18,20,1,18])
        self.assertEqual(s["rx_lengths"], (19,18,19,20))
        for length in range(1,19):
            radio._inbound(b"\x01"*length)
        self.assertEqual(radio.traffic()["rx_lengths"],tuple(range(7,19)))

    def test_signal_pair_requires_two_adjacent_valid_modem_reports(self):
        # RSSI and SNR are escaped bytes, sometimes split across TCP or BLE reads.
        signal = r.frame(0x23, b"\xc0") + r.frame(0x24, b"\xdb")
        data = r.frame(r.DATA, b"X" * 18)
        for gap in (b"", r.frame(r.DETECT, b"F"), r.frame(0x24, b""),
                    r.frame(0x23, b"XX"), b"\xc0\x00\xdb\x01\xc0",
                    b"\xc0\x00\xdb\xc0", r.frame(0, b"Y" * (r.MTU + 1))):
            raw = signal + gap + data + data
            for width in (1, 3, len(raw)):
                with self.subTest(gap=len(gap), width=width):
                    decoder = r.Decoder()
                    frames = [f for start in range(0, len(raw), width)
                              for f in decoder.tagged(raw[start:start+width])]
                    self.assertEqual([f[:2] for f in frames], list(r.Decoder().feed(raw)))
                    self.assertEqual([f[2] for f in frames[-2:]], [not gap, False])

    def test_signal_counts_survive_configure_and_keep_short_frames_separate(self):
        signal = r.frame(0x23, b"\x80") + r.frame(0x24, b"\x10")
        short, good = b"A" * 18, b"B" * 19
        chunks = iter((signal + r.frame(r.DATA, short) + r.frame(r.DETECT, b"F"),
                       signal + r.frame(r.DATA, good) + r.frame(r.DATA, short)))
        port = Object(poll=chunks.__next__, write=lambda data: None, close=lambda: None)
        radio = r.Radio(port, 5000)
        radio.online = radio.changed = True
        received = []
        radio.owner = Object(inbound=lambda data, interface: received.append(data))
        radio.expect(r.DETECT, b"s", b"F")
        radio.receive()
        self.assertEqual(received, [short, good, short])
        snapshot = radio.traffic()
        self.assertEqual((snapshot["rx_frames"], snapshot["rx_with_signal"]), (3, 2))
        self.assertEqual((snapshot["short_frames"], snapshot["short_with_signal"]), (2, 1))
        self.assertEqual(snapshot["rx_bytes"], 55)

    def test_open_but_silent_ble_no_longer_online(self):
        for responsive in (False,True):
            writes = []
            ticks = [0]
            def poll():
                ticks[0] += 1
                if ticks[0] > 25:
                    raise EOFError
                if responsive and writes and ticks[0] % 2 == 1:
                    return r.frame(r.DETECT,b"F")
                return b""
            port = r.Ble(None)
            port.write, port.poll, port.close = writes.append, poll, lambda:None
            radio = r.Radio(port,5000)
            radio.online = True
            with patch.object(r.time,"monotonic",side_effect=lambda: ticks[0]):
                radio.receive()
            self.assertFalse(radio.online)
            self.assertTrue(radio.detached)
            self.assertGreaterEqual(len(writes), 2)
            self.assertEqual(set(writes), {r.frame(r.DETECT,b"s")})
            self.assertEqual(ticks[0] > 10, responsive)

    def test_total_setup_time_and_independent_standby(self):
        clock, sent = [0], []
        def write(data):
            sent.append(data[1])
            clock[0] += 3 if data != r.frame(r.STATE,b"\0") else 0.1
        def poll():
            return r.frame(sent[-1],b"\0")
        radio = r.Radio(Object(write=write,poll=poll,close=lambda:None),5000)
        with patch.object(r.time,"monotonic",side_effect=lambda:clock[0]):
            def slow(cmd,data,expected,timeout=4,**kwargs):
                if cmd == r.STATE and data == b"\0":
                    return real(cmd,data,expected,timeout,**kwargs)
                return real(cmd,data,b"\0",timeout,**kwargs)
            real = radio.expect
            with patch.object(radio,"expect",side_effect=slow):
                self.assertRaisesRegex(m.UserError, "timed out", radio.configure,
                                       r.radio_params(915000000,125000,7,5,13))
            self.assertFalse(radio.online)
            radio.detach()
        self.assertTrue(radio.standby)
        self.assertEqual(sent[-2:],[r.STATE,r.LEAVE])

    def test_cleanup_survives_cancellation_failure(self):
        def fail():
            raise RuntimeError("private detail")
        radio = Object(standby=False,detach=lambda:setattr(radio,"standby",True))
        with patch.object(r,"_prep",Object(stop=fail)), patch.object(r,"_radio",radio), \
                patch.object(m,"shutdown",return_value='{"ok":true}') as stop:
            result = json.loads(r.shutdown())
        stop.assert_called_once()
        self.assertTrue(result["standby_confirmed"])
        self.assertFalse(result["ok"])
        self.assertNotIn("private detail",result["error"])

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
            with self.assertRaises(m.UserError) as error:
                radio.configure(params)
            radio.detach()
            self.assertFalse(radio.standby)
            self.assertFalse(radio.online)
            if state:
                self.assertIn("already active", str(error.exception))
                self.assertEqual(len(sent), 4)
            else:
                self.assertEqual(sent[-1], b"\xc0\x06\x00\xc0")

    def test_error_after_reply_is_retained(self):
        port = Object(write=lambda data: None, poll=lambda: b"\xc0\x08F\xc0\xc0\x90\x01\xc0")
        self.assertRaises(m.UserError, r.Radio(port, 5000).expect, 8, b"s", b"F")


if __name__ == "__main__":
    unittest.main()
