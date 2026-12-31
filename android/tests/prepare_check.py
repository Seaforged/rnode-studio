"""A first session, a second process with the same profile and an interrupted preparation."""
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

android = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(android / "app/src/main/python"), str(android.parent / "messenger")]
os.environ["ANDROID_ROOT"] = "/system"
import android_runtime
android_runtime.engine()
import radio_runtime as radio
import RNS

with patch.object(radio.threading.Thread, "start", side_effect=RuntimeError):
    failed = radio._Preparation(None)
    assert failed.report(None)["stamp"] == "failed"
    failed.stop()

root, stage = Path(sys.argv[1]).resolve(), sys.argv[2]
if stage == "cancel":
    # A stuck worker must not produce a clean exit just because its join expired.
    with patch.object(radio.threading, "Thread") as thread, \
            patch.object(RNS.Stamps, "cancel_work") as cancel, \
            patch.object(radio.messenger, "shutdown", return_value='{"ok":true}'), \
            patch.object(radio, "time") as clock:
        clock.monotonic.return_value = 0.0
        thread.return_value.is_alive.return_value = True
        stuck = radio._Preparation(SimpleNamespace(stamp_material=lambda: b"test"))
        clock.monotonic.side_effect = (0.0, 0.0, 1.6)
        with patch.object(radio, "_prep", stuck):
            reply = json.loads(radio.shutdown())
        assert stuck.cancel.is_set()
        cancel.assert_called_once_with(b"test")
        thread.return_value.join.assert_called_once()
        assert not reply["ok"] and "stamp preparation" in reply["error"]

# Fixed lower test costs only in the disposable test profiles.
radio.CONFIG += b"\n[stamps]\ndestination_cost = 8\ndestination_value = 8\n"
if stage == "cached":
    def no_work(*args, **kwargs):
        raise AssertionError("a second session must load the saved stamp")
    RNS.Stamps.job_android = no_work
elif stage == "cancel":
    radio.CONFIG = radio.CONFIG.replace(b"value = 8", b"value = 65")
elif stage == "unsaved":
    def full(*args, **kwargs):
        raise OSError("No space left on device")
    RNS.Stamps.open = full  # Only the stamp file's own write, in this process.
profile = root / {"cancel": "other", "unsaved": "full"}.get(stage, "profile")
if stage == "failed-start":
    # A bad address leaves the process usable. A refused link after inbox
    # initialization consumes the RNS singleton even without a radio command.
    # On Android every Wi-Fi socket is bound to the approved network first. The
    # stand-in socket refuses the link, so nothing reaches a real network.
    args = (915000000, 125000, 7, 5, 13, True, False, SimpleNamespace(bindWifi=lambda fd: True))
    with patch.object(radio.socket, "create_connection", side_effect=AssertionError) as unbound, \
            patch.object(radio.socket, "socket") as bound:
        dial = bound.return_value.connect
        dial.side_effect = ConnectionError
        bad = json.loads(radio.start_radio(str(profile), "Test", "invalid", *args))
        assert not bad["ok"] and bad["restart_required"] is False
        bound.assert_not_called()
        refused = json.loads(radio.start_radio(str(profile), "Test", "10.0.0.1", *args))
        dial.assert_called_once_with(("10.0.0.1", 7633))
        bound.return_value.close.assert_called_once()
        unbound.assert_not_called()
        assert not refused["ok"] and refused["restart_required"] is True
        assert "No radio settings were sent." in refused["error"]
        assert json.loads(radio.prepare(str(profile), "Test"))["restart_required"] is True
    (root / stage).write_text("ok")
    sys.exit(0)
with patch.object(radio, "Wifi", side_effect=AssertionError), patch.object(radio, "Ble", side_effect=AssertionError):
    state = json.loads(radio.prepare(str(profile), "Test"))
    assert state["ok"] and state["offline"] and not state["connected"]
    assert not RNS.Transport.interfaces
    assert not json.loads(radio.announce())["ok"]
    assert not json.loads(radio.send("0"*32, "test"))["ok"]
    if stage == "cancel":
        assert radio._prep.thread.is_alive()
    else:
        radio._prep.thread.join(10)
        made = json.loads(radio.status())
        # A stamp whose file could not be written is never called saved, and no file is left behind.
        assert made["stamp"] == ("unsaved" if stage == "unsaved" else "ready") and made["offline"]
        kept = os.path.isfile(RNS.Stamps.destination_stamp_file(radio._prep.dest.hash))
        assert kept == (stage != "unsaved")
        again = json.loads(radio.prepare(str(profile), "Test"))
        assert not again["ok"] and again["restart_required"] is True
    assert json.loads(radio.shutdown())["ok"]
    assert not radio._prep.thread.is_alive()
(root / stage).write_text("ok")
