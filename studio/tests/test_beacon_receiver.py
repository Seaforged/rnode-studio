"""Synthetic clock, real RNS SINGLE packets and destination dispatch. No radio or sockets."""
import contextlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gps_share as gps
import serve

RNS = pytest.importorskip("RNS")
UTC = 1800000000


def fix(utc=UTC, age=80, flags=0x27, lat=123400000):
    return gps.FRAME.pack(b"GPS", 1, flags, 0, 1, 0, age, lat, -456700000, 0, 0, utc, 10)


def signed(sender, dest, frame):
    message = sender.hash + frame
    return message + sender.sign(b"RNSG\x01" + dest + message)


def deliver(destination, plaintext):
    outgoing = RNS.Packet(destination, plaintext)
    outgoing.pack()
    assert plaintext not in outgoing.raw
    incoming = RNS.Packet(None, outgoing.raw)
    assert incoming.unpack()
    assert incoming.destination_hash == destination.hash
    assert incoming.destination_type == RNS.Destination.SINGLE
    assert destination.receive(incoming)


@pytest.fixture
def lab(monkeypatch, tmp_path):
    state = SimpleNamespace(destinations=[], wall=UTC*1000 + 700, tick=0,
                            key=RNS.Identity(), sender=RNS.Identity(), other=RNS.Identity(),
                            folder=tmp_path / "map")
    # Block all registration, radio and outbound side effects. Keep real
    # key handling, packet packing, decryption, signatures and callbacks.
    monkeypatch.setattr(RNS.Transport, "register_destination", state.destinations.append)
    monkeypatch.setattr(RNS.Transport, "STAMP_DESTINATIONS", False)
    monkeypatch.setattr(RNS.Identity, "get_ratchet", lambda *_: None)
    monkeypatch.setattr(RNS.Reticulum, "__init__", lambda *_a, **_k: pytest.fail("network"))
    monkeypatch.setattr(RNS.Packet, "send", lambda *_a, **_k: pytest.fail("unexpected send"))
    clock = SimpleNamespace(time_ns=lambda: state.wall * 1000000, monotonic=lambda: state.tick)
    monkeypatch.setattr(gps, "time", clock)
    monkeypatch.setattr(serve, "time", clock)
    identity = tmp_path / "identity"
    identity.write_bytes(state.key.get_private_key())
    config = tmp_path / "test-config"
    config.write_bytes(gps.local_config())
    state.argv = ["gps_share.py", "receive", "--identity", str(identity), "--config", str(config),
                  "--interface", "GPS loopback", "--allow-network", "--timeout", "30"]
    state.beacon = ["--beacon-key", state.sender.get_public_key().hex()]
    state.live = ["--map-dir", str(state.folder)]
    return state


def run(lab, monkeypatch, exercise, extra=()):
    def ready(**fields):
        assert fields["ready"] and fields["mode"] == "receive"
        assert bool(fields.get("beacon_announce_requested")) == ("--announce-beacons" in extra)
        exercise(lab.destinations[0])
        lab.tick += 31

    @contextlib.contextmanager
    def isolated(config):
        yield SimpleNamespace(online=True)

    monkeypatch.setattr(gps, "report", ready)
    monkeypatch.setattr(gps, "transport", isolated)
    monkeypatch.setattr(sys, "argv", [*lab.argv, *lab.live, *lab.beacon, *extra])
    return gps.explicit_peer(gps.options())


