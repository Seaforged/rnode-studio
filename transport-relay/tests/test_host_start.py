"""Host orchestration boundaries; synthetic profiles and objects, no device handles."""
import contextlib
import io
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_relay import Workspace, relay

MIXED = b'''[reticulum]
share_instance = no
enable_transport = yes
[interfaces]
[[Radio]]
type = RNodeInterface
enabled = yes
port = COM10
frequency = 915000000
bandwidth = 125000
txpower = 13
spreadingfactor = 7
codingrate = 5
[[Local hub]]
type = TCPServerInterface
enabled = yes
listen_ip = 127.0.0.1
listen_port = 4242
'''
RADIO_ONLY = MIXED.split(b'[[Local hub]]')[0]  # the forwarder role: one RNode and no listener


class HostStart(unittest.TestCase):
    def setUp(self):
        self.space = Workspace()
        self.addCleanup(self.space.close)
        self.profile, _ = self.space.profile('relay')
        (self.profile / 'interface.config').write_bytes(MIXED)
        lock = relay._lock
        def tracked(path):
            handle = lock(path)
            if handle is not None:
                self.addCleanup(handle.close)
            return handle
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(relay, '_lock', side_effect=tracked))
        self.output = self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.guard_module = SimpleNamespace(snapshot=mock.Mock(return_value=('synthetic-usb',)), Guard=mock.Mock(),
                                            GuardError=type('GuardError', (Exception,), {}))
        self.stack.enter_context(mock.patch.dict(sys.modules, rnode_guard=self.guard_module))

    def test_mixed_check_does_not_even_snapshot_or_construct_a_guard(self):
        with mock.patch.object(relay.RNS, 'Reticulum') as runtime:
            self.assertEqual(relay.check(self.profile, '1'), 0)
        runtime.assert_not_called()
        self.guard_module.snapshot.assert_not_called()
        self.guard_module.Guard.assert_not_called()
        self.assertFalse((self.profile / 'reticulum/config').exists())

    def test_changed_or_missing_usb_is_a_refusal_before_any_start(self):
        self.guard_module.snapshot.side_effect = self.guard_module.GuardError('synthetic absent device')
        with mock.patch.object(relay.RNS, 'Reticulum') as runtime:
            with self.assertRaises(relay.Refused):
                relay.start(self.profile, '1', ask=lambda _: self.fail('must refuse before question'))
        runtime.assert_not_called()
        self.guard_module.Guard.assert_not_called()

    def test_usb_claim_uses_canonical_device_not_path_alias(self):
        fields = dict(device='/dev/ttyUSB0', vid=123, pid=456, serial_number='synthetic', location='1', interface=None)
        first = SimpleNamespace(port='/dev/ttyUSB0', **fields)
        alias = SimpleNamespace(port='/dev/serial/by-id/synthetic', **fields)
        self.assertEqual(relay._radio_claim(first), relay._radio_claim(alias))

    def test_mixed_cancel_does_not_open_or_claim_any_interface(self):
        with mock.patch.object(relay, '_claim') as tcp, mock.patch.object(relay, '_radio_claim') as usb, \
                mock.patch.object(relay.RNS, 'Reticulum') as runtime:
            self.assertEqual(relay.start(self.profile, '1', ask=lambda _: 'no'), 1)
        runtime.assert_not_called(); tcp.assert_not_called(); usb.assert_not_called()
        self.guard_module.Guard.assert_not_called()
        self.assertFalse((self.profile / 'reticulum/config').exists())

    def test_pending_stop_also_prevents_mixed_start(self):
        def answer(_):
            (self.profile / 'stop').touch()
            return 'yes'
        with mock.patch.object(relay.RNS, 'Reticulum') as runtime:
            self.assertEqual(relay.start(self.profile, '1', ask=answer), 1)
        runtime.assert_not_called(); self.guard_module.Guard.assert_not_called()

    def test_unconfirmed_radio_cleanup_is_not_a_success_exit(self):
        events = []
        def exited(code):
            raise SystemExit(code)
        radio = type('RNodeInterface', (), dict(rxb=3, txb=4))()
        server = type('TCPServerInterface', (), dict(spawned_interfaces=[], rxb=5, txb=6, online=True))()
        class Guard:
            radios = (radio,)
            cleanup = 'off_unconfirmed'
            lost = SimpleNamespace(is_set=lambda: False)
            def __enter__(self): return self
            def __exit__(self, *_): events.append('guard-exit')
            def close(self): events.append('radio-off-attempt')
        self.guard_module.Guard.return_value = Guard()
        with mock.patch.object(relay.RNS, 'Reticulum') as runtime, \
                mock.patch.object(relay, '_effective', return_value=None), \
                mock.patch.object(relay, '_own_interfaces', return_value=[radio, server]), \
                mock.patch.object(relay, '_free', return_value=True), \
                mock.patch.object(relay, '_own'), mock.patch.object(relay.signal, 'signal'), \
                mock.patch.object(relay.time, 'sleep', side_effect=lambda _: (self.profile / 'stop').touch()), \
                mock.patch.object(relay, '_end_workers', side_effect=lambda: events.append('workers')), \
                mock.patch.object(relay.os, '_exit', side_effect=exited):
            runtime.exit_handler.side_effect = lambda: events.append('reticulum')
            with self.assertRaises(SystemExit) as ended:
                relay.start(self.profile, '1', ask=lambda _: 'yes')
        self.assertEqual(ended.exception.code, 1)
        self.assertEqual(events, ['radio-off-attempt', 'reticulum', 'workers', 'guard-exit'])
        self.assertIn('off_unconfirmed', self.output.getvalue())

    def test_mixed_status_counts_interfaces_without_delivery_claims(self):
        found = relay.review(MIXED)
        record = relay._Record(self.profile, found, 9999999999)
        server = SimpleNamespace(spawned_interfaces=[1, 2], rxb=7, txb=11)
        guard = SimpleNamespace(radios=(SimpleNamespace(rxb=13, txb=17),))
        record.tick(server, guard)
        row = json.loads((self.profile / 'status').read_text())
        self.assertEqual((row['rx'], row['tx'], row['clients'], row['radio']), (20, 28, 2, True))
        self.assertNotIn('delivered', row)

    def test_radio_only_check_and_cancel_name_one_radio_and_claim_nothing(self):
        (self.profile / 'interface.config').write_bytes(RADIO_ONLY)
        found = relay.review(RADIO_ONLY)
        self.assertEqual((found['radio']['port'], found['server'], found['port']), ('COM10', None, None))
        self.assertNotIn(b'TCPServerInterface', found['config'])
        with mock.patch.object(relay, '_claim') as tcp, mock.patch.object(relay, '_free') as bind, \
                mock.patch.object(relay, '_radio_claim') as usb, mock.patch.object(relay.RNS, 'Reticulum') as runtime:
            self.assertEqual(relay.check(self.profile, '1'), 0)
            self.guard_module.snapshot.assert_not_called()
            self.assertEqual(relay.start(self.profile, '1', ask=lambda _: 'no'), 1)
        for unused in (tcp, bind, usb, runtime, self.guard_module.Guard):
            unused.assert_not_called()
        self.guard_module.snapshot.assert_called_once_with('COM10')  # enumeration only, before the question
        shown = self.output.getvalue()
        self.assertEqual(shown.count('one guarded USB RNode on COM10'), 2)
        self.assertNotIn('TCP', shown)
        self.assertFalse((self.profile / 'reticulum/config').exists())

    def test_radio_only_session_owns_one_radio_and_reports_its_cleanup(self):
        """Real start, _effective, status writer and formatter; synthetic Guard, Reticulum and Transport."""
        (self.profile / 'interface.config').write_bytes(RADIO_ONLY)
        found = relay.review(RADIO_ONLY)
        binding = SimpleNamespace(device='COM10', vid=123, pid=456, serial_number='synthetic', location='1', interface=None)
        self.guard_module.snapshot.return_value = binding
        self.addCleanup(lambda: relay._radio_claim(binding).unlink(missing_ok=True))
        radio = type('RNodeInterface', (), dict(rxb=3, txb=4, online=True, detached=False))()
        transport = SimpleNamespace(interfaces=[radio], identity=relay._checked(self.profile), path_table={},
                                    link_table={}, path_table_lock=threading.Lock(),
                                    link_table_lock=threading.Lock(), interfaces_lock=threading.Lock())
        def exited(code):
            raise SystemExit(code)
        for ending, cleanup, code, reason in (
                ('stop', 'off_confirmed', 0, 'Stopped with the stop command.'),
                ('expiry', 'off_confirmed', 0, 'The session ended.'),
                ('expiry', 'off_unconfirmed', 1, 'The session ended.'),
                ('lost', 'port_lost', 1, 'The USB RNode was lost. No automatic reopen was attempted.')):
            with self.subTest(ending=ending, cleanup=cleanup):
                events, held, clock, asked = [], [], [1000.0], []
                class Guard:
                    radios = (radio,)
                    cleanup = 'not_opened'  # as the real guard: the result exists only after close()
                    lost = threading.Event()
                    def __enter__(self): return self
                    def __exit__(self, *_): events.append('guard-exit')
                    def check(self): return True
                    def close(self):
                        events.append('radio-off-attempt')
                        self.cleanup = cleanup
                guard = Guard()
                self.guard_module.Guard.reset_mock()
                self.guard_module.Guard.return_value = guard
                lock = relay._lock
                def kept(path):
                    handle = lock(path)
                    if handle is not None:
                        held.append(handle)
                    return handle
                def running(_):
                    events.append('second-owner' if relay._lock(relay._radio_claim(binding)) else 'radio-owned')
                    relay.status(self.profile)
                    if ending == 'stop':
                        (self.profile / 'stop').touch()
                    elif ending == 'lost':
                        guard.lost.set()
                    else:
                        clock[0] += 61
                self.output.seek(0), self.output.truncate()
                with mock.patch.object(relay.RNS, 'Reticulum') as runtime, \
                        mock.patch.object(relay.RNS, 'Transport', transport), \
                        mock.patch.object(relay, '_lock', side_effect=kept), \
                        mock.patch.object(relay, '_claim', side_effect=AssertionError('no listener to claim')), \
                        mock.patch.object(relay, '_free', side_effect=AssertionError('no listener to bind')), \
                        mock.patch.object(relay, '_own'), mock.patch.object(relay.signal, 'signal'), \
                        mock.patch.object(relay.time, 'monotonic', side_effect=lambda: clock[0]), \
                        mock.patch.object(relay.time, 'sleep', side_effect=running), \
                        mock.patch.object(relay, '_end_workers', side_effect=lambda: events.append('workers')), \
                        mock.patch.object(relay.os, '_exit', side_effect=exited):
                    runtime.get_instance.return_value = SimpleNamespace(
                        is_standalone_instance=True, is_shared_instance=False, is_connected_to_shared_instance=False)
                    runtime.transport_enabled.return_value = True
                    for service in ('remote_management_enabled', 'probe_destination_enabled', 'publish_blackhole_enabled'):
                        getattr(runtime, service).return_value = False
                    runtime.exit_handler.side_effect = lambda: events.append('reticulum')
                    with self.assertRaises(SystemExit) as ended:
                        relay.start(self.profile, '1', ask=lambda text: asked.append(text) or 'yes')
                for handle in held:
                    handle.close()  # the real host keeps its claims until its process ends
                shown = self.output.getvalue()
                self.assertEqual(ended.exception.code, code, shown)
                self.assertEqual(len(asked), 1)
                self.guard_module.snapshot.assert_called_with('COM10')
                self.guard_module.Guard.assert_called_once_with(found['radio'], binding)
                self.assertEqual(events, ['radio-owned', 'radio-off-attempt', 'reticulum', 'workers', 'guard-exit'])
                self.assertEqual((self.profile / 'reticulum/config').read_bytes(), found['config'])
                for line in ('Interface: guarded USB RNode; no local TCP listener\n',
                             'Guarded USB RNode interface at sample: online\n', 'Programs connected now: 0\n',
                             'Bytes through the interface: 3 received, 4 sent\n', 'Topology sample complete: yes;',
                             f'USB cleanup: {cleanup}. No port was reopened for cleanup.\n',
                             reason + ' No local listener was opened.\n'):
                    self.assertIn(line, shown)
                self.assertNotIn('TCP', shown.replace('no local TCP listener', ''))
                self.assertFalse((self.profile / 'status').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
