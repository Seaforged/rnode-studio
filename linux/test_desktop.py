"""A hidden Tk window with a real loopback client. No radio, Internet or existing profile."""

from pathlib import Path
import os
import socket
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SOURCE = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else HERE
sys.path.insert(0, str(SOURCE))
import app


def until(root, condition, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        if condition():
            return
        time.sleep(0.03)
    raise AssertionError("No UI update before timeout")


def exchange():
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    assert Path(app.__file__).resolve().parent == SOURCE
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        rootdir = Path(tmp)
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        root = tk.Tk()
        root.withdraw()
        ui = app.Desktop(root)
        assert ui.profile == rootdir / "rnode-messenger"
        try:
            ui.connect.invoke()
            assert ui.backend is None and "TCP host" in ui.hint["text"]
            ui.name.insert(0, "Loopback")
            ui.host.insert(0, "127.0.0.1")
            ui.port.delete(0, "end")
            ui.port.insert(0, str(listener.getsockname()[1]))
            ui.connect.invoke()
            until(root, lambda: ui.address or not ui.backend)
            assert ui.address and len(ui.address) == 32, ui.hint["text"]
            assert ui.profile.stat().st_mode & 0o777 == 0o700
            listener.settimeout(4)
            link, peer = listener.accept()
            with link:
                assert peer[0] == "127.0.0.1"
                # A passive TCP listener has no Reticulum peer or delivery proof.
                until(root, lambda: ui.status["text"] == "Interface online")
                ui.snapshot(dict(connected=False, messages=[]))
                assert ui.status["text"] == "Waiting for interface"
                until(root, lambda: ui.status["text"] == "Interface online")
                ui.body.insert("1.0", "Local test")
                ui.send_button.invoke()
                assert "32-digit" in ui.hint["text"] and not ui.pending
                # RNS output pasted with a line break. The field then shows the one address that is sent.
                ui.recipient.insert(0, f" <{ui.address.upper()[:16]}\n{ui.address.upper()[16:]}>")
                ui.send_button.invoke()
                assert ui.recipient.get() == ui.address
                until(root, lambda: not ui.pending)
                assert "another person" in ui.hint["text"]
                assert ui.body.get("1.0", "end-1c") == "Local test"
                ui.body.delete("1.0", "end")
                ui.body.insert("1.0", "é" * 1025)
                ui.send_button.invoke()
                assert "2,048" in ui.hint["text"] and not ui.pending
                ui.body.delete("1.0", "end")
                # Presentation only. These two display rows are not sent or received over RNS.
                remote = "de" * 16
                msg = dict(peer=remote, text="Received sample", id="00" * 32, outgoing=False,
                           state="received", timestamp=1767225600)
                ui.snapshot(dict(connected=True, messages=[msg]))
                assert remote in ui.unread and ui.recent.size() == 1
                ui.snapshot(dict(connected=True, messages=[msg], pending_verification=1))
                assert ui.verify.winfo_manager() == "pack" and "Announce" in ui.verify["text"]
                ui.snapshot(dict(connected=True, messages=[msg]))
                assert not ui.verify.winfo_manager() and not ui.verify["text"]
                ui.recent.selection_set(0)
                ui.select(None)
                assert ui.recipient.get() == remote and not ui.unread
                assert "Received sample" in ui.transcript.get("1.0", "end")
                updated = dict(msg, text="My reply", state="delivered", id="ff" * 32, outgoing=True)
                ui.snapshot(dict(connected=True, messages=[msg, updated]))
                assert "LXMF acknowledged · inbox unconfirmed" in ui.transcript.get("1.0", "end")
                assert "delivered" not in ui.transcript.get("1.0", "end")
                assert ui.messages[-1]["state"] == "delivered"
                assert "My reply" in ui.transcript.get("1.0", "end")
                # A rejected switch must not highlight a different recipient.
                other = dict(msg, peer="ab" * 16, id="1a" * 32, text="Other peer")
                ui.snapshot(dict(connected=True, messages=[msg, updated, other]))
                ui.body.insert("1.0", "Unsent")
                ui.recent.selection_clear(0, "end")
                ui.recent.selection_set(0)
                ui.select(None)
                assert ui.recent.curselection() == (1,) and ui.recipient.get() == remote
                assert "My reply" in ui.transcript.get("1.0", "end")
                assert "Other peer" not in ui.transcript.get("1.0", "end")
                ui.recipient.delete(0, "end")
                assert "My reply" not in ui.transcript.get("1.0", "end")
                assert ui.backend.proc.is_alive()
        finally:
            ui.close()
        assert not ui.backend or not ui.backend.proc.is_alive()
        print("PASS real TCP loopback, private profile, UI validation, pasted address, draft retention, "
              "synthetic views and verification banner, exit")


def two_desktops():
    """Two real clients over isolated IPv4 loopback, including RNS subprocess workers."""
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["HOME"] = tmp
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        root = tk.Tk()
        root.withdraw()
        windows = []

        def announce(ui):
            with patch.object(app.messagebox, "askokcancel", return_value=True):
                ui.share.invoke()
            until(root, lambda: not ui.pending)
            assert ui.announced

        try:
            for i in range(2):
                os.environ["XDG_DATA_HOME"] = str(Path(tmp) / f"Client {i} Ö")
                app_window = tk.Toplevel(root)
                app_window.withdraw()
                ui = app.Desktop(app_window)
                windows.append(ui)
                ui.profile.mkdir(parents=True, mode=0o700)
                config = ui.profile / "reticulum"
                config.mkdir(mode=0o700)
                role, option = ("Client", "target_host") if i else ("Server", "listen_ip")
                # Both endpoints lower the stamp cost for this loopback-only test.
                # 15 still exercises multiprocessing in the pinned RNS 1.6.2.
                (config / "config").write_text(
                    "[reticulum]\nshare_instance = no\nenable_transport = no\n"
                    "[stamps]\ndestination_cost = 15\ndestination_value = 15.5\n"
                    f"[interfaces]\n[[Local]]\ntype = TCP{role}Interface\nenabled = yes\n"
                    f"{option} = 127.0.0.1\n{'target' if i else 'listen'}_port = {port}\n")
                ui.name.insert(0, role)
                ui.custom.set(True)
                ui.toggle_mode()
                ui.connect.invoke()
                until(root, lambda: ui.address or not ui.backend)
                assert ui.address and not ui.backend.proc.daemon, ui.hint["text"]
                assert os.getpgid(ui.backend.proc.pid) == ui.backend.proc.pid
            until(root, lambda: all(w.status["text"] == "Interface online" for w in windows))
            # Let the sender find the receiver but delay the reverse announcement.
            # A delivery proof can arrive before the receiver can verify any text.
            receiver, writer = windows
            announce(receiver)
            first = "Loopback \u2603\nSecond line"
            reply = "r" * 2045 + "\u2603"
            assert len(reply.encode()) == 2048
            for sender, recipient, text in ((writer, receiver, first), (receiver, writer, reply)):
                sender.recipient.delete(0, "end")
                sender.recipient.insert(0, recipient.address)
                # Only the first sender has heard nothing from its recipient yet.
                assert sender.guide["text"].startswith("First contact") == (sender is writer)
                sender.body.insert("1.0", text)
                timeout = time.monotonic() + 80
                while True:
                    sender.send_button.invoke()
                    until(root, lambda: not sender.pending)
                    if not sender.body.get("1.0", "end-1c"):
                        break
                    assert sender.hint["text"].startswith("Path requested"), sender.hint["text"]
                    assert time.monotonic() < timeout, "No announced destination"
                    time.sleep(3)
                def acknowledged():
                    return (any(r["outgoing"] and r["state"] == "delivered" and r["text"] == text
                                for r in sender.messages)
                            and "LXMF acknowledged · inbox unconfirmed" in sender.transcript.get("1.0", "end"))

                until(root, acknowledged, seconds=60)
                if sender is writer:
                    until(root, lambda: receiver.verify.winfo_manager() == "pack")
                    assert not receiver.messages and not receiver.contacts and not receiver.recent.size()
                    view = receiver.verify["text"] + receiver.transcript.get("1.0", "end")
                    assert "Announce" in view and first not in view and writer.address not in view
                    announce(writer)
                until(root, lambda: not recipient.verify.winfo_manager() and any(
                    r["peer"] == sender.address and r["text"] == text and r["state"] == "received"
                    for r in recipient.messages), seconds=60)
            for ui in windows:
                assert len(ui.messages) == 2 and {m["text"] for m in ui.messages} == {first, reply}
            # Reopen the client with the same temporary profile and worker configuration.
            previous = writer.address
            worker = writer.backend.proc
            writer.close()
            windows.remove(writer)
            assert worker.exitcode == 0 and writer.timer not in root.tk.call("after", "info")
            window = tk.Toplevel(root)
            window.withdraw()
            reopened = app.Desktop(window)
            windows.append(reopened)
            assert reopened.profile == writer.profile
            reopened.name.insert(0, "Client")
            reopened.custom.set(True)
            reopened.toggle_mode()
            reopened.connect.invoke()
            until(root, lambda: reopened.address and len(reopened.messages) == 2)
            assert reopened.address == previous and reopened.messages == writer.messages
            print("PASS two Tk clients, real announcements, first-contact guide, bidirectional inbox and separate "
                  "LXMF acknowledgements")
            print("PASS delayed sender verification, exact 2,048-byte reply and profile restart")
        finally:
            for ui in windows:
                ui.close()
                assert ui.timer not in root.tk.call("after", "info")
            root.destroy()


if __name__ == "__main__":
    exchange()
    two_desktops()
