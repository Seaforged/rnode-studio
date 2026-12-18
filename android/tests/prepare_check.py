"""A first session, a second process with the same profile and an interrupted preparation."""
import json
import os
from pathlib import Path
import sys
import time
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
# Fixed lower test costs only in the disposable test profiles.
radio.CONFIG += b"\n[stamps]\ndestination_cost = 8\ndestination_value = 8\n"
if stage == "cached":
    def no_work(*args, **kwargs):
        raise AssertionError("a second session must load the saved stamp")
    RNS.Stamps.job_android = no_work
elif stage == "cancel":
    radio.CONFIG = radio.CONFIG.replace(b"value = 8", b"value = 65")
profile = root / ("other" if stage == "cancel" else "profile")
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
        assert json.loads(radio.status())["stamp"] == "ready"
        assert not json.loads(radio.prepare(str(profile), "Test"))["ok"]
    assert json.loads(radio.shutdown())["ok"]
    assert not radio._prep.thread.is_alive()
(root / stage).write_text("ok")
