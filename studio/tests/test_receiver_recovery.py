"""Synthetic receiver recovery, using only per-test directories and isolated children."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import gps_share as gps
import serve


PEER = b"a" * 16
FRAME = gps.FRAME.pack(b"GPS", 1, 7, 0, 1, 0, 25, 10000, -20000, 0, 0, 0, 1)
NAME = PEER.hex() + ".json"


def recover(folder):
    # -S also proves recovery needs no Reticulum or serial modules.
    child = subprocess.run([sys.executable, "-IBS", str(ROOT / "gps_share.py"),
                            "recover-map", "--map-dir", str(folder)],
                           capture_output=True, timeout=10)
    assert not child.stderr
    data = json.loads(child.stdout)
    assert child.returncode == (0 if data["ok"] else 1)
    return data


@pytest.fixture
def orphan(tmp_path):
    folder = tmp_path / "private"
    code = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import gps_share as gps
peer = b'a'*16
with gps.MapSession(Path(sys.argv[2]), [peer]).open() as session:
    session.publish(peer, bytes.fromhex(sys.argv[3]), gps.now_ms(), 25)
    os._exit(17)
"""
    child = subprocess.run([sys.executable, "-IBS", "-c", code, str(ROOT), str(folder), FRAME.hex()],
                           capture_output=True, timeout=10)
    assert child.returncode == 17 and not child.stderr
    assert (folder / NAME).is_file()
    return folder


def test_recovery_is_offline_explicit_and_allows_restart(orphan):
    with pytest.raises(gps.Refused, match="map_directory"), gps.MapSession(orphan, [PEER]).open():
        pytest.fail("unexpected restart without cleanup")
    assert recover(orphan) == {"ok": True, "mode": "recover-map"}
    assert not list(orphan.iterdir())
    with gps.MapSession(orphan, [PEER]).open() as session:
        session.publish(PEER, FRAME, gps.now_ms(), 25)
        assert serve.map_snapshot(orphan)["positions"]
    assert not list(orphan.iterdir())


def test_live_owner_excludes_recovery_even_before_first_position(tmp_path):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        for _ in range(2):
            assert recover(tmp_path) == {"ok": False, "error": "map_directory"}
            session.publish(PEER, FRAME, gps.now_ms(), 25)
            assert serve.map_snapshot(tmp_path)["positions"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("case", ["unrelated", "legacy", "marker", "roster", "peer", "pending",
                                  "hardlink", "moved"])
def test_foreign_or_damaged_files_refuse_entire_recovery(orphan, case):
    if case == "unrelated":
        (orphan / "keep").write_text("user data")
    elif case == "legacy":
        (orphan / ".gps-session").write_bytes(b"")
    elif case == "marker":
        (orphan / ".gps-session").write_bytes(b"not a manifest")
    elif case in ("roster", "peer"):
        path = orphan / (NAME if case == "peer" else "roster.json")
        obj = json.loads(path.read_bytes())
        obj["session"] = "f"*32
        path.write_text(json.dumps(obj))
    elif case == "pending":
        (orphan / (".pending-" + "f"*32)).write_text("user data")
    elif case == "hardlink":
        os.link(orphan / NAME, orphan.parent / "user")
    elif case == "moved":
        (orphan / NAME).rename(orphan / ("a"*32 + ".json"))
    original = {p.name: p.read_bytes() for p in orphan.iterdir()}
    assert recover(orphan) == {"ok": False, "error": "map_directory"}
    assert original == {p.name: p.read_bytes() for p in orphan.iterdir()}


def test_recovery_after_partial_cleanup_or_interrupted_publication(orphan):
    roster = orphan / "roster.json"
    token = json.loads(roster.read_bytes())["session"]
    roster.unlink()
    (orphan / (".pending-" + token)).write_bytes(b"partial")
    assert recover(orphan)["ok"] and not list(orphan.iterdir())


def test_map_never_combines_two_sessions(tmp_path):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, gps.now_ms(), 25)
        file = tmp_path / NAME
        old = file.read_bytes()
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, gps.now_ms(), 25)
        assert "session" not in str(serve.map_snapshot(tmp_path))
        file.write_bytes(old)
        assert not serve.map_snapshot(tmp_path)["positions"]


@pytest.mark.parametrize("tag", [None, False, "", "0"*31, "A"*32])
def test_reject_invalid_session_on_both_roster_and_position(tmp_path, tag):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, gps.now_ms(), 25)
        for name in ("roster.json", NAME):
            path = tmp_path / name
            data = json.loads(path.read_bytes())
            data["session"] = tag
            path.write_text(json.dumps(data))
        assert serve.map_snapshot(tmp_path) == dict(enabled=True, peers=[], positions=[])


def test_snapshot_discards_all_positions_if_roster_changed_before_cutoff(tmp_path, monkeypatch):
    with gps.MapSession(tmp_path, [PEER]).open() as session:
        session.publish(PEER, FRAME, gps.now_ms(), 25)
        read = serve.read_private

        def switched(path, limit):
            result = read(path, limit)
            if path.name == NAME:
                roster = tmp_path / "roster.json"
                data = json.loads(roster.read_bytes())
                data["session"] = "0"*32
                roster.write_text(json.dumps(data))
            return result

        monkeypatch.setattr(serve, "read_private", switched)
        assert serve.map_snapshot(tmp_path) == dict(enabled=True, peers=[], positions=[])
