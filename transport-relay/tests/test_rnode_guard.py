"""Focused guard failures at pinned RNode/serial seams. All USB and ports are fake."""
import dataclasses
import hashlib
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rnode_guard as rg

CONFIG = dict(port="COM42", frequency=915000000, bandwidth=125000, txpower=13,
              spreadingfactor=7, codingrate=5)
BINDING = rg.USBBinding("COM42", "COM42", 0x303a, 0x1001, "SYNTHETIC-USB", "test-location", "test-interface")


def rom():
    value = bytearray(200)
    value[:11] = b"\xc3\xc8\x01\x01\x02\x03\x04\x00\x00\x00\x02"
    value[11:27] = hashlib.md5(value[:11]).digest()
    value[0x9b] = 0x73
    return bytes(value)


class Clock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Timer:
    def __init__(self, seconds, callback):
        self.seconds, self.callback, self.daemon, self.cancelled = seconds, callback, False, False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


class Port:
    def __init__(self):
        self.port = None
        self.dtr = self.rts = True
        self.is_open = False
        self.opens = self.closes = 0
        self.rx = bytearray()
        self.writes = []
        self.state = 0
        self.rom = rom()
        self.image = next(value for value in rg.IMAGES if value != rg.CANDIDATE)
        self.stored_image = None
        self.role_flags = 0
        self.fail_read = self.fail_off = self.silent_off = False
        self.timeout_on = False
        self.open_barrier = None
        self.after_close = None
        self.silent = False

    def open(self):
        assert not self.dtr and not self.rts
        if self.open_barrier is not None:
            entered, release = self.open_barrier
            entered.set()
            assert release.wait(2)
        self.opens += 1
        self.is_open = True

    def close(self):
        self.closes += 1
        self.is_open = False
        if self.after_close is not None:
            self.after_close()

    def write(self, data):
        assert self.is_open
        assert data[:1] == data[-1:] == b"\xc0"
        op = data[1]
        body = data[2:-1].replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")
        self.writes.append((op, body))
        if op == 6 and body == b"\0" and self.fail_off:
            self.is_open = False
            raise OSError("fake USB loss")
        if op == 6 and body == b"\1" and self.timeout_on:
            from serial import SerialTimeoutException
            self.state = 1  # the modem may have accepted ON before the write timed out
            self.timeout_on = False
            raise SerialTimeoutException("fake partial or complete ON write")
        if self.silent or op == 6 and self.silent_off and body in (b"\0", b"\xff"):
            return len(data)
        replies = {8: b"F", 0x50: b"\x01\x56", 0x48: b"\x80", 0x47: b"\x3f", 0x51: self.rom}
        if op in replies:
            reply = replies[op]
        elif op == 0x60:
            image = self.stored_image if body == b"\1" and self.stored_image else self.image
            reply = body + bytes.fromhex(image)
        elif op == 6:
            if body != b"\xff":
                self.state = body[0]
            reply = bytes((self.state,))
        elif op == 0x77:
            reply = body + bytes((0, self.role_flags)) + bytes((117 if body[:4] == b"BGS1" else 71) - 15)
        elif op == 0:  # opaque user data: no fake echo or peer
            return len(data)
        else:
            raise AssertionError("unexpected fake command")
        self.rx.extend(rg._kiss(op, reply))
        return len(data)

    def read(self, size):
        if self.fail_read:
            raise OSError("fake USB loss")
        out = bytes(self.rx[:size])
        del self.rx[:size]
        return out


