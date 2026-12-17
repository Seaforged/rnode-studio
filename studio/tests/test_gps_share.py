"""Synthetic data only. All RNS instances live in child processes on IPv4 loopback."""
import json
import os
from pathlib import Path
import queue
import secrets
import struct
import subprocess
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gps_share as gps  # noqa: E402

COMMAND = [sys.executable, "-I", str(ROOT / "gps_share.py")]
# Includes binary CR, LF and both KISS escapes. This is a decoded frame, not a hex string.
FIX = bytes.fromhex("475053 01 7f 09 01 00 00000019 0a0dc0db bfc01234 fffffc18 0064 6553f100 000a")


def test_binary_layout_and_boundaries():
    assert len(FIX) == gps.FRAME.size == 32
    gps.validate(FIX)
    for lat, lon in [(0, 0), (-900000000, 1800000000), (900000000, -1800000000)]:
        frame = FIX[:4] + b'\x07\x00\x01\x00' + struct.pack('>Iii', 4999, lat, lon) + bytes(12)
        gps.validate(frame)
        with pytest.raises(gps.Refused, match='stale'):
            gps.validate(frame, 1)


@pytest.mark.parametrize('offset,data,reason', [
    (0, b'BAD', 'protocol'), (3, b'\x02', 'protocol'), (4, b'\x87', 'reserved'),
    (4, b'\x06', 'no_fix'), (4, b'\x05', 'no_fix'), (4, b'\x03', 'no_fix'),
    (6, b'\x00', 'no_fix'), (6, b'\x06', 'no_fix'), (7, b'\x01', 'reserved'),
    (8, b'\xff' * 4, 'stale'), (8, struct.pack('>I', 5001), 'stale'),
    (12, struct.pack('>i', -900000001), 'coordinates'),
    (16, struct.pack('>i', 1800000001), 'coordinates'),
    (4, b'\x3f', 'satellites'), (4, b'\x77', 'altitude'),
    (4, b'\x6f', 'hdop'), (4, b'\x5f', 'utc'),
    (5, b'\x64', 'satellites'), (20, struct.pack('>i', -1000000000), 'altitude'),
    (20, struct.pack('>i', 1000000000), 'altitude'),
    (26, struct.pack('>I', 946684799), 'utc'), (26, struct.pack('>I', 4102444800), 'utc'),
])
def test_refuse_bad_fix(offset, data, reason):
    frame = FIX[:offset] + data + FIX[offset + len(data):]
    with pytest.raises(gps.Refused, match=reason):
        gps.validate(frame)


def test_present_optional_fields_allow_firmware_boundaries():
    for sats, quality, alt, hdop, utc in ((0, 1, 0, 0, 946684800),
                                          (99, 5, -999999999, 65535, 4102444799),
                                          (1, 2, 999999999, 1, 1700000000)):
        frame = FIX[:5] + bytes((sats, quality)) + FIX[7:20] + struct.pack('>iHIH', alt, hdop, utc, 0)
        gps.validate(frame)


def test_preloaded_sample_age_counts_toward_freshness():
    # FIX is already 25 ms old before stdin and link setup consume any time.
    assert int.from_bytes(FIX[8:12], "big") == 25
    gps.validate(FIX, 4974)
    with pytest.raises(gps.Refused, match="stale"):
        gps.validate(FIX, 4975)


def test_every_ack_byte_is_required():
    expected = gps.ACK + secrets.token_bytes(gps.NONCE_LEN) + FIX
    gps.check_response(expected, expected)
    for n in range(len(expected)):
        damaged = expected[:n] + bytes([expected[n] ^ 1]) + expected[n + 1:]
        with pytest.raises(gps.Refused, match='bad_ack'):
            gps.check_response(damaged, expected)


def run(args, data=FIX, **kwargs):
    return subprocess.run(COMMAND + args, input=data, capture_output=True, timeout=25, **kwargs)


def test_no_default_network_or_guessing():
    for args, raw, error in [([], FIX, 'usage'), (['send'], FIX, 'usage'),
                             (['loopback'], FIX[:-1], 'frame_size'),
                             (['loopback'], FIX + b'\n', 'frame_size')]:
        result = run(args, raw)
        assert result.returncode != 0 and not result.stderr
        assert json.loads(result.stdout) == {'ok': False, 'error': error}