def test_single_packet_to_map_and_cleanup(lab, monkeypatch, capsys):
    def exercise(dest):
        assert not dest.accepts_links() and not dest.request_handlers
        assert dest.proof_strategy == RNS.Destination.PROVE_NONE
        assert serve.map_snapshot(lab.folder)["peers"] == [lab.sender.hash.hex()]
        report = signed(lab.sender, dest.hash, fix())
        assert len(report) == 112
        deliver(dest, report)
        row, = serve.map_snapshot(lab.folder)["positions"]
        assert row == dict(peer=lab.sender.hash.hex(), lat=12.34, lon=-45.67,
                           fix_ms=UTC*1000 - gps.SKEW_MS, age=950)
        # Same epoch and older reports cannot revise this peer's position.
        lab.wall += 100
        deliver(dest, signed(lab.sender, dest.hash, fix(lat=0)))
        deliver(dest, signed(lab.sender, dest.hash, fix(utc=UTC-1)))
        assert serve.map_snapshot(lab.folder)["positions"][0]["lat"] == 12.34
        lab.wall = UTC*1000 + 4750
        assert not serve.map_snapshot(lab.folder)["positions"]
        deliver(dest, signed(lab.sender, dest.hash, fix(utc=UTC+4, lat=0)))
        assert serve.map_snapshot(lab.folder)["positions"][0]["lat"] == 0
    assert run(lab, monkeypatch, exercise) == 2
    assert not list(lab.folder.iterdir())
    dest, = lab.destinations
    deliver(dest, signed(lab.sender, dest.hash, fix(utc=UTC+5)))
    assert not list(lab.folder.iterdir())
    assert not capsys.readouterr().out


def test_mixed_link_and_beacon_roster(lab, monkeypatch):
    def exercise(dest):
        assert dest.accepts_links()
        handlers = {h[0]: h for h in dest.request_handlers.values()}
        assert set(handlers) == {gps.CHALLENGE, gps.PATH}
        assert all(h[2:4] == [RNS.Destination.ALLOW_LIST, [lab.other.hash]] for h in handlers.values())
        assert set(serve.map_snapshot(lab.folder)["peers"]) == {lab.sender.hash.hex(), lab.other.hash.hex()}
        deliver(dest, signed(lab.other, dest.hash, fix()))
        assert not serve.map_snapshot(lab.folder)["positions"]
        deliver(dest, signed(lab.sender, dest.hash, fix()))
        assert [row["peer"] for row in serve.map_snapshot(lab.folder)["positions"]] == [lab.sender.hash.hex()]
        nonce = b"x"*16
        def submit(path, data, who):
            return handlers[path][1](path, data, None, b"link", who, None)
        assert submit(gps.CHALLENGE, nonce, lab.sender) is None
        assert submit(gps.CHALLENGE, nonce, lab.other) == b"READY" + nonce
        data = nonce + lab.wall.to_bytes(8, "big") + fix()
        assert submit(gps.PATH, data, lab.other) == gps.ACK + nonce + fix()
        assert len(serve.map_snapshot(lab.folder)["positions"]) == 2
    assert run(lab, monkeypatch, exercise, ["--sender", lab.other.hash.hex()]) == 2


def test_two_beacons_same_utc_accepted_independently(lab, monkeypatch):
    def exercise(dest):
        for sender in [lab.sender, lab.other]:
            deliver(dest, signed(sender, dest.hash, fix()))
        assert len(serve.map_snapshot(lab.folder)["positions"]) == 2
    assert run(lab, monkeypatch, exercise, ["--beacon-key", lab.other.get_public_key().hex()]) == 2


def test_explicit_one_shot_destination_announcement(lab, monkeypatch):
    # Retain real destination construction and announce signing. Intercept
    # Packet.send in memory before transport. The fixture disables stamps.
    announcements = []
    monkeypatch.setattr(RNS.Packet, "send", lambda packet: announcements.append(packet))

    def exercise(dest):
        announcement, = announcements
        assert announcement.packet_type == RNS.Packet.ANNOUNCE
        assert announcement.destination is dest
        assert dest.default_app_data is None
        assert len(announcement.data) == 64 + 10 + 10 + 64
        assert announcement.data[:64] == lab.key.get_public_key()
        assert lab.key.validate(announcement.data[-64:], dest.hash + announcement.data[:-64])
        deliver(dest, signed(lab.sender, dest.hash, fix()))
    assert run(lab, monkeypatch, exercise, ["--announce-beacons"]) == 1
    assert len(announcements) == 1


