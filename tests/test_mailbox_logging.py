"""Real RNS logging in a disposable, interface-free Messenger process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def exercise():
    # Reticulum owns process-wide logging and can only start once.
    def offline(event, args):
        if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo"):
            os._exit(75)
    sys.addaudithook(offline)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
    import LXMF
    import RNS
    from RNS.vendor import umsgpack
    import messenger
    from mailbox_receive import receive_item

    root = Path.cwd()
    config = root / "reticulum"
    config.mkdir()
    (config / "config").write_text("[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n",
                                   encoding="ascii")
    assert json.loads(messenger.start(str(root), "", 0, "Synthetic"))["ok"]
    try:
        assert not RNS.Transport.interfaces
        dest = messenger._active().dest
        # A new profile has an empty ratchet list until its first announce.
        assert dest.rotate_ratchets() and dest.ratchets
        before = dest.ratchets
        D = RNS.Destination
        peer = D(RNS.Identity(), D.IN, D.SINGLE, "lxmf", "delivery")
        target = D(dest.identity, D.OUT, D.SINGLE, "lxmf", "delivery")
        msg = LXMF.LXMessage(target, peer, "Synthetic", desired_method=LXMF.LXMessage.PROPAGATED)
        msg.pack()
        envelope, = umsgpack.unpackb(msg.propagation_packed)[1]
        damaged = envelope[:-1]
        saved = []
        result = receive_item(damaged, transient_id=RNS.Identity.full_hash(damaged), destination=dest,
                              recipient=dest.hash, sender=peer.hash, authorized=lambda: True, persist=saved.append)
        assert result is None and not saved
        assert dest.ratchets and dest.ratchets is not before  # RNS reloaded on failure.
    finally:
        assert json.loads(messenger.shutdown())["ok"]


class MailboxLogging(unittest.TestCase):
    def test_failed_ratchet_decryption_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR"):
                env[name] = tmp
            if os.name == "nt":
                env["HOMEDRIVE"], env["HOMEPATH"] = os.path.splitdrive(tmp)
            child = subprocess.run([sys.executable, "-IBu", str(Path(__file__).resolve()), "--probe"],
                                   cwd=tmp, env=env, capture_output=True, timeout=30)
            # Avoid reproducing sensitive output even in assertion diagnostics.
            self.assertEqual(child.returncode, 0)
            self.assertFalse(bool(child.stdout or child.stderr), "Messenger wrote to the process log")


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        exercise()
    else:
        unittest.main()