class Driver:
    """Only the methods/fields used at the pinned RNode API boundary."""
    def __init__(self, fixture, port="COM42"):
        self.fixture, self.port = fixture, port
        self.use_tcp = self.use_ble = False
        self.online = self.interface_ready = self.detached = False
        self.configures = self.reopens = self.detaches = 0
        self.received = []
        for key, attr, readback in rg._FIELDS:
            setattr(self, attr, CONFIG[key])
            setattr(self, readback, None)
        self.r_state, self.state = None, 0
        for key, attr, readback in rg._AIRTIME:
            setattr(self, attr, fixture.radio_config.get(key))
            setattr(self, readback, None)

    def open_port(self):
        raise AssertionError("unintercepted USB open")

    def configure_device(self):
        self.configures += 1
        for key, _, readback in rg._FIELDS:
            setattr(self, readback, self.fixture.readbacks.get(readback, CONFIG[key]))
        for key, _, readback in rg._AIRTIME:
            setattr(self, readback, self.fixture.readbacks.get(readback, self.fixture.radio_config.get(key)))
        self.setRadioState(1)
        if self.validateRadioState():
            self.online = self.interface_ready = True
        else:
            self.serial.close()

    def validateRadioState(self):
        raise AssertionError("unintercepted comparison")

    def setRadioState(self, state):
        self.state = state
        self.serial.write(rg._kiss(6, bytes((state,))))
        if state == 1:
            self.r_state = self.fixture.readbacks.get("r_state", 1)
            self.fixture.raw.rx.clear()  # stand in for the driver's reader consuming its ON reply

    def reconnect_port(self):
        self.reopens += 1
        self.open_port()

    def detach(self):
        self.detaches += 1

    def readLoop(self):
        pass

    def process_incoming(self, data):
        self.received.append(data)

    def process_outgoing(self, data):
        self.serial.write(rg._kiss(0, data))


class Fixture:
    def __init__(self, case):
        self.raw, self.clock, self.readbacks, self.created = Port(), Clock(), {}, []
        self.binding = BINDING
        self.radio_config = dict(CONFIG)
        self.rns = SimpleNamespace(Transport=SimpleNamespace(ready=False))

        def serial(*args, **kwargs):
            self.created.append((args, kwargs))
            return self.raw

        for target, value in (("_dependencies", lambda: (self.rns, SimpleNamespace(Serial=serial), Driver)),
                              ("snapshot", lambda _: self.binding), ("_now", self.clock.time),
                              ("_sleep", self.clock.sleep)):
            patcher = mock.patch.object(rg, target, value)
            patcher.start()
            case.addCleanup(patcher.stop)
        patcher = mock.patch.object(rg.threading, "Timer", Timer)
        patcher.start()
        case.addCleanup(patcher.stop)

    def start(self, guard):
        driver = Driver(self)
        driver.open_port()
        driver.configure_device()
        return driver