@pytest.mark.parametrize("mode,pin", [('send', '--recipient'), ('receive', '--sender')])
def test_network_requires_explicit_consent_even_with_peer_and_config(mode, pin):
    options = [mode, '--identity', 'private', '--config', 'config', '--interface', 'selected',
               pin, '01' * (64 if mode == 'send' else 16)]
    for flag in ([], ['--allow-net']):
        result = run(options + flag)
        assert result.returncode != 0 and not result.stderr
        assert json.loads(result.stdout) == {'ok': False, 'error': 'usage'}


def test_fix_that_expires_during_handshake_is_not_delivered(tmp_path):
    pytest.importorskip("RNS")
    root = str(tmp_path)
    frame = FIX[:8] + struct.pack('>I', 4999) + FIX[12:]
    gps.validate(frame)
    result = run(['loopback'], frame, env=dict(os.environ, TEMP=root, TMP=root, TMPDIR=root))
    assert result.returncode != 0 and not result.stderr
    assert json.loads(result.stdout) == {'ok': False, 'error': 'stale'}
    assert not list(tmp_path.iterdir())


def test_encrypted_roundtrip_and_ephemeral_cleanup(tmp_path):
    pytest.importorskip("RNS")
    root = str(tmp_path)
    result = run(['loopback'], env=dict(os.environ, TEMP=root, TMP=root, TMPDIR=root))
    assert result.returncode == 0 and not result.stderr
    summary = json.loads(result.stdout)
    assert summary.pop('elapsed_ms') > 0
    assert summary == dict(ok=True, authenticated=True, ack_verified=True, bytes=32, mode="loopback")
    assert not list(tmp_path.iterdir())


def ready(process):
    lines = queue.Queue(maxsize=1)
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    return json.loads(lines.get(timeout=12))