def test_unverified_or_invalid_reports_do_not_publish(lab, monkeypatch):
    def exercise(dest):
        good = signed(lab.sender, dest.hash, fix())
        for invalid in [good[1:], good + b".", good[:-1] + bytes([good[-1] ^ 1]),
                        signed(lab.other, dest.hash, fix()), signed(lab.sender, bytes(16), fix()),
                        signed(lab.sender, dest.hash, fix(utc=0, flags=7)),
                        signed(lab.sender, dest.hash, fix(utc=UTC+1)),
                        signed(lab.sender, dest.hash, fix(utc=UTC-5)),
                        signed(lab.sender, dest.hash, fix(age=5000)),
                        signed(lab.sender, dest.hash, fix(lat=900000001))]:
            deliver(dest, invalid)
        dest.callbacks.packet(good, SimpleNamespace(context=RNS.Packet.CHANNEL))
        assert not serve.map_snapshot(lab.folder)["positions"]
    with pytest.raises(gps.Refused, match="receiver_timeout"):
        run(lab, monkeypatch, exercise)


@pytest.mark.parametrize("offset,age,expected", [
    (-251, 50, None), (-250, 50, 50), (0, 50, 250), (2500, 3000, 3000),
    (4749, 1000, 4999), (4750, 1000, None), (0, 4999, 4999), (0, 5000, None)])
def test_one_way_utc_and_encoded_age(lab, offset, age, expected):
    pin = gps.beacon_senders([lab.sender.get_public_key()])
    destination = RNS.Destination.hash(lab.key, *gps.APP)
    args = signed(lab.sender, destination, fix(age=age)), destination, pin, UTC*1000 + offset
    if expected is None:
        with pytest.raises(gps.Refused, match="stale"):
            gps.beacon_fix(*args)
    else:
        assert gps.beacon_fix(*args)[-1] == expected


@pytest.mark.parametrize("case,error", [
    ("no_pin", "usage"), ("no_map", "usage"), ("too_many", "usage"), ("hash_as_key", "key"),
    ("announce_link_only", "usage"),
    ("duplicate", "duplicate_sender"), ("duplicate_mixed", "duplicate_sender"),
    ("empty_signing", "key"), ("empty_encryption", "key")])
def test_receiver_requires_explicit_distinct_keys(lab, monkeypatch, case, error):
    args = {"no_pin": lab.live, "no_map": lab.beacon,
            "announce_link_only": lab.live + ["--sender", "aa"*16, "--announce-beacons"],
            "too_many": lab.live + lab.beacon + ["--sender", "aa"*16]*64,
            "hash_as_key": lab.live + ["--beacon-key", lab.sender.hash.hex()],
            "duplicate": lab.live + lab.beacon*2,
            "duplicate_mixed": lab.live + lab.beacon + ["--sender", lab.sender.hash.hex()],
            "empty_signing": lab.live + ["--beacon-key", "aa"*32+"00"*32],
            "empty_encryption": lab.live + ["--beacon-key", "00"*32+"aa"*32]}[case]
    monkeypatch.setattr(sys, "argv", lab.argv + args)
    with pytest.raises(gps.Refused, match=error):
        gps.explicit_peer(gps.options())
    assert not lab.folder.exists()


@pytest.mark.parametrize("case", ["expired", "timeout", "busy", "io", "wall_back"])
def test_failed_or_overdue_write_is_not_counted(lab, monkeypatch, case):
    def publish(*args):
        if case == "expired":
            lab.wall += 4050
        elif case == "timeout":
            lab.tick += 30
        elif case == "wall_back":
            lab.wall -= 1
        elif case == "busy":
            raise gps.MapSession.Busy("map_busy")
        else:
            raise OSError("synthetic write failure")
    monkeypatch.setattr(gps.MapSession, "publish", publish)
    def exercise(dest):
        deliver(dest, signed(lab.sender, dest.hash, fix()))
    with pytest.raises(gps.Refused, match="map_io" if case == "io" else "receiver_timeout"):
        run(lab, monkeypatch, exercise)