class BindingTests(unittest.TestCase):
    def test_snapshot_enumerates_only_and_is_immutable(self):
        import serial
        from serial.tools import list_ports
        info = SimpleNamespace(device="COM42", vid=BINDING.vid, pid=BINDING.pid,
                               serial_number=BINDING.serial_number, location=BINDING.location,
                               interface=BINDING.interface)
        with mock.patch.object(list_ports, "comports", return_value=[info]), mock.patch.object(serial, "Serial") as opened:
            found = rg.snapshot("COM42")
        self.assertEqual(found, BINDING)
        opened.assert_not_called()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            found.pid = 1


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self)

    def test_admitted_radio_has_strict_readbacks_and_verified_idempotent_off(self):
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = self.fx.start(guard)
            self.assertTrue(guard.check())
            self.assertEqual(guard.radios, (radio,))
            self.assertEqual(self.fx.raw.opens, 1)
            self.assertEqual(self.fx.created[0][0], (None, 115200))
            self.assertEqual(self.fx.created[0][1]["write_timeout"], 1)
            before = len(self.fx.raw.writes)
            guard.close()
            self.assertEqual(self.fx.raw.writes[before], (6, b"\0"))
            self.assertEqual(guard.cleanup, "off_confirmed")
            self.assertFalse(self.fx.raw.is_open)
            writes = list(self.fx.raw.writes)
            closes = self.fx.raw.closes
            guard.close()
            radio.detach()
            radio.process_outgoing(b"late")
            self.assertEqual(self.fx.raw.writes, writes)
            self.assertEqual(self.fx.raw.closes, closes)

    def test_missing_frequency_and_wrong_coding_rate_are_not_accepted(self):
        for field, value in (("r_frequency", None), ("r_cr", 6)):
            with self.subTest(field=field):
                self.fx.raw = Port()
                self.fx.readbacks = {field: value}
                with rg.Guard(CONFIG, BINDING) as guard:
                    self.fx.start(guard)
                    with self.assertRaises(rg.GuardError):
                        guard.check()
                    self.assertTrue(guard.lost.is_set())
                    self.assertEqual(guard.cleanup, "off_confirmed")

    def test_explicit_airtime_limit_requires_its_fresh_exact_readback(self):
        self.fx.radio_config["airtime_limit_short"] = 10.0
        for value in (None, 9.0, 10.0):
            with self.subTest(readback=value):
                self.fx.raw = Port()
                self.fx.readbacks = {"r_st_alock": value}
                with rg.Guard(self.fx.radio_config, BINDING) as guard:
                    self.fx.start(guard)
                    if value == 10.0:
                        self.assertTrue(guard.check())
                        guard.close()
                    else:
                        with self.assertRaises(rg.GuardError):
                            guard.check()
                    self.assertEqual(guard.cleanup, "off_confirmed")

    def test_changed_usb_binding_refuses_before_any_open_or_configuration(self):
        self.fx.binding = dataclasses.replace(BINDING, serial_number="ANOTHER-SYNTHETIC-USB")
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = Driver(self.fx)
            with self.assertRaises(rg.GuardError):
                radio.open_port()
            self.assertEqual(radio.configures, 0)
            self.assertEqual(self.fx.created, [])
            self.assertEqual(guard.cleanup, "not_opened")

    def test_invalid_rom_and_image_mismatch_refuse_before_configuration(self):
        for change in ("rom", "image"):
            with self.subTest(change=change):
                self.fx.raw = Port()
                if change == "rom":
                    self.fx.raw.rom = bytes(200)
                else:
                    self.fx.raw.stored_image = "0" * 64
                with rg.Guard(CONFIG, BINDING) as guard:
                    radio = Driver(self.fx)
                    with self.assertRaises(rg.GuardError):
                        radio.open_port()
                    self.assertEqual(radio.configures, 0)
                    self.assertNotIn((6, b"\1"), self.fx.raw.writes)
                    self.assertFalse(self.fx.raw.is_open)

    def test_preexisting_online_or_prepared_role_is_not_stolen(self):
        for busy in ("online", "role"):
            with self.subTest(busy=busy):
                self.fx.raw = Port()
                if busy == "online":
                    self.fx.raw.state = 1
                else:
                    self.fx.raw.image = rg.CANDIDATE
                    self.fx.raw.role_flags = 1
                with rg.Guard(CONFIG, BINDING) as guard:
                    radio = Driver(self.fx)
                    with self.assertRaises(rg.GuardError):
                        radio.open_port()
                    self.assertEqual(radio.configures, 0)
                    self.assertNotIn((6, b"\0"), self.fx.raw.writes)
                    self.assertNotIn((6, b"\1"), self.fx.raw.writes)
                    self.assertEqual(guard.cleanup, "off_unconfirmed")

    def test_candidate_checks_both_roles_without_stopping_them(self):
        self.fx.raw.image = rg.CANDIDATE
        with rg.Guard(CONFIG, BINDING) as guard:
            self.fx.start(guard)
            self.assertTrue(guard.check())
            roles = [body for op, body in self.fx.raw.writes if op == 0x77]
            self.assertEqual([body[:5] for body in roles], [b"BGS1\1", b"BRL1\1"])
            self.assertTrue(all(len(body) == 13 for body in roles))

    def test_loss_latches_and_never_reopens_or_programs_a_replacement(self):
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = self.fx.start(guard)
            self.fx.raw.fail_read = True
            with self.assertRaises(rg.GuardError):
                radio.serial.read(1)
            before = list(self.fx.raw.writes)
            self.fx.binding = dataclasses.replace(BINDING, serial_number="REPLACEMENT")
            radio.reconnect_port()
            with self.assertRaises(rg.GuardError):
                radio.open_port()
            with self.assertRaises(rg.GuardError):
                radio.serial.write(rg._kiss(1, bytes(4)))  # terminal loss permits no later reconfiguration
            guard.close()
            self.assertEqual(guard.cleanup, "port_lost")
            self.assertEqual(self.fx.raw.opens, 1)
            self.assertEqual(self.fx.raw.writes, before)

    def test_off_write_loss_and_missing_report_are_not_confirmed(self):
        for failure, expected in (("fail_off", "port_lost"), ("silent_off", "off_unconfirmed")):
            with self.subTest(failure=failure):
                self.fx.raw = Port()
                with rg.Guard(CONFIG, BINDING) as guard:
                    self.fx.start(guard)
                    setattr(self.fx.raw, failure, True)
                    guard.close()
                    self.assertEqual(guard.cleanup, expected)
                    self.assertFalse(self.fx.raw.is_open)

    def test_on_write_timeout_attempts_off_on_the_same_admitted_handle(self):
        self.fx.raw.timeout_on = True
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = Driver(self.fx)
            radio.open_port()
            before = len(self.fx.raw.writes)
            with self.assertRaises(rg.GuardError):
                radio.configure_device()
            self.assertTrue(guard.lost.is_set())
            guard.close()
            self.assertEqual(self.fx.raw.writes[before:], [(6, b"\1"), (6, b"\0"), (6, b"\xff")])
            self.assertEqual(guard.cleanup, "off_confirmed")
            self.assertEqual(self.fx.raw.opens, 1)
            self.assertFalse(self.fx.raw.is_open)

    def test_startup_silence_has_a_finite_read_bound(self):
        self.fx.raw.silent = True
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = Driver(self.fx)
            began = self.fx.clock.now
            with self.assertRaises(rg.GuardError):
                radio.open_port()
            self.assertLessEqual(self.fx.clock.now - began, rg.STARTUP_READ_SECONDS + 0.01)
            self.assertEqual(radio.configures, 0)
            self.assertFalse(self.fx.raw.is_open)

    def test_late_open_after_watchdog_close_is_retired_without_configuration(self):
        entered, release = threading.Event(), threading.Event()
        self.fx.raw.open_barrier = (entered, release)
        failures = []
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = Driver(self.fx)

            def opening():
                try:
                    radio.open_port()
                except rg.GuardError:
                    failures.append(True)

            child = threading.Thread(target=opening, daemon=True)
            child.start()
            try:
                self.assertTrue(entered.wait(1))
                guard._watchdog()
            finally:
                release.set()
            child.join(1)
            self.assertFalse(child.is_alive())
            self.assertEqual(failures, [True])
            self.assertEqual(radio.configures, 0)
            self.assertFalse(self.fx.raw.is_open)
            self.assertEqual(self.fx.raw.writes, [])
            self.assertEqual(guard.cleanup, "off_unconfirmed")

    def test_expected_reader_failure_from_final_close_preserves_off_confirmation(self):
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = self.fx.start(guard)

            def reader_unblocked_by_close():
                self.fx.raw.fail_read = True
                with self.assertRaises(rg.GuardError):
                    radio.serial.read(1)

            self.fx.raw.after_close = reader_unblocked_by_close
            guard.close()
            self.assertEqual(guard.cleanup, "off_confirmed")
            self.assertFalse(guard.lost.is_set())

    def test_tcp_is_untouched_and_owned_data_waits_for_transport_readiness(self):
        tcp = SimpleNamespace(detach=mock.Mock(), open_port=mock.Mock())
        original = (tcp.detach, tcp.open_port)
        with rg.Guard(CONFIG, BINDING) as guard:
            radio = self.fx.start(guard)
            before = list(self.fx.raw.writes)
            radio.process_incoming(b"early")
            radio.process_outgoing(b"early")
            self.assertEqual(radio.received, [])
            self.assertEqual(self.fx.raw.writes, before)
            self.fx.rns.Transport.ready = True
            radio.process_incoming(b"ready")
            radio.process_outgoing(b"ready")
            self.assertEqual(radio.received, [b"ready"])
            self.assertEqual(self.fx.raw.writes[-1], (0, b"ready"))
            self.assertEqual((tcp.detach, tcp.open_port), original)
        self.assertEqual((tcp.detach, tcp.open_port), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