def test_pinned_receiver_rejects_another_sender_then_accepts_fix(tmp_path):
    RNS = pytest.importorskip("RNS")
    identities = {}
    for name in ('sender', 'receiver', 'other'):
        identity = RNS.Identity()
        (tmp_path / name).write_bytes(identity.get_private_key())
        identities[name] = identity
    server_cfg = tmp_path / 'server'
    server_cfg.write_bytes(gps.local_config())
    client_cfg = tmp_path / 'client'
    options = ['--allow-network', '--interface', 'GPS loopback']
    sender = identities['sender'].hash.hex()
    public = run(['public', '--identity', str(tmp_path / 'receiver')], b'')
    key = json.loads(public.stdout)['public']
    assert key == identities['receiver'].get_public_key().hex()
    receive = ['receive', *options, '--config', str(server_cfg), '--identity', str(tmp_path / 'receiver'),
               '--sender', sender, '--timeout', '20']
    with subprocess.Popen(COMMAND + receive, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
        handshake = ready(server)
        assert handshake['ready'] and handshake['port']
        client_cfg.write_bytes(gps.local_config(handshake['port']))
        send = ['send', *options, '--config', str(client_cfg), '--recipient', key, '--wait-for-fix']
        wrong = run(send + ['--identity', str(tmp_path / 'other'), '--timeout', '2'])
        assert wrong.returncode != 0 and not wrong.stderr
        assert json.loads(wrong.stdout)['ok'] is False  # No ready event or GPS release.
        with subprocess.Popen(COMMAND + send + ['--identity', str(tmp_path / 'sender')],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as sender:
            assert ready(sender) == dict(mode='send', ready=True, authenticated=True)
            text, errors = sender.communicate(FIX, timeout=12)
            assert sender.returncode == 0 and not errors and json.loads(text)['ack_verified']
        text, errors = server.communicate(timeout=12)
        summary = json.loads(text)
        assert server.returncode == 0 and not errors and summary['authenticated']
        assert summary['accepted_count'] == 1 and not summary['ack_verified'] and 'ack_returned' not in summary


SEND = ["send", "--allow-network", "--config", "config", "--interface", "radio", "--identity",
        "sender", "--recipient", "01" * 64]
USB = ["--gps-port", "com11", "--gps-serial", "00000004"]


@pytest.mark.parametrize("flags", [
    USB[:2], USB[2:], ["--gps-wait-seconds", "0"], USB + ["--wait-for-fix"],
    USB + ["--gps-wait-seconds", "-1"], USB + ["--gps-wait-seconds", "301"],
    USB + ["--gps-wait-seconds", "1.5"], USB + ["--gps-port", "COM8"],
    USB + ["--gps-serial", "00000005"], USB + ["--recipient", "02" * 64],
    USB[:3] + ["00000000"], USB[:3] + ["FFFFFFFF"], USB[:3] + ["04"],
    ["--gps-port", "tcp://x"] + USB[2:], ["--gps-port", "COM0"] + USB[2:],
])
def test_usb_options_fail_closed(monkeypatch, flags):
    monkeypatch.setattr(sys, "argv", ["gps_share.py", *SEND, *flags])
    with pytest.raises(gps.Refused):
        gps.options()


def usb_command(tmp_path, port, key):
    RNS = pytest.importorskip("RNS")
    cfg = tmp_path / "config"
    cfg.write_text("[interfaces]\n[[radio]]\ntype = RNodeInterface\nenabled = yes\n"
                   f"port = {port}\n", encoding="utf8")
    identity = tmp_path / "sender"
    identity.write_bytes(RNS.Identity().get_private_key())
    return ["gps_share.py", "send", "--allow-network", "--config", str(cfg), "--interface",
            "radio", "--identity", str(identity), "--recipient", key, *USB]


@pytest.mark.parametrize("port,key,error", [
    ("COM11", "01" * 64, "port_conflict"), ("com11", "01" * 64, "port_conflict"),
    ("COM011", "01" * 64, "port_conflict"), ("COM11:", "01" * 64, "port_conflict"),
    (r"\\.\COM11", "01" * 64, "port_conflict"), (r"\\?\com11", "01" * 64, "port_conflict"),
    ("device-alias", "01" * 64, "interface_port"), ("COM8", "00" * 64, "key"),
    ("COM8", "01" * 16, "key"),
])
def test_usb_conflict_refused_before_io(monkeypatch, tmp_path, port, key, error):
    monkeypatch.setattr(sys, "argv", usb_command(tmp_path, port, key))
    for name in ("transport", "read_frame", "read_usb"):
        monkeypatch.setattr(gps, name, lambda *args: pytest.fail("unexpected I/O"))
    with pytest.raises(gps.Refused, match=error):
        gps.explicit_peer(gps.options())


@pytest.mark.parametrize("failure", [None, "bad_ack", "identity", "stale", "offline", "usb_io"])
def test_usb_after_auth_only(monkeypatch, tmp_path, capsys, failure):
    from contextlib import nullcontext
    from types import SimpleNamespace
    RNS = pytest.importorskip("RNS")
    serial = pytest.importorskip("serial")
    from serial.tools import list_ports
    from test_gps_read import Fake, TARGET, packet
    import gps_read
    peer = RNS.Identity()
    command = usb_command(tmp_path, "COM8", peer.get_public_key().hex())
    monkeypatch.setattr(sys, "argv", command + ["--gps-wait-seconds", "30"])
    usb = Fake()
    if failure == "identity":
        usb.replies[0x51] = packet(0x51, bytes(200))
    events = []
    interface = SimpleNamespace(online=True)

    def open_fake(**kwargs):
        events.append("open")
        if failure == "usb_io":
            raise OSError("private driver message")
        return usb(**kwargs)

    actual_read = gps_read.read_fix

    def read(*args, **kwargs):
        assert args[:2] == ("COM11", "00000004") and args[-1] == 30
        assert kwargs["deadline"] > 0
        frame, started = actual_read(*args, **kwargs)
        if failure == "offline":
            interface.online = False
        return frame, started - 6 if failure == "stale" else started

    class Link:
        ACTIVE = status = 1

        def __init__(self, destination):
            assert destination.identity.get_public_key() == peer.get_public_key()

        def identify(self, identity):
            events.append("identify")

        def request(self, path, data, **kwargs):
            events.append(path)
            if path == gps.CHALLENGE:
                assert usb.opened is None
                reply = b"wrong" if failure == "bad_ack" else b"READY" + data
            else:
                assert path == gps.PATH and usb.closed and data[-32:] == FIX
                reply = gps.ACK + data[:gps.NONCE_LEN] + data[-32:]
            return SimpleNamespace(get_response=lambda: reply)

        def teardown(self):
            events.append("close")

    monkeypatch.setattr(gps, "transport", lambda config: nullcontext(interface))
    monkeypatch.setattr(gps, "read_frame", lambda: pytest.fail("read stdin"))
    monkeypatch.setattr(RNS, "Link", Link)
    monkeypatch.setattr(gps_read, "read_fix", read)
    monkeypatch.setattr(serial, "Serial", open_fake)
    monkeypatch.setattr(list_ports, "comports", lambda: [TARGET])
    code = gps.main()
    out, err = capsys.readouterr()
    assert not err
    result = json.loads(out)
    expected = ["identify", gps.CHALLENGE]
    if failure != "bad_ack":
        expected.append("open")
    if failure:
        assert code == 1 and result == dict(ok=False, error=failure)
    else:
        expected.append(gps.PATH)
        assert result.pop("elapsed_ms") >= 0
        assert code == 0 and result == dict(ok=True, authenticated=True, ack_verified=True,
                                            bytes=32, mode="send")
    assert events == expected + ["close"]


@pytest.mark.parametrize("aliases,error", [
    ("interface_enabled=yes\ninterface_mode=roaming", None),
    ("enabled=yes\nmode=pointtopoint\ninterface_mode=ptp", None),
    ("enabled=yes\ninterface_enabled=no", "interface"),
    ("enabled=no\ninterface_enabled=yes", "interface"),
    ("enabled=yes\nmode=full\ninterface_mode=roaming", "interface_mode"),
    ("enabled=malformed", "interface"), ("", "interface")])
def test_config_aliases_force_full_mode(tmp_path, aliases, error):
    pytest.importorskip("RNS")
    from RNS.vendor.configobj import ConfigObj
    cfg = tmp_path / "config"
    cfg.write_text(f"[interfaces]\n[[test]]\ntype=TCPServerInterface\n{aliases}\n")
    if error:
        with pytest.raises(gps.Refused, match=error):
            gps.selected_config(cfg, "test")
    else:
        cfg_bytes = gps.selected_config(cfg, "test")
        parsed = ConfigObj(cfg_bytes.decode("utf-8").splitlines())
        assert parsed["interfaces"]["Private GPS"].dict() == {
            "type": "TCPServerInterface", "enabled": "yes", "mode": "full", "discoverable": "no"}


@pytest.mark.parametrize("extra", [
    ["--count", "2"], ["--count", "2", "--interval-seconds", "1"], USB + ["--count", "0"],
    USB + ["--count", "2", "--interval-seconds", "0"], USB + ["--interval-seconds", "2"],
    USB + ["--count", "2", "--interval-seconds", "301"],
    USB + ["--count", "86401", "--interval-seconds", "3"]])
def test_no_unbounded_or_implicit_sharing(monkeypatch, extra):
    monkeypatch.setattr(sys, "argv", ["gps_share.py", *SEND, *extra])
    with pytest.raises(gps.Refused):
        gps.options()


def test_map_session_uses_freshest_only_and_drops_at_five_seconds(tmp_path, monkeypatch):
    path = tmp_path / "private"
    peer = b"a" * 16
    record = path / (peer.hex() + ".json")
    with gps.MapSession(path, [peer]).open() as session:
        assert json.loads((path / "roster.json").read_bytes()) == dict(peers=[peer.hex()], session=session.token)
        with pytest.raises(gps.Refused, match="sender"):
            session.publish(b"b" * 16, FIX, 10000, 100)
        session.publish(peer, FIX, 10000, 100)
        for older in (9960, 10000):
            with pytest.raises(gps.Refused, match="out_of_order"):
                session.publish(peer, FIX, older, 100)
        assert json.loads(record.read_bytes())["fix_ms"] == 9900
        session.publish(peer, FIX, 10100, 100)
        assert not list(path.glob(".pending-*"))
        assert json.loads(record.read_bytes())["fix_ms"] == 10000
        monkeypatch.setattr(gps, "now_ms", lambda: 14999)
        session.expire()
        assert record.is_file()
        monkeypatch.setattr(gps, "now_ms", lambda: 15000)
        session.expire()
        assert not record.exists()
        session.publish(peer, FIX, 15100, 100)
        session.expire()  # wall clock stepped backward
        assert not record.exists()
    assert not list(path.iterdir())


def test_map_directory_race_and_cleanup_on_write_failure(tmp_path, monkeypatch):
    peer = b"a" * 16
    marker = tmp_path / "existing"
    marker.write_text("leave this alone")
    with pytest.raises(gps.Refused, match="map_directory"), gps.MapSession(tmp_path, [peer]).open():
        pytest.fail("opened a non-empty directory")
    assert marker.read_text() == "leave this alone"
    path = tmp_path / "private"
    with gps.MapSession(path, [peer]).open() as session:
        with pytest.raises(gps.Refused, match="map_directory"), gps.MapSession(path, [peer]).open():
            pytest.fail("second writer")

        def failure(*args):
            raise OSError("write failure")

        monkeypatch.setattr(gps.os, "replace", failure)
        with pytest.raises(OSError):
            session.publish(peer, FIX, 10000, 100)
        assert not session.active and not list(path.glob(".pending-*"))
    assert not list(path.iterdir())


def test_receiver_skew_replay_wrong_link_and_unforwarded_ack(monkeypatch):
    from types import SimpleNamespace
    RNS = pytest.importorskip("RNS")
    first, second = b"a" * 16, b"b" * 16
    nonce = b"n" * 16
    monkeypatch.setattr(gps, "now_ms", lambda: 10000)

    class FakeDestination:
        IN, SINGLE, ALLOW_LIST = 1, 2, 3

        def __init__(self, *args):
            pass

        def set_max_request_size(self, n):
            pass

        def set_link_established_callback(self, callback):
            callback(SimpleNamespace(set_link_closed_callback=lambda cb: setattr(self, "close", cb)))

        def register_request_handler(self, path, handler, **kwargs):
            if path != gps.PATH:
                return

            def submit(path, data, peer=first, link=b"one"):
                return handler(path, data, None, link, SimpleNamespace(hash=peer), None)

            frame = nonce + (9900).to_bytes(8, "big") + FIX
            assert submit(gps.CHALLENGE, nonce, second) is None
            for timestamp in (5100, 10251):
                assert submit(gps.CHALLENGE, nonce)
                assert submit(gps.PATH, nonce + timestamp.to_bytes(8, "big") + FIX) is None
                assert submit(gps.PATH, frame) is None  # consumed challenge
            assert submit(gps.CHALLENGE, nonce)
            assert submit(gps.PATH, frame, link=b"two") is None
            assert submit(gps.PATH, frame) == gps.ACK + nonce + FIX
            assert submit(gps.PATH, frame) is None
            self.close(SimpleNamespace(link_id=b"one"))  # discard ack

    monkeypatch.setattr(RNS, "Destination", FakeDestination)
    assert gps.receiver(None, first, SimpleNamespace(online=True), 1, False) == 1


def test_real_rns_map_two_senders_and_repeated_mock_usb(tmp_path):
    RNS = pytest.importorskip("RNS")
    pytest.importorskip("serial")
    ids = {name: RNS.Identity() for name in ("first", "second", "receiver")}
    for name, ident in ids.items():
        (tmp_path / name).write_bytes(ident.get_private_key())
    receiver = tmp_path / "server"
    receiver.write_bytes(gps.local_config().replace(b"enabled = yes", b"interface_enabled = yes\ninterface_mode = roaming"))
    client = tmp_path / "client"
    folder = tmp_path / "live"
    first, second = [ids[n].hash.hex() for n in ("first", "second")]
    # Observe while the fixes are valid. RNS process exit and configuration
    # cleanup can outlast the five-second lifetime on a loaded machine.
    observed = {}
    public = {}
    done = threading.Event()

    def observe():
        import serve
        while not done.wait(.05):
            for position in serve.map_snapshot(folder)["positions"]:
                peer = position["peer"]
                try:
                    raw = (folder / (peer + ".json")).read_bytes()
                except OSError:
                    continue  # update/expiry crossed this read
                observed[peer] = json.loads(raw)
                public[peer] = position

    watcher = threading.Thread(target=observe, daemon=True)
    opts = ["--allow-network", "--interface", "GPS loopback"]
    receive = ["receive", *opts, "--identity", str(tmp_path / "receiver"), "--config", str(receiver),
               "--sender", first, "--sender", second, "--map-dir", str(folder), "--timeout", "25"]
    bad = run(receive + ["--sender", first.upper()], b"")
    assert bad.returncode and json.loads(bad.stdout)["error"] == "duplicate_sender"
    assert not folder.exists()
    send = ["send", *opts, "--config", str(client), "--timeout", "10",
            "--recipient", ids["receiver"].get_public_key().hex()]
    # Use production USB parsing with synthetic replies and one mock port.
    script = r"""
from pathlib import Path
import sys
import serial
import serial.tools.list_ports as ports
sys.path.insert(0, str(Path(sys.argv[1]).parent / "tests"))
from test_gps_read import PollingFake, TARGET, FIX
import gps_share
usb = PollingFake(FIX, FIX[:-1] + b"\x0b")
calls = []
def connect(**kwargs):
    calls.append(1)
    assert len(calls) == 1
    return usb(**kwargs)
serial.Serial = connect
ports.comports = lambda: [TARGET]
sys.argv = sys.argv[1:]
rc = gps_share.main()
assert usb.closed and len(usb.times) == 2
sys.exit(rc)
"""
    with subprocess.Popen(COMMAND + receive, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
        try:
            handshake = ready(server)
            assert handshake["ready"] and handshake["port"]
            client.write_bytes(gps.local_config(handshake["port"]))
            roster = json.loads((folder / "roster.json").read_bytes())
            token = roster["session"]
            assert len(bytes.fromhex(token)) == 16
            assert roster == dict(peers=sorted([first, second]), session=token)
            watcher.start()
            args = [*send, "--identity", str(tmp_path / "first"), *USB,
                    "--count", "2", "--interval-seconds", "1"]
            with subprocess.Popen([sys.executable, "-I", "-c", script, COMMAND[-1], *args],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as a:
                other = run([*send, "--identity", str(tmp_path / "second")])
                assert other.returncode == 0 and not other.stderr and json.loads(other.stdout)["ack_verified"]
                out, err = a.communicate(timeout=25)
                assert a.returncode == 0 and not err and json.loads(out)["verified_count"] == 2, (out, err)
            out, err = server.communicate(timeout=35)
            assert server.returncode == 0 and not err
            summary = json.loads(out)
            assert summary["accepted_count"] == 3 and not summary["ack_verified"]
            done.set()
            watcher.join(timeout=3)
            assert set(observed) == {first, second}
            for peer in (first, second):
                position = observed[peer]
                stamp = position["received_ms"]
                age = stamp - position["fix_ms"]
                assert gps.SKEW_MS <= age < gps.MAX_MS
                lat, lon = gps.FRAME.unpack(FIX)[7:9]
                assert position == dict(peer=peer, lat=lat / 1e7, lon=lon / 1e7,
                                        received_ms=stamp, fix_ms=stamp - age, session=token)
                assert "session" not in public[peer]
                assert (public[peer]["lat"], public[peer]["lon"]) == (lat / 1e7, lon / 1e7)
                assert str(lat / 1e7).encode() not in out + other.stdout
            assert not list(folder.iterdir())
        finally:
            done.set()
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=5)


def test_path_requests_require_live_input(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["gps_share.py", *SEND, "--request-path"])
    with pytest.raises(gps.Refused, match="live_input_required"):
        gps.options()
    for flags in (["--wait-for-fix"], USB):
        monkeypatch.setattr(sys, "argv", ["gps_share.py", *SEND, "--request-path", *flags])
        assert gps.options().request_path


@pytest.mark.parametrize("mode", ["direct", "known", "learned", "unreachable"])
def test_opt_in_path_is_pinned_before_link_and_acquisition(monkeypatch, mode):
    from types import SimpleNamespace
    RNS = pytest.importorskip("RNS")
    peer = RNS.Identity()
    target = RNS.Destination.hash(peer, *gps.APP)
    events = []

    def has_path(key):
        assert key == target and mode != "direct"
        return mode == "known" or (mode == "learned" and "request" in events)

    def request(key):
        assert key == target
        events.append("request")

    def link(destination):
        assert destination.hash == target
        events.append("link")
        raise gps.Refused("test_link_boundary")

    monkeypatch.setattr(RNS.Transport, "has_path", has_path)
    monkeypatch.setattr(RNS.Transport, "request_path", request)
    monkeypatch.setattr(RNS, "Link", link)
    reason = "no_path" if mode == "unreachable" else "test_link_boundary"
    with pytest.raises(gps.Refused, match=reason):
        gps.send_fix(RNS.Identity(), peer.get_public_key(), SimpleNamespace(online=True),
                     lambda _: pytest.fail("premature acquisition"), 0.08, request_path=mode != "direct")
    assert events == {"direct": ["link"], "known": ["link"], "learned": ["request", "link"],
                      "unreachable": ["request"]}[mode]
