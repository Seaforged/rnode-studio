"""Pure Transport configuration admission. No profiles, serial ports or sockets."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import host_config as config

CORE = b"[reticulum]\nshare_instance = no\nenable_transport = yes\n[interfaces]\n"
TCP = (b"[[Local hub]]\ntype = TCPServerInterface\nenabled = yes\n"
       b"listen_ip = 127.0.0.1\nlisten_port = 4242\n")
RADIO = (b"[[USB radio]]\ntype = RNodeInterface\nenabled = yes\nport = COM10\n"
         b"frequency = 915000000\nbandwidth = 125000\ntxpower = 13\n"
         b"spreadingfactor = 7\ncodingrate = 5\n")


class Review(unittest.TestCase):
    def refused(self, raw, *, windows=True):
        with self.assertRaises(config.Refused) as caught:
            config.review(raw, windows=windows)
        return str(caught.exception)

    def test_existing_tcp_bytes_and_aliases_are_unchanged(self):
        found = config.review(CORE + TCP)
        self.assertEqual(found, dict(name="Local hub", port=4242, config=CORE + TCP,
                                     radio=None, server=dict(name="Local hub", port=4242)))
        loose = (CORE + TCP).replace(b"share_instance = no", b"share_instance = False # off")
        loose = loose.replace(b"enabled = yes", b"enabled = On").replace(b"\n", b"\r\n")
        self.assertEqual(config.review(loose), found)
        legacy = (CORE + TCP).replace(b"TCPServerInterface", b"RNodeInterface")
        self.assertIn("cannot run Transport on an RNode", self.refused(legacy))
        for key in ("device", "prefer_ipv6"):
            self.assertIn("listens on 127.0.0.1 only", self.refused(CORE + TCP + key.encode() + b" = no\n"))

    def test_radio_is_explicit_and_has_no_listener_alias(self):
        found = config.review(CORE + RADIO, windows=True)
        self.assertEqual(found["config"], CORE + RADIO)
        self.assertEqual((found["name"], found["port"], found["server"]), ("USB radio", None, None))
        self.assertEqual(found["radio"], dict(name="USB radio", port="COM10", frequency=915000000,
                                             bandwidth=125000, txpower=13, spreadingfactor=7, codingrate=5))
        self.assertFalse(any(key.startswith("airtime_") for key in found["radio"]))

    def test_mixed_order_is_canonical_and_round_trips(self):
        first = config.review(CORE + TCP + RADIO, windows=True)
        self.assertEqual(first["config"], CORE + RADIO + TCP)
        self.assertEqual(first, config.review(CORE + RADIO + TCP, windows=True))
        self.assertEqual(first, config.review(first["config"], windows=True))
        self.assertEqual((first["name"], first["port"]), ("Local hub", 4242))
        self.assertEqual(first["radio"]["port"], "COM10")

    def test_local_device_spelling_only_and_platform_boundary(self):
        for port in ("COM1", "COM10", "COM999"):
            with self.subTest(port=port):
                raw = (CORE + RADIO).replace(b"COM10", port.encode())
                self.assertEqual(config.review(raw, windows=True)["radio"]["port"], port)
                self.refused(raw, windows=False)
        for port in ("/dev/ttyACM0", "/dev/ttyUSB1", "/dev/serial/by-id/usb-RNode+1:0", "/dev/pts/7"):
            with self.subTest(port=port):
                raw = (CORE + RADIO).replace(b"COM10", port.encode())
                self.assertEqual(config.review(raw, windows=False)["radio"]["port"], port)
                self.refused(raw, windows=True)
        for port in ("COM0", "COM01", "COM1000", "com10", "tcp://127.0.0.1:4242", "Bluetooth", "COM10,COM11"):
            with self.subTest(port=port):
                self.refused((CORE + RADIO).replace(b"COM10", port.encode()))
        for port in ("/dev/", "/dev//ttyACM0", "/dev/../ttyACM0", "/dev/./ttyACM0", "/tmp/ttyACM0"):
            with self.subTest(port=port):
                self.refused((CORE + RADIO).replace(b"COM10", port.encode()), windows=False)

    def test_radio_limit_endpoints_and_discrete_bandwidths(self):
        cases = {b"frequency = 915000000": (863000000, 870000000, 902000000, 928000000),
                 b"bandwidth = 125000": (125000, 250000, 500000), b"txpower = 13": (13, 14),
                 b"spreadingfactor = 7": (7, 12), b"codingrate = 5": (5, 8)}
        for line, values in cases.items():
            key = line.split(b" = ")[0].decode()
            for value in values:
                with self.subTest(key=key, value=value):
                    raw = (CORE + RADIO).replace(line, key.encode() + b" = " + str(value).encode())
                    self.assertEqual(config.review(raw, windows=True)["radio"][key], value)
        bad = {b"frequency = 915000000": (862999999, 870000001, 901999999, 928000001),
               b"bandwidth = 125000": (124999, 125001, 250001, 500001), b"txpower = 13": (12, 15),
               b"spreadingfactor = 7": (6, 13), b"codingrate = 5": (4, 9)}
        for line, values in bad.items():
            for value in (*values, "13.0", "-1", "1e3", "1,2"):
                with self.subTest(line=line, value=value):
                    self.refused((CORE + RADIO).replace(line, line.split(b" = ")[0] + b" = " + str(value).encode()))

    def test_each_radio_setting_is_required_without_defaults(self):
        for key in ("type", "enabled", "port") + config.RADIO:
            raw = b"\n".join(line for line in (CORE + RADIO).split(b"\n") if not line.startswith(key.encode() + b" = "))
            with self.subTest(key=key):
                self.refused(raw)

    def test_optional_airtime_is_exact_and_preserves_the_reviewed_value(self):
        for value in ("0", "0.01", "0.010", "1.25", "100", "100.00"):
            with self.subTest(value=value):
                raw = CORE + RADIO + ("airtime_limit_long = " + value + "\nairtime_limit_short = " + value + "\n").encode()
                found = config.review(raw, windows=True)
                self.assertEqual(found["radio"]["airtime_limit_short"], value)
                self.assertEqual(found["radio"]["airtime_limit_long"], value)
                self.assertTrue(found["config"].endswith(("airtime_limit_short = " + value +
                                                       "\nairtime_limit_long = " + value + "\n").encode()))
        for value in ("-1", "100.01", "0.001", "1e1", "nan", "1.2345", "0.29"):
            with self.subTest(value=value):
                self.refused(CORE + RADIO + ("airtime_limit_short = " + value + "\n").encode())

    def test_hidden_interfaces_and_ambiguous_types_are_refused(self):
        self.assertIn("exactly one interface", self.refused(CORE + TCP + b"[[Other]]\ntype = TCPServerInterface\n"))
        cases = [CORE, CORE + TCP + TCP.replace(b"Local hub", b"Other hub"),
                 CORE + RADIO + RADIO.replace(b"USB radio", b"Other radio"),
                 CORE + TCP + RADIO + TCP.replace(b"Local hub", b"Other hub"),
                 CORE + TCP + b"hidden = yes\n", CORE + RADIO + b"[[[nested]]]\ntype = RNodeInterface\n",
                 CORE + TCP + b"[logging]\nloglevel = 7\n", b"hidden = yes\n" + CORE + TCP]
        for kind in (b"AutoInterface", b"TCPClientInterface", b"UDPInterface", b"SerialInterface", b"RNodeInterface, TCPServerInterface"):
            cases.append((CORE + TCP).replace(b"TCPServerInterface", kind))
        for raw in cases:
            with self.subTest(raw=raw):
                self.refused(raw)

    def test_aliases_ifac_discovery_and_unspecified_options_are_refused(self):
        for base in (CORE + TCP, CORE + RADIO):
            for key in ("interface_enabled", "mode", "interface_mode", "network_name", "networkname",
                        "passphrase", "pass_phrase", "ifac_size", "discoverable", "discovery_name",
                        "outgoing", "id_callsign", "id_interval", "flow_control", "baudrate", "unknown"):
                with self.subTest(base=base, key=key):
                    self.refused(base + key.encode() + b" = DO-NOT-ECHO\n")
        for raw in ((CORE + TCP).replace(b"enabled = yes", b"enabled = no"),
                    (CORE + RADIO).replace(b"enabled = yes", b"enabled = no"),
                    (CORE + TCP).replace(b"share_instance = no", b"share_instance = yes"),
                    (CORE + TCP).replace(b"enable_transport = yes", b"enable_transport = no"),
                    (CORE + TCP).replace(b"enable_transport = yes", b"enable_transport = yes\nrespond_to_probes = yes")):
            self.refused(raw)

    def test_listener_stays_loopback_with_explicit_valid_port(self):
        for address in (b"0.0.0.0", b"localhost", b"::1", b"127.0.0.2", b"192.0.2.1"):
            self.refused((CORE + TCP).replace(b"127.0.0.1", address))
        for value in (b"0", b"1023", b"65536", b"042420", b"4242.0", b"4242,4243"):
            self.refused((CORE + TCP).replace(b"4242", value))
        for value in (1024, 65535):
            self.assertEqual(config.review((CORE + TCP).replace(b"4242", str(value).encode()))["port"], value)

    def test_invalid_input_duplicates_references_and_names_are_value_free(self):
        cases = [b"", None, bytearray(CORE + TCP), b"#" * (config.LIMIT + 1), b"\xff", b"\xef\xbb\xbf" + CORE + TCP,
                 CORE + TCP + b"\0", (CORE + TCP).replace(b"enabled = yes", b"enabled = yes\nenabled = yes"),
                 CORE + TCP + TCP, (CORE + TCP).replace(b"127.0.0.1", b"%(DO-NOT-ECHO)s"),
                 (CORE + RADIO).replace(b"COM10", b"%(DO-NOT-ECHO)s")]
        cases += [(CORE + TCP).replace(b"Local hub", name) for name in
                  (b"-bad", b"bad/DO-NOT-ECHO", b"a" * 49, b"a%DO-NOT-ECHO")]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertNotIn("DO-NOT-ECHO", self.refused(raw))

    def test_missing_parser_is_a_value_free_refusal(self):
        with mock.patch.object(config.importlib.util, "find_spec", return_value=None):
            self.assertIn("not installed", self.refused(CORE + TCP))

    def test_review_does_not_import_rns_runtime_or_open_anything(self):
        code = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
seen=[]
write_flags=os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_APPEND|os.O_TRUNC
def hook(event, args):
    if event.startswith(('socket.', 'subprocess.', 'os.system', 'os.exec', 'os.spawn', 'os.posix_spawn')):
        seen.append(event)
    elif event=='open' and isinstance(args[2], int) and args[2]&write_flags:
        seen.append('file-write')
sys.addaudithook(hook)
import host_config
found=host_config.review(bytes.fromhex(sys.argv[2]), windows=True)
print(json.dumps(dict(events=seen,rns='RNS' in sys.modules,serial='serial' in sys.modules,
                     tkinter='tkinter' in sys.modules,radio=found['radio'] is not None,server=found['server'] is not None)))
'''
        run = subprocess.run([sys.executable, "-IB", "-c", code, str(HERE.parent), (CORE + RADIO + TCP).hex()],
                             capture_output=True, text=True, check=True, timeout=20)
        self.assertEqual(json.loads(run.stdout), dict(events=[], rns=False, serial=False, tkinter=False,
                                                      radio=True, server=True))


if __name__ == "__main__":
    unittest.main()
