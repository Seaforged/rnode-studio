"""Load Android-specific RNS imports on a host. Use only a new empty, offline profile."""
import json
import os
from pathlib import Path
import signal
import sys
import threading

android = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(android / "app/src/main/python"), str(android.parent / "messenger")]
os.environ["ANDROID_ROOT"] = "/system"

import messenger

folder = Path(sys.argv[1]).resolve()
profile = folder / "check"
assert json.loads(messenger.saved_messages(str(profile))) == {"ok": True, "messages": []}
assert not profile.exists() and "RNS" not in sys.modules and "LXMF" not in sys.modules

import android_runtime

engine = android_runtime.engine()
import radio_runtime
import LXMF
import LXMF.LXStamper
import RNS
import RNS.Stamps

assert RNS.__version__ == "1.6.2" and LXMF.__version__ == "0.9.4"
assert RNS.vendor.platformutils.is_android()
assert "RNS.Interfaces.Android.RNodeInterface" in sys.modules
assert LXMF.LXStamper.job_android is LXMF.LXStamper.job_simple
assert RNS.Stamps.job_android is RNS.Stamps.job_simple

profile.mkdir(mode=0o700)
config = profile / "reticulum"
config.mkdir(mode=0o700)
(config / "config").write_bytes(b"[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n")


def start():
    return json.loads(radio_runtime.start(str(profile), "", 0, "offline"))


# Detect the wrong worker before RNS or LXMF installs Python signal handlers.
wrong = []
worker = threading.Thread(target=lambda: wrong.append(start()))
worker.start()
worker.join(4)
assert wrong and not wrong[0]["ok"] and "main thread" in wrong[0]["error"]
assert wrong[0]["restart_required"] is False
current = start()
assert current["ok"] and len(current["address"]) == 32
assert not current["connected"] and not RNS.Transport.interfaces
assert callable(signal.getsignal(signal.SIGINT)) and callable(signal.getsignal(signal.SIGTERM))
assert json.loads(radio_runtime.shutdown())["ok"]
assert start()["restart_required"] is True
(folder / "result").write_text("ok")
