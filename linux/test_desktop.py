"""Hidden Tk windows with real loopback clients. No radio, Internet or existing profile. Nine checks use a
stand-in instead and say so in their PASS line: draft_owner, reading_position, selection_and_unseen,
small_window, larger_text, stopped_window and mailbox_window (Tk with a recording engine), interrupted_reply (a
worker that only breaks its reply) and blocked_check (the real worker loop and grant over an engine that only
waits). saved_history starts no engine at all: it reads temporary profile files with the engine's own reader.
mailbox_refusal runs the real engine and its real mailbox entry point, which refuses before it contacts a node.
peers_and_routes is left out of the ordinary run and runs alone with --peers: two real clients and their spawned
workers at the stamp costs RNS ships, which takes minutes.

The checks run as the mode the tree under test ships in build_mode.py and say so first. A Direct tree skips, by
name, the mailbox checks and the two that bring their own Reticulum profile, which only a Private build accepts.
It runs usb_start instead: the real worker process over a local double of the engine, with a pseudo-terminal as
the serial port. Nothing is attached to that port and nothing is written to it."""

import contextlib
import fcntl
import hashlib
import json
from pathlib import Path
import os
import queue
import signal
import socket
import sys
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PEERS = "--peers" in sys.argv[1:]  # run peers_and_routes alone. The ordinary run leaves it out: it takes minutes
PATHS = [arg for arg in sys.argv[1:] if arg != "--peers"]
SOURCE = Path(PATHS[0]).resolve() if len(PATHS) == 1 else HERE
sys.path.insert(0, str(SOURCE))
import app

USB = ("[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n[[Bench RNode]]\n"
       "type = RNodeInterface\nenabled = yes\nport = {port}\nfrequency = 868000000\nbandwidth = 125000\n"
       "txpower = 14\nspreadingfactor = 8\ncodingrate = 5\n")


def asked(answer=True):
    """In place of the question a start from the local profile asks in this mode: Direct's own scrolling window
    for the USB settings, or the platform's message box."""
    return patch.object(*((app, "review") if app.MODE == "direct" else (app.messagebox, "askyesno")),
                        return_value=answer)


def virtual_port():
    """A pseudo-terminal as (the side to keep, the name of the port). The port side is closed here, as nothing but
    the engine opens a real one, and the name lasts until the kept side is closed."""
    master, slave = os.openpty()
    port = os.ttyname(slave)
    os.close(slave)
    return master, port


def local_profile(profile, port=None):
    """reticulum/config for a start from the local profile in this build's mode: the one USB radio Direct accepts,
    on a pseudo-terminal, or any file at all for Private."""
    folder = profile / "reticulum"
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    profile.chmod(0o700)
    if app.MODE == "direct" and port is None:
        if not hasattr(local_profile, "pty"):
            local_profile.pty = virtual_port()  # kept for the whole run
        port = local_profile.pty[1]
    (folder / "config").write_bytes(USB.format(port=port).encode() if app.MODE == "direct" else b"[reticulum]\n")


def until(root, condition, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        if condition():
            return
        time.sleep(0.03)
    raise AssertionError("No UI update before timeout")


def shut(root, ui):
    """Close as a user who accepts any question, then wait for the bounded shutdown."""
    for _ in range(2):  # a stop that needs attention keeps the window open once
        if ui.closed:
            return
        ui.close()
        if ui.prompt:
            ui.prompt_close.invoke()
        if not ui.closed:  # a destroyed root cannot be updated again
            until(root, lambda: ui.closed or not ui.stopping)
    assert ui.closed, ui.hint["text"]


def jobs(pid):
    """Live processes other than the worker in the worker's private session."""
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_bytes().rsplit(b")", 1)[1].split()
        except OSError:
            continue
        if int(fields[2]) == pid and int(stat.parent.name) != pid and fields[0] != b"Z":
            found.append(int(stat.parent.name))
    return found


def named_semaphores():
    """The named semaphores multiprocessing has made on this host, as /dev/shm lists them."""
    return {name for name in os.listdir("/dev/shm") if name.startswith("sem.mp-")}


def exchange():
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    assert Path(app.__file__).resolve().parent == SOURCE
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener, contextlib.ExitStack() as links:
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
                # The rejection carries no live interface status. A fresh poll
                # must enable Send again before the next validation attempt.
                assert not ui.can_submit() and str(ui.send_button["state"]) == "disabled"
                until(root, ui.can_submit)
                assert ui.body.get("1.0", "end-1c") == "Local test"
                ui.body.delete("1.0", "end")
                ui.body.insert("1.0", "é" * 1025)
                ui.send_button.invoke()
                assert "2,048" in ui.hint["text"] and not ui.pending
                ui.body.delete("1.0", "end")
                # The engine is killed while a draft waits. Reconnect, in the same window, uses what Connect
                # submitted rather than the hidden form, and leaves the draft unsent.
                ui.body.insert("1.0", "Kept draft")
                ui.host.delete(0, "end")
                ui.host.insert(0, "192.0.2.1")
                address, worker = ui.address, ui.backend.proc
                os.killpg(worker.pid, signal.SIGKILL)
                until(root, lambda: not ui.backend)
                assert ui.status["text"] == "Stopped" and worker.exitcode == -signal.SIGKILL, ui.hint["text"]
                assert ui.recovery.winfo_manager() == "pack" and str(ui.again["state"]) == "normal"
                assert f"TCP host 127.0.0.1, port {listener.getsockname()[1]}." in ui.recovery_text.get("1.0", "end-1c")
                assert not ui.can_submit() and ui.body.get("1.0", "end-1c") == "Kept draft"
                ui.again.invoke()
                ui.again.invoke()  # a second press starts nothing more
                assert ui.status["text"] == "Reconnecting…" and str(ui.again["state"]) == "disabled"
                until(root, lambda: ui.status["text"] == "Interface online" or not ui.backend)
                links.enter_context(listener.accept()[0])  # the submitted loopback listener
                assert ui.address == address and ui.backend.proc.is_alive(), ui.hint["text"]
                assert not ui.recovery.winfo_manager() and not ui.pending and not ui.messages
                assert ui.body.get("1.0", "end-1c") == "Kept draft" and str(ui.body["state"]) == "normal"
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
                # The draft raises a real close question. A second close and status polling leave it intact.
                ui.close()
                box = ui.prompt
                assert box.winfo_exists() and "draft" in ui.prompt_text["text"]
                ui.close()
                assert ui.prompt is box and sum(isinstance(w, tk.Toplevel) for w in root.winfo_children()) == 1
                polled = ui.next_status
                until(root, lambda: ui.next_status > polled)
                ui.prompt_keep.invoke()
                assert not ui.prompt and not box.winfo_exists() and ui.body.get("1.0", "end-1c") == "Unsent"
                assert ui.backend.proc.is_alive() and not ui.stopping and not ui.closed
                # Close while a send is with the engine. It has no path, so the engine rejects it before
                # shutting down. The window then stays open with the unsent text.
                ui.to_address.set(remote)
                until(root, ui.can_submit)
                ui.send_button.invoke()
                ui.close()
                assert "still being sent" in ui.prompt_text["text"]
                worker = ui.backend.proc
                ui.prompt_close.invoke()
                until(root, lambda: not ui.stopping)
                assert not ui.closed and worker.exitcode == 0, ui.hint["text"]
                assert ui.hint["text"].startswith("The last message was not sent: Path requested.")
                assert ui.hint["text"].endswith("Its text was kept in the message box.")
                assert ui.body.get("1.0", "end-1c") == "Unsent" and str(ui.body["state"]) == "normal"
                assert not ui.recovery.winfo_manager()  # a close the user asked for never offers Reconnect
        finally:
            shut(root, ui)
        assert not ui.backend or not ui.backend.proc.is_alive()
        print("PASS real TCP loopback, private profile, UI validation, pasted address, draft retention, "
              "Reconnect after a killed engine, synthetic views and verification banner, close question, "
              "send during close, exit")


class Cut:
    """Test-only synchronization point on the window's end of the worker pipe. Everything passes through until
    the worker answers a send, which shows that the engine saved the message and returned from the LXMF
    handoff. The cut keeps that answer, waits at most 40 seconds to be released, stops only this worker's
    process group and reports the closed pipe that the window would then find."""

    def __init__(self, backend):
        self.backend, self.pipe, self.op, self.answer = backend, backend.pipe, None, None
        self.answered, self.release = threading.Event(), threading.Event()
        backend.pipe = self

    def send_bytes(self, data):
        self.op = json.loads(data)[0]
        self.pipe.send_bytes(data)

    def recv_bytes(self, limit):
        data = self.pipe.recv_bytes(limit)
        if self.op != "send":
            return data
        self.answer = json.loads(data)
        self.answered.set()
        self.release.wait(40)
        os.killpg(self.backend.proc.pid, signal.SIGKILL)
        raise EOFError

    def close(self):
        self.pipe.close()


class Tap:
    """Test-only copy of what passes the window's end of the worker pipe: the name and time of each request, the
    newest status, and every other answer as its bytes came. Nothing is held, changed or added, so the worker is
    the spawned one and the number it reads at Stop is the window's own."""

    def __init__(self, backend):
        self.pipe, self.op, self.sent, self.when, self.status, self.answers = backend.pipe, None, [], [], None, []
        backend.pipe = self

    def send_bytes(self, data):
        self.pipe.send_bytes(data)
        self.op = json.loads(data)[0]
        self.when.append(time.monotonic())
        self.sent.append(self.op)

    def recv_bytes(self, limit):
        data = self.pipe.recv_bytes(limit)
        op, self.op = self.op, None  # the answer to a request from before the tap is not kept
        if op == "status":
            self.status = json.loads(data)
        elif op:
            self.answers.append((op, data, time.monotonic()))
        return data

    def close(self):
        self.pipe.close()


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

        def inbox(ui, text):
            """Copies of a text in that client's own inbox. Never read from an acknowledgement."""
            return sum(m["text"] == text and m["state"] == "received" for m in ui.messages)

        notices = set(app.ROUTE_NOTICES.values()) | {app.ROUTE_KNOWN}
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
                    # The engine names the route it refused, so the notice is under the recipient and the line
                    # for errors is free. The text and the address are kept, and only the next press sends.
                    assert sender.guide["text"] in notices and not sender.hint["text"], (
                        sender.guide["text"], sender.hint["text"])
                    assert sender.body.get("1.0", "end-1c") == text and sender.recipient.get() == recipient.address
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
            # The writer's engine is killed with a send in flight, so nobody knows whether LXMF took it. Reconnect
            # keeps the text and the warning and sends nothing. The text goes once, when the user sends it again.
            worker, me, again = writer.backend.proc, writer.address, "Sent once, after Reconnect"
            os.killpg(worker.pid, signal.SIGSTOP)
            writer.body.insert("1.0", again)
            writer.send_button.invoke()
            assert writer.pending == "send"
            os.killpg(worker.pid, signal.SIGKILL)
            until(root, lambda: not writer.backend)
            assert writer.status["text"] == "Stopped" and worker.exitcode == -signal.SIGKILL, writer.hint["text"]
            assert app.SEND_UNKNOWN in writer.recovery_text.get("1.0", "end-1c")
            assert app.RADIO_UNKNOWN in writer.recovery_text.get("1.0", "end-1c")
            assert "not sent" not in writer.hint["text"]
            with patch.object(app.messagebox, "askyesno", return_value=True) as ask:
                writer.again.invoke()
                assert "radio" in ask.call_args.args[1] and "is unchanged since you connected" in ask.call_args.args[1]
            until(root, lambda: writer.status["text"] == "Interface online" or not writer.backend, seconds=60)
            assert writer.backend and writer.address == me, writer.hint["text"]
            assert writer.body.get("1.0", "end-1c") == again and writer.recipient.get() == receiver.address
            assert writer.recovery_text.get("1.0", "end-1c") == app.SEND_UNKNOWN and len(writer.messages) == 2
            announce(receiver)  # the killed engine had not saved the path to its peer
            timeout = time.monotonic() + 80
            while writer.body.get("1.0", "end-1c"):
                assert time.monotonic() < timeout, writer.hint["text"]
                until(root, writer.can_submit)
                with patch.object(app.messagebox, "askyesno", return_value=True) as ask:
                    writer.send_button.invoke()
                    assert ask.call_args.args[0] == "Possible duplicate"
                until(root, lambda: not writer.pending)
            until(root, lambda: any(r["text"] == again and r["state"] == "received" for r in receiver.messages),
                  seconds=60)
            assert not writer.recovery.winfo_manager()
            for ui in windows:
                assert [m["text"] for m in ui.messages].count(again) == 1 and len(ui.messages) == 3
            # The harder stop. The engine saves the next text and hands it to LXMF, and the worker is stopped
            # before the window gets the answer. The cut holds that answer until the text is in the other inbox.
            hard = "Handed to LXMF before the stop"
            cut, worker = Cut(writer.backend), writer.backend.proc
            until(root, writer.can_submit)
            writer.body.insert("1.0", hard)
            writer.send_button.invoke()
            until(root, cut.answered.is_set, seconds=40)
            assert cut.answer["ok"] and [m["state"] for m in cut.answer["messages"] if m["text"] == hard] == ["queued"]
            until(root, lambda: inbox(receiver, hard) == 1, seconds=40)
            cut.release.set()
            until(root, lambda: not writer.backend)
            assert writer.status["text"] == "Stopped" and worker.exitcode == -signal.SIGKILL, writer.hint["text"]
            assert app.SEND_UNKNOWN in writer.recovery_text.get("1.0", "end-1c")
            assert writer.body.get("1.0", "end-1c") == hard and all(m["text"] != hard for m in writer.messages)
            saved = json.loads((writer.profile / "history.json").read_bytes())["rows"]
            assert [(r["outgoing"], r["state"] in ("queued", "delivered")) for r in saved if r["text"] == hard] \
                == [(True, True)]
            # Reconnect brings the saved row back as it was left. It sends, queues and announces nothing.
            with patch.object(app.messagebox, "askyesno", return_value=True):
                writer.again.invoke()
            until(root, lambda: writer.status["text"] == "Interface online" or not writer.backend, seconds=60)
            assert writer.backend and writer.address == me and not writer.pending, writer.hint["text"]
            assert [m["state"] in ("unconfirmed", "delivered") for m in writer.messages if m["text"] == hard] == [True]
            assert all(m["state"] != "queued" for m in writer.messages)
            assert writer.body.get("1.0", "end-1c") == hard and writer.recipient.get() == receiver.address
            assert writer.recovery_text.get("1.0", "end-1c") == app.SEND_UNKNOWN
            # The receipt either reached the stopped engine's history or not. This engine saves no retry time, so a
            # copy without an outcome is never sent again: nothing is asked or sent, and the draft stays. A new
            # message needs other words, and emptying the box ends the uncertain send. An acknowledged copy still
            # asks first, because the warning says more than the row.
            saved_state, = [m["state"] for m in writer.messages if m["text"] == hard]
            until(root, writer.can_submit)
            text = hard
            if saved_state == "unconfirmed":
                with patch.object(app.messagebox, "askyesno") as ask, \
                        patch.object(app.messagebox, "askretrycancel") as retry:
                    writer.send_button.invoke()
                assert not ask.called and not retry.called and not writer.pending, writer.hint["text"]
                assert writer.hint["text"] == app.REPEAT_HELD and writer.body.get("1.0", "end-1c") == hard
                writer.body.delete("1.0", "end")
                until(root, lambda: not writer.uncertain)
                text = hard + ", in other words"
                writer.body.insert("1.0", text)
            asks = text == hard

            def press(agree):
                with patch.object(app.messagebox, "askyesno", return_value=agree) as ask:
                    writer.send_button.invoke()
                assert ask.called == asks, ask.call_args
                if asks:
                    assert ask.call_args.args[0] == "Possible duplicate" and ask.call_args.kwargs["default"] == "no"
                    assert "shows the same text as a message from you" in ask.call_args.args[1]

            # No path back yet: the stopped engine never saved one. The send is refused with what to do.
            press(True)
            until(root, lambda: not writer.pending)
            assert writer.guide["text"] == app.NO_ROUTE and not writer.hint["text"], (
                writer.guide["text"], writer.hint["text"])
            assert writer.body.get("1.0", "end-1c") == text
            assert bool(writer.recovery.winfo_manager()) == asks
            # With a path, anything dispatched without the user would now arrive. Nothing does. The engine's own
            # status says the route is known, and the notice asks for a check of the address and another Send.
            announce(receiver)
            until(root, lambda: writer.guide["text"] == app.ROUTE_KNOWN, seconds=20)
            quiet = time.monotonic() + 8
            while time.monotonic() < quiet:
                root.update()
                time.sleep(0.03)
            assert inbox(receiver, hard) == 1 and not writer.pending and writer.body.get("1.0", "end-1c") == text
            until(root, writer.can_submit)
            if asks:
                press(False)
                assert not writer.pending and writer.body.get("1.0", "end-1c") == hard
            # Only the user's send goes, and the other inbox then holds it: a duplicate only after approval.
            timeout = time.monotonic() + 80
            while writer.body.get("1.0", "end-1c"):
                assert time.monotonic() < timeout, writer.hint["text"]
                until(root, writer.can_submit)
                press(True)
                until(root, lambda: not writer.pending)
            until(root, lambda: inbox(receiver, text) == (2 if asks else 1), seconds=60)
            assert inbox(receiver, hard) == (2 if asks else 1) and not writer.recovery.winfo_manager()
            assert [m["text"] for m in writer.messages].count(hard) == (2 if asks else 1)
            assert len(writer.messages) == 5
            # A directory in place of the receiver's history makes every save fail, even for a privileged user.
            history = receiver.profile / "history.json"
            history.unlink()
            history.mkdir()
            writer.body.insert("1.0", "Storage check")
            writer.send_button.invoke()
            until(root, lambda: not writer.pending)
            assert not writer.body.get("1.0", "end-1c"), writer.hint["text"]
            until(root, lambda: receiver.history_error.startswith("Cannot save history"), seconds=60)
            # The warning is in the bottom line. A lesser note gives the line back at the next failed check.
            assert receiver.hint["text"].startswith("Cannot save history") and str(receiver.hint["fg"]) == app.ERROR
            receiver.copy.invoke()
            assert receiver.hint["text"] == "LXMF address copied." and root.clipboard_get() == receiver.address
            until(root, lambda: receiver.hint["text"].startswith("Cannot save history"), seconds=20)
            assert str(receiver.hint["fg"]) == app.ERROR
            until(root, lambda: any(r["text"] == "Storage check" and r["state"] == "delivered"
                                    for r in writer.messages), seconds=60)
            # The path is a directory. The engine cannot verify any rows and the close question names the risk.
            until(root, lambda: any(m["text"] == "Storage check" and m["id"] in receiver.unsure
                                    for m in receiver.messages), seconds=20)
            receiver.close()
            assert "The last status check failed: Cannot save history" in receiver.prompt_text["text"]
            assert app.UNSURE_HELD in receiver.prompt_text["text"], receiver.prompt_text["text"]
            worker = receiver.backend.proc
            receiver.prompt_close.invoke()
            until(root, lambda: not receiver.stopping)
            assert not receiver.closed and worker.exitcode == 0 and receiver.status["text"] == "Stopped"
            assert receiver.hint["text"].startswith("Stopped with unsaved history."), receiver.hint["text"]
            history.rmdir()
            receiver.close()  # shutdown failed to confirm a final save, so closing asks again
            assert receiver.prompt_text["text"] == "• " + app.UNSURE_LOST, receiver.prompt_text["text"]
            receiver.prompt_close.invoke()
            assert receiver.closed
            windows.remove(receiver)
            # Reopen the client with the same temporary profile and worker configuration.
            previous = writer.address
            worker = writer.backend.proc
            writer.close()  # nothing unsent or unsaved, so no question
            assert not writer.prompt and writer.stopping
            until(root, lambda: writer.closed)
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
            until(root, lambda: reopened.address and len(reopened.messages) == 6)
            assert reopened.address == previous and reopened.messages == writer.messages
            # A stopped worker never answers. Closing is bounded, ends only the worker's session and stays open.
            stalled = reopened.backend.proc
            os.killpg(stalled.pid, signal.SIGSTOP)
            with patch.object(app, "STOP_WAIT", 1):
                reopened.close()
                assert not reopened.prompt and reopened.stopping
                until(root, lambda: not reopened.stopping, seconds=15)
            hint = reopened.hint["text"]
            assert not reopened.closed and stalled.exitcode == -signal.SIGKILL, hint
            assert hint.startswith("Messaging ended without confirming") and "radio" in hint and "standby" not in hint
            reopened.close()
            assert reopened.closed
            windows.remove(reopened)
            print("PASS two Tk clients, real announcements, first-contact guide, bidirectional inbox and separate "
                  "LXMF acknowledgements")
            print("PASS delayed sender verification, exact 2,048-byte reply and profile restart")
            print("PASS a send in flight when the engine is killed stays uncertain through Reconnect and is "
                  "delivered once after the user confirms a new send")
            print("PASS real engines: a worker stopped after the engine saved a message and handed it to LXMF, "
                  "before the window got the answer, leaves the saved row. Reconnect sends nothing, a send "
                  "without a path says what to do, and a second copy reaches the other inbox only after approval")
            print(f"PASS the saved copy came back {saved_state}: " + (
                "it was not sent again, nothing was asked, and a new message in other words went once"
                if saved_state == "unconfirmed" else "the same text asked first and went again only after Yes"))
            print("PASS failed history save shown through close, normal close and bounded stop of a stalled worker")
        finally:
            for ui in windows:
                shut(root, ui)
                assert ui.timer not in root.tk.call("after", "info")
            root.destroy()


def peers_and_routes():
    """Two real clients over isolated IPv4 loopback, each with its spawned worker and the stamp costs RNS ships:
    Peers and routes as a person uses it. One explicit announcement and one text each way, three route requests
    from one window and no other traffic of the application. It takes minutes, so it runs only when asked for."""
    began = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["HOME"] = tmp
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        root = tk.Tk()
        root.withdraw()
        windows, pairs, asked = [], [], [0]

        def wait(condition, seconds, step):
            try:  # the whole flow ends within twenty minutes, whatever a step may take
                until(root, condition, min(seconds, began + 1200 - time.monotonic()))
            except AssertionError:
                raise AssertionError(f"{step}: not seen within {seconds} s") from None

        def connect(i):
            os.environ["XDG_DATA_HOME"] = str(Path(tmp) / f"Peer {i}")
            frame = tk.Toplevel(root)
            frame.withdraw()
            ui = app.Desktop(frame)
            windows.append(ui)
            role, option = ("Client", "target_host") if i else ("Server", "listen_ip")
            if not ui.profile.exists():
                ui.profile.mkdir(parents=True, mode=0o700)
                config = ui.profile / "reticulum"
                config.mkdir(mode=0o700)
                # No [stamps] section: announcements, route requests and links cost what RNS ships.
                (config / "config").write_text(
                    "[reticulum]\nshare_instance = no\nenable_transport = no\n"
                    f"[interfaces]\n[[Local]]\ntype = TCP{role}Interface\nenabled = yes\n"
                    f"{option} = 127.0.0.1\n{'target' if i else 'listen'}_port = {port}\n")
            ui.name.insert(0, role)
            ui.custom.set(True)
            ui.toggle_mode()
            ui.connect.invoke()
            wait(lambda: ui.address or not ui.backend, 60, "start")
            assert ui.address and ui.backend.grant is not None, ui.hint["text"]
            tap = Tap(ui.backend)
            wait(lambda: tap.status, 15, "first status")
            return ui, tap

        def marks():
            return [(len(tap.sent), [m["id"] for m in ui.messages]) for ui, tap in pairs]

        def only_read(before, polls=2):
            """Since then each window asked its worker for status alone, and no message ID came or went."""
            for (ui, tap), (n, ids) in zip(pairs, before):
                wait(lambda: tap.sent[n:].count("status") >= polls, 20, "status checks")
                assert set(tap.sent[n:]) == {"status"} and [m["id"] for m in ui.messages] == ids

        def announce(ui):
            wait(ui.can_submit, 20, "idle before Announce")
            with patch.object(app.messagebox, "askokcancel", return_value=True):
                ui.share.invoke()
            wait(lambda: not ui.pending, 60, "Announce answered")
            assert ui.announced
            return time.monotonic()

        def listed(ui, peer, name, since):
            """The other window's announcement arrives: its complete address is drawn only on Refresh list."""
            wait(lambda: ui.heard and [p["address"] for p in ui.heard] == [peer.address], 420,
                 "the announcement in the other window's status")
            took = round(time.monotonic() - since)
            assert not ui.peer_list.size() and "The list below is older" in ui.peer_summary["text"]
            ui.relist_button.invoke()
            row = ui.peer_list.get(0)
            assert ui.peer_list.size() == 1 and row.startswith(peer.address + "   heard ")
            assert "route stored" in row and row.endswith("unverified name: " + name)
            ui.peer_list.selection_set(0)
            ui.peer_list.event_generate("<<ListboxSelect>>")
            wait(lambda: str(ui.pick_button["state"]) == "normal", 10, "the row selected")
            return took

        def route(ui, tap, control):
            """One approved press, and a second that finds the button disabled. Returns what the window adopted."""
            wait(lambda: str(control["state"]) == "normal" and time.monotonic() - asked[0] > 2.5, 20,
                 "a route request offered")
            with patch.object(app, "review", return_value=True) as question:
                control.invoke()
                control.invoke()
            assert question.call_count == 1 and question.call_args.args[1].count(ui.recipient.get()) == 1
            wait(lambda: not ui.pending, 20, "the route answer")
            asked[0] = time.monotonic()
            assert tap.answers[-1][0] == "request_peer_path" and ui.lookup, ui.peer_said["text"]
            return ui.lookup

        try:
            pairs += [connect(0), connect(1)]
            (a, ta), (b, tb) = pairs
            wait(lambda: a.can_submit() and b.can_submit(), 60, "both interfaces online")
            first, reply = "Peer flow \u2603\nfirst text", "Peer flow reply"
            # Off at both starts, as the engine itself reports it. Opening the window and Refresh list ask nothing.
            before = marks()
            for ui, tap in pairs:
                assert tap.status["discovery_enabled"] is False and tap.status["nearby_peers"] == []
                assert tap.status["peer_lookup"] is None and not ui.listening and not ui.messages
                ui.peers_button.invoke()
                assert "Listening is off" in ui.peer_summary["text"] and not ui.peer_list.size()
                ui.relist_button.invoke()
            only_read(before)
            for ui, tap in pairs:
                wait(ui.can_submit, 20, "idle before Start listening")
                ui.listen_button.invoke()
                ui.listen_button.invoke()  # disabled until the answer
                wait(lambda: ui.listening and not ui.pending, 20, "listening on")
                assert tap.sent.count("set_discovery") == 1 and ui.heard == [] and not ui.peer_list.size()
                assert "Heard up to now: 0 of at most 32" in ui.peer_summary["text"]
            # One announcement from the first window. The second lists its complete address, and a draft there
            # survives No and Yes to the recipient question.
            heard = [listed(b, a, "Server", announce(a))]
            b.body.insert("1.0", first)
            with patch.object(app.messagebox, "askyesno", return_value=False) as question:
                b.pick_button.invoke()
            assert question.call_args.args[1].count(a.address) == 1 and question.call_args.kwargs["default"] == "no"
            assert not b.recipient.get() and b.body.get("1.0", "end-1c") == first
            assert b.peer_said["text"] == "The recipient and the draft are unchanged."
            with patch.object(app.messagebox, "askyesno", return_value=True):
                b.pick_button.invoke()
            assert b.recipient.get() == a.address and b.body.get("1.0", "end-1c") == first and not b.pending
            # Cancel requests nothing. Request route finds the stored route and sends no request. Refresh route
            # drops it and sends one, and the engine reports the route that then arrives.
            wait(lambda: str(b.route_button["state"]) == "normal", 20, "a route request offered")
            with patch.object(app, "review", return_value=False) as question:
                b.route_button.invoke()
            assert question.call_args.args[1].count(a.address) == 1 and not b.pending
            assert b.peer_said["text"] == "Nothing was requested." and "request_peer_path" not in tb.sent
            seen = route(b, tb, b.route_button)
            assert (seen["status"], seen["request_sent"], seen["refreshed"]) == ("known", False, False)
            assert "so no request was sent" in b.route_said["text"] and "No message was sent." in b.route_said["text"]
            refreshes = 0
            while True:
                refreshes += 1
                seen = route(b, tb, b.refresh_button)
                if seen["status"] != "blocked" or refreshes == 3:  # the old route had not gone in five seconds
                    break
            assert seen["status"] in ("waiting", "known") and seen["request_sent"] and seen["refreshed"], seen["status"]
            wait(lambda: b.lookup and b.lookup["status"] != "waiting", 40, "the route request's thirty seconds")
            assert (b.lookup["status"], b.lookup["request_sent"], b.lookup["refreshed"]) == ("known", True, True)
            assert b.route_said["text"].startswith("The stored route was dropped. A route arrived and is stored here.")
            answered = bool(b.heard) and b.heard[0]["response"]  # the row is from the route answer now, or not
            # None of it sent a text, announced the second window or changed its draft.
            assert not a.messages and not b.messages and not a.held and a.heard == [] and not a.peer_list.size()
            assert b.body.get("1.0", "end-1c") == first and b.recipient.get() == a.address
            assert tb.sent.count("request_peer_path") == 1 + refreshes and not {"send", "announce"} & set(tb.sent)
            # One announcement from the second window. The first picks it from its own list: no draft, no question.
            heard.append(listed(a, b, "Client", announce(b)))
            with patch.object(app.messagebox, "askyesno") as question:
                a.pick_button.invoke()
            assert not question.called and a.recipient.get() == b.address and not a.pending
            # One text each way, pressed once, to the address chosen from the list.
            a.body.insert("1.0", reply)
            for sender, recipient, text in ((b, a, first), (a, b, reply)):
                wait(sender.can_submit, 20, "idle before Send")
                with patch.object(app.messagebox, "askyesno") as question:
                    sender.send_button.invoke()
                wait(lambda: not sender.pending, 60, "the answer to Send")
                assert not question.called and not sender.body.get("1.0", "end-1c"), sender.guide["text"]
                wait(lambda: sum(m["text"] == text and m["state"] == "received" and m["peer"] == sender.address
                                 for m in recipient.messages) == 1, 300, "the text in the other inbox")
                wait(lambda: any(m["outgoing"] and m["text"] == text and m["state"] == "delivered"
                                 for m in sender.messages), 120, "the LXMF acknowledgement")
            # List and status activity afterwards: the window closed and opened again, Refresh list, a selection
            # and status checks. Listening stays on, each text is saved once and nothing else is asked.
            before = marks()
            for ui, tap in pairs:
                ui.close_peers()
                ui.peers_button.invoke()
                assert ui.listening and ui.peer_list.size() == len(ui.heard) <= 1  # a row goes after ten minutes
                ui.relist_button.invoke()
                ui.peer_list.selection_set(0, "end")
                ui.peer_list.event_generate("<<ListboxSelect>>")
            only_read(before, 3)
            for ui, tap in pairs:
                saved = json.loads((ui.profile / "history.json").read_bytes())["rows"]
                assert sorted(r["text"] for r in saved) == sorted((first, reply)) and len({r["id"] for r in saved}) == 2
                assert sorted(m["id"] for m in ui.messages) == sorted(r["id"] for r in saved)
                assert tap.sent.count("send") == 1 and tap.sent.count("announce") == 1
            assert ta.status["peer_lookup"] is None and "request_peer_path" not in ta.sent
            # Stop while a route refresh is with the worker. The engine holds a dropped route for a quarter of a
            # second at the most, so Stop is asked 30 ms after the request went to the worker, which a person cannot
            # aim at. Whichever came first, the bytes of the answer say who gave it: the engine writes no spaces.
            ages = [row["age_seconds"] for row in ta.status["nearby_peers"]]
            wait(lambda: str(b.refresh_button["state"]) == "normal" and time.monotonic() - asked[0] > 2.5, 20,
                 "a route request offered")
            worker, shared, n = b.backend.proc, b.backend.grant, len(tb.sent)
            with patch.object(app, "review", return_value=True):
                b.refresh_button.invoke()
            assert b.pending == "request_peer_path" and shared.value == 0
            limit = time.monotonic() + 10
            while "request_peer_path" not in tb.sent[n:]:
                assert time.monotonic() < limit
                time.sleep(0.001)
            time.sleep(max(0, tb.when[n + tb.sent[n:].index("request_peer_path")] + 0.03 - time.monotonic()))
            stop = time.monotonic()
            b.close()
            assert shared.value == app.HALT and b.stopping and not b.peers and not b.listening and b.lookup is None
            wait(lambda: b.closed, 30, "the window closed after Stop")
            ended = round(time.monotonic() - stop, 1)
            (op, raw, at), (last, final, _) = tb.answers[-2:]
            assert worker.exitcode == 0 and (op, last) == ("request_peer_path", "shutdown")
            assert json.loads(final)["ok"] is True and tb.sent[n:].count("request_peer_path") == 1
            answer = json.loads(raw)
            if answer["ok"]:
                halted = ("the route request was answered before Stop reached the worker, so this run shows an "
                          "ordinary Stop and no cancelled refresh")
            else:
                assert answer["error"].endswith("Session is closing. No route request sent."), "another refusal"
                halted = ("the ENGINE refused the waiting refresh" if raw.startswith(b'{"ok":false') else
                          "the WORKER refused the refresh before it asked the engine") + (
                              f" {round((at - stop) * 1000)} ms after Stop: no route request was sent")
            # A fresh session of the second window: nothing listens, nothing is listed and no route is reported.
            # The first window's session went on and heard nothing new from that start.
            windows.remove(b)
            pairs[1] = again, tn = connect(1)
            wait(lambda: again.can_submit() and len(again.messages) == 2, 60, "the fresh session online")
            assert again.address == b.address and [m["id"] for m in again.messages] == [m["id"] for m in b.messages]
            assert tn.status["discovery_enabled"] is False and tn.status["nearby_peers"] == []
            assert tn.status["peer_lookup"] is None and not again.listening and again.lookup is None
            again.peers_button.invoke()
            assert "Listening is off, as at every start" in again.peer_summary["text"] and not again.peer_list.size()
            again.recipient.insert(0, a.address)  # typed, as the list offers nothing
            wait(lambda: str(again.route_button["state"]) == "normal", 20, "a route request offered")
            assert again.route_to["text"] == a.address and not again.route_said["text"]
            only_read(marks(), 3)
            assert set(tn.sent) == {"status"} and a.listening and len(a.messages) == 2
            for row, age in zip(ta.status["nearby_peers"], ages):  # none, once ten minutes have passed
                assert row["address"] == b.address and row["age_seconds"] > age
            assert time.monotonic() - began < 1200
            for name, taps in (("first window", (ta,)), ("second window, both sessions", (tb, tn))):
                sent = [op for tap in taps for op in tap.sent]
                print(f"COUNT {name}: start {len(taps)}, " + ", ".join(
                    f"{op} {sent.count(op)}" for op in ("set_discovery", "announce", "request_peer_path", "send",
                                                        "shutdown", "status")))
            print(f"TIME announcements listed after {heard[0]} s and {heard[1]} s, Stop to closed window {ended} s, "
                  f"whole flow {round(time.monotonic() - began)} s")
            print("PASS real engines, spawned workers and RNS's own stamp costs: listening is off at both starts "
                  "and stays off through status checks; after Start listening one real announcement puts the "
                  "sender's complete address and unverified name in the other window, drawn on Refresh list")
            print("PASS choosing the row keeps the draft on No and changes only the recipient on Yes; Cancel "
                  "requests nothing; Request route reports the stored route with no request; Refresh route "
                  f"({refreshes} press) drops it, sends one request and reports the route that arrives"
                  + (", which the list then holds as a route answer" if answered else "") + "; no text went meanwhile")
            print("PASS one text each way to the address chosen from the list, each in the other inbox once and "
                  "saved once; opening, Refresh list, selecting and status checks asked the workers for status "
                  "alone and changed no message ID")
            print(f"PASS Stop under a route refresh wrote the window's number for the spawned worker: {halted}; "
                  "the worker ended with exit code 0 and nothing was shown late")
            print("PASS a fresh session of that profile starts with listening off, an empty list and no route "
                  "report, keeps both messages, and the other window heard nothing new from it")
        finally:
            for ui in windows:
                shut(root, ui)
                assert ui.timer not in root.tk.call("after", "info")
            root.destroy()


def interrupted_worker(channel, approved_config, grant=None, build=None):
    """Exit after writing a frame header and one byte, leaving a forked job alive."""
    def start(*args):
        if not os.fork():
            time.sleep(10)
            os._exit(0)
        os.write(channel.fileno(), b"\0\0\0\x08{")
        os._exit(23)

    fake = SimpleNamespace(start=start, send=None, status=None, announce=None, shutdown=None)
    with patch.dict(sys.modules, messenger=fake):
        app.worker(channel, approved_config, grant, build)


def interrupted_reply():
    with patch.object(app, "worker", interrupted_worker):
        backend = app.Backend()
    try:
        backend.call("start", "/nowhere", "127.0.0.1", 1, "Local")
        assert backend.events.get(timeout=5)[0] == "exit"
        assert jobs(backend.proc.pid), "The forked job must still be alive when the broken reply is detected"
    finally:
        backend.end(1)
    print("PASS stand-in worker: partial IPC reply detected while a forked job is alive")


def recovery():
    """Real workers that end unexpectedly: Reticulum exits one during startup, and another ends abruptly while
    its forked stamp jobs run. Each leaves a safe state, and a normal session follows on the same profile."""
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as busy:
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        root = tk.Tk()
        root.withdraw()
        ui = app.Desktop(root)

        def configure(stamps=""):
            config = ui.profile / "reticulum"
            config.mkdir(parents=True, mode=0o700, exist_ok=True)
            (config / "config").write_text(
                "[reticulum]\nshare_instance = no\nenable_transport = no\n" + stamps +
                "[interfaces]\n[[Local]]\ntype = TCPServerInterface\nenabled = yes\n"
                f"listen_ip = 127.0.0.1\nlisten_port = {port}\n")
            ui.name.insert(0, "Local")
            ui.custom.set(True)
            ui.toggle_mode()

        def connect():
            ui.connect.invoke()
            worker = ui.backend.proc
            until(root, lambda: ui.address or not ui.backend, seconds=60)
            return worker

        try:
            ui.profile.mkdir(mode=0o700)
            configure()
            worker = connect()  # the port is taken, so Reticulum ends the worker before it answers
            assert not ui.address and worker.exitcode == 255, ui.hint["text"]
            assert ui.status["text"] == "Setup" and str(ui.connect["state"]) == "normal", ui.hint["text"]
            assert ui.hint["text"] == app.STARTUP_EXIT + " " + app.RADIO_UNKNOWN
            busy.close()
            # Stamp work at this cost outlasts the test, in jobs forked by the worker.
            configure("[stamps]\ndestination_cost = 40\ndestination_value = 40\n")
            worker = connect()
            assert ui.address, ui.hint["text"]
            before = named_semaphores()
            with patch.object(app.messagebox, "askokcancel", return_value=True):
                ui.share.invoke()
            until(root, lambda: not ui.pending)
            until(root, lambda: jobs(worker.pid), seconds=40)
            ui.body.insert("1.0", "Kept after the stop")
            os.kill(worker.pid, signal.SIGTERM)  # the worker alone. Reticulum then ends it with os._exit.
            with patch.object(app, "STOP_WAIT", 1):
                # The jobs can retain the profile lock even after the pipe closes.
                until(root, lambda: not ui.backend, seconds=20)
            hint = ui.hint["text"]
            assert ui.status["text"] == "Stopped" and not jobs(worker.pid), hint
            # Nothing of the jobs is left for this window to hold until it exits.
            assert not named_semaphores() - before, sorted(named_semaphores() - before)
            assert hint.startswith("Messaging ended without confirming a clean stop. Recent history may not be saved. "
                                   "Reconnect or restart Messenger"), hint
            assert "Its text was kept in the message box" in hint and "standby" not in hint
            notice = ui.recovery_text.get("1.0", "end-1c")
            assert app.RADIO_UNKNOWN in notice and "standby" not in notice
            assert ui.body.get("1.0", "end-1c") == "Kept after the stop" and str(ui.body["state"]) == "normal"
            assert str(ui.send_button["state"]) == "disabled" and not ui.can_submit()
            with open(ui.profile / ".instance", "a+b") as handle:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # no job still holds the profile
            address = ui.address
            # Change the config after the GUI checks it, while the replacement worker starts.
            config = ui.profile / "reticulum" / "config"
            approved = config.read_bytes()
            backend = app.Backend

            def change_on_spawn(*args, **kwargs):
                config.write_bytes(approved + b"\n# changed after consent\n")
                return backend(*args, **kwargs)

            with patch.object(app.messagebox, "askyesno", return_value=True), \
                    patch.object(app, "Backend", side_effect=change_on_spawn):
                ui.again.invoke()
            until(root, lambda: not ui.backend or not ui.reconnecting)
            assert not ui.backend and "config" in ui.hint["text"] and ui.can_reconnect(), ui.hint["text"]
            assert ui.body.get("1.0", "end-1c") == "Kept after the stop" and ui.address == address
            config.write_bytes(approved)
            # Reconnect in the same window. A custom profile can bring a radio online, so it asks first. Declining
            # starts nothing. Accepting brings the same identity back, with the draft unsent and nothing announced.
            for agreed in (False, True):
                with patch.object(app.messagebox, "askyesno", return_value=agreed) as ask:
                    ui.again.invoke()
                    assert ask.call_args.kwargs["default"] == "no" and "is unchanged" in ask.call_args.args[1]
                assert bool(ui.backend) == agreed
            until(root, lambda: ui.status["text"].startswith("Interface") or not ui.backend, seconds=60)
            assert ui.backend and ui.address == address and not ui.recovery.winfo_manager(), ui.hint["text"]
            assert not ui.announced and "stamp" not in ui.status["text"] and not jobs(ui.backend.proc.pid)
            assert ui.body.get("1.0", "end-1c") == "Kept after the stop" and not ui.pending
            ui.close()
            assert "draft" in ui.prompt_text["text"]
            ui.prompt_close.invoke()
            until(root, lambda: ui.closed)
            # A normal session on the same profile.
            root = tk.Tk()
            root.withdraw()
            ui = app.Desktop(root)
            ui.name.insert(0, "Local")
            ui.custom.set(True)
            ui.toggle_mode()
            connect()
            assert ui.address == address, ui.hint["text"]
            until(root, lambda: ui.status["text"].startswith("Interface"))
        finally:
            # Earlier groups have already exited and their numbers could have been reused.
            active = ui.backend
            try:
                shut(root, ui)
            finally:
                if active:
                    active.end(1)
        print("PASS unexpected exit during startup returns to Setup, an abrupt exit with live stamp jobs is "
              "detected and reaped with nothing of its jobs left, Reconnect asks before using a custom profile, and a "
              "normal session follows")


class StandIn:
    """Records calls in place of the engine. No process and no network."""

    def __init__(self, approved_config=None):
        self.calls, self.events, self.alive = [], queue.Queue(), True
        self.proc = SimpleNamespace(pid=4242, is_alive=lambda: self.alive)
        self.grant, self.pages = SimpleNamespace(value=0), []  # the page number a worker would read, and pages

    def call(self, op, *args):
        self.calls.append(op)
        if op == "mailbox":
            self.pages.append(args)

    def running(self):
        return self.alive

    def end(self, step):
        pass


def draft_owner():
    """An earlier poll can introduce a new peer while Send has locked the conversation list."""
    peer, other = "de" * 16, "ab" * 16
    rows = [dict(id=f"{i:064x}", peer=p, text="Hello", outgoing=False, state="received", timestamp=1767225600)
            for i, p in enumerate((peer, other))]
    with tempfile.TemporaryDirectory() as tmp, patch.object(app, "Backend", StandIn):
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        for result in ("send", "exit"):
            root = tk.Tk()
            ui = app.Desktop(root)
            try:
                ui.name.insert(0, "Local")
                ui.host.insert(0, "127.0.0.1")
                ui.connect.invoke()
                ui.receive("start", dict(ok=True, connected=True, address="01" * 16, messages=rows[:1]))
                ui.to_address.set(peer)
                ui.body.insert("1.0", "Original reply")
                root.update()
                ui.send_button.invoke()
                ui.receive("status", dict(ok=True, connected=True, messages=rows))
                assert str(ui.recent["state"]) == "disabled"
                ui.receive(result, dict(ok=False, error="Interrupted"))
                assert ui.body.get("1.0", "end-1c") == "Original reply" and ui.recipient.get() == peer
                ui.body.delete("1.0", "end")
                root.update()
                if result == "exit":
                    ui.body.insert("1.0", "A different draft")
                    root.update()
                    ui.backend.alive = False
                    ui.reap()
                    assert not ui.uncertain and "earlier message" in ui.hint["text"]
                    assert ui.body.get("1.0", "end-1c") == "A different draft"
                    ui.body.delete("1.0", "end")
                    root.update()
                # Choose the row as displayed, before the next successful status update.
                first = ui.recent.get(0)
                ui.recent.selection_clear(0, "end")
                ui.recent.selection_set(0)
                ui.recent.event_generate("<<ListboxSelect>>")
                assert other[:7] in first and ui.recipient.get() == other and ui.recent.size() == 2
            finally:
                root.after_cancel(ui.timer)
                root.destroy()
    print("PASS stand-in engine with Tk: Recent and recipient agree after a failed send or lost worker, "
          "and clearing the interrupted reply releases the next draft")


def reading_position():
    """A shown Tk window with a stand-in engine. Someone reading older messages keeps the same message at the top
    while rows arrive and change, under the recovery notice, through resizing and after Reconnect. Someone at the
    newest message keeps following. Another recipient or another address starts at its own newest message."""
    me, second, peer, other, third = "01" * 16, "02" * 16, "de" * 16, "ab" * 16, "c3" * 16
    ids = iter(range(1, 1000))

    def row(to, text, outgoing=False, state="received"):
        return dict(id=f"{next(ids):064x}", peer=to, text=text, outgoing=outgoing, state=state, timestamp=1767225600)

    class Engine(StandIn):
        def call(self, op, *args):
            super().call(op)
            self.last = (op, *args)

    with tempfile.TemporaryDirectory() as tmp, patch.object(app, "Backend", Engine):
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        root = tk.Tk()
        ui = app.Desktop(root)
        view = ui.transcript

        def place():
            """What a reader sees first: whether the top line is a heading, the text of that message, and how
            far the top edge cuts the line. A heading is not compared, because its state can change."""
            heading = int(bool({"me", "peer"} & set(view.tag_names("@0,0"))))
            text = view.get(f"@0,0 +{heading} lines linestart", f"@0,0 +{heading} lines lineend")
            return heading, text, view.dlineinfo("@0,0")[1]

        def seen():
            return view.get("@0,0", f"@0,{view.winfo_height()}")

        def settle(seconds=0.5):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                root.update()
                time.sleep(0.03)

        def update():
            ui.receive("status", dict(ok=True, connected=True, messages=[dict(r) for r in rows]))
            root.update()

        def older():
            for _ in range(8):  # the mouse wheel, 50 pixels a notch
                view.event_generate("<Button-4>", x=40, y=20)
            until(root, lambda: not ui.following)

        def lose():
            engine = ui.backend
            engine.alive = False
            with patch.multiple(app, STOP_WAIT=0.2, EXIT_WAIT=0.2, SIGNAL_WAIT=0.2):
                engine.events.put(("exit", dict(error="Messaging stopped.")))
                until(root, lambda: not ui.backend and str(ui.again["state"]) == "normal")

        def dots():
            return [name for name in ui.recent.get(0, "end") if name.startswith("•")]

        try:
            root.geometry("760x540")
            ui.name.insert(0, "Local")
            ui.host.insert(0, "127.0.0.1")
            ui.connect.invoke()
            rows = [row(peer, f"Synthetic message {n:02d}", bool(n % 2), "queued" if n % 2 else "received")
                    for n in range(1, 31)]
            rows += [row(other, f"Other message {n:02d}") for n in range(1, 21)] + [row(third, "Third message")]
            ui.receive("start", dict(ok=True, connected=True, address=me, messages=rows))
            ui.to_address.set(peer)
            until(root, lambda: "Synthetic message 30" in seen())
            # At the newest message the view follows a new row, and nothing offers to return.
            rows.append(row(peer, "Synthetic message 31"))
            update()
            assert "Synthetic message 31" in seen() and ui.following and not ui.reveal.winfo_ismapped()
            # Reading older messages. A new row, receipts above and below, and a selection being made.
            older()
            reading = place()
            view.tag_add("sel", "@0,0 linestart", "@0,0 +1 lines lineend")
            chosen = view.get("sel.first", "sel.last")
            rows.append(row(peer, "Synthetic message 32"))
            update()
            assert place() == reading and "Synthetic message 32" not in seen()
            assert ui.reveal.winfo_ismapped() and ui.reveal["text"].endswith("· 1")
            assert view.get("sel.first", "sel.last") == chosen
            assert rows[0]["outgoing"] and rows[28]["outgoing"]  # the first message, and one below the reader
            rows[0], rows[28] = dict(rows[0], state="delivered"), dict(rows[28], state="failed")
            update()
            assert place() == reading and ui.reveal["text"].endswith("· 1")
            assert "unconfirmed" in view.get("1.0", "2.0") and "failed" in view.get("@0,0", "end")
            # History cannot be saved. A receipt held only in memory is shown, marked, above the reader, who stays
            # in place, and so does that message once it is saved.
            rows[2] = dict(rows[2], state="delivered")
            ui.receive("status", dict(ok=False, error="Cannot save history. Check free space and profile "
                                      "permissions.", history="unsaved", messages=[dict(r) for r in rows]))
            root.update()
            assert place() == reading and view.get("1.0", "end").count("Save not confirmed") == 1
            update()
            assert place() == reading and "Save not confirmed" not in view.get("1.0", "end")
            # The engine is lost. The recovery notice takes room, and so does a window of another size.
            lose()
            settle()
            assert ui.recovery.winfo_ismapped() and place() == reading
            for size in ("1100x720", "760x540"):
                root.geometry(size)
                until(root, lambda: root.winfo_geometry().startswith(size))
                settle()
                assert place() == reading, size
            # Reconnect to the same address and conversation, with one more row saved by the stopped engine.
            ui.again.invoke()
            rows.append(row(peer, "Saved by the stopped engine", True, "unconfirmed"))
            ui.backend.events.put(("start", dict(ok=True, connected=True, address=me, messages=rows)))
            until(root, lambda: not ui.recovery.winfo_ismapped())
            settle()
            assert place() == reading and ui.reveal["text"].endswith("· 2") and ui.reveal.winfo_ismapped()
            # The keyboard shows what arrived: Tab goes from Send past the scrollbar to the offer.
            ui.send_button.focus_force()
            for _ in range(2):
                root.update()
                root.focus_get().event_generate("<Tab>")
            root.update()
            assert root.focus_get() is ui.reveal
            ui.reveal.event_generate("<KeyPress-space>")
            ui.reveal.event_generate("<KeyRelease-space>")
            until(root, lambda: not ui.reveal.winfo_ismapped())
            assert "Saved by the stopped engine" in seen() and ui.following and root.focus_get() is ui.body
            # A newest message longer than the view is followed from its heading, which carries its state.
            rows.append(row(peer, "Synthetic long message. " * 40))
            update()
            assert view.dlineinfo(view.tag_prevrange("peer", "end")[0]) and view.yview()[1] < 1
            until(root, lambda: ui.following)
            rows.append(row(peer, "Synthetic message after the long one"))
            update()
            assert "Synthetic message after the long one" in seen() and ui.following
            # A draft is written and emptied. Then the mouse chooses another conversation while older messages
            # are read. It opens the displayed row at its own newest message and offers nothing. Old text is
            # never sent: an empty box sends nothing, and new text goes to the peer shown.
            ui.body.insert("1.0", "Text for the first peer")
            older()
            rows.append(row(peer, "Synthetic message 33"))
            update()
            assert ui.reveal.winfo_ismapped()
            ui.body.delete("1.0", "end")
            root.update()
            index = [n for n, name in enumerate(ui.recent.get(0, "end")) if other[:7] in name][0]
            x, y = ui.recent.bbox(index)[:2]
            for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                ui.recent.event_generate(event, x=x + 5, y=y + 5)
            root.update()
            assert ui.recipient.get() == other and "Other message 20" in seen() and "Synthetic" not in seen()
            assert ui.following and not ui.reveal.winfo_ismapped() and ui.recent.curselection() == (index,)
            ui.body.focus_force()
            root.update()
            ui.body.event_generate("<Control-Return>")
            root.update()
            assert "send" not in ui.backend.calls
            older()
            ui.body.insert("1.0", "Text for the second peer")
            ui.body.event_generate("<Control-Return>")
            root.update()
            assert ui.backend.last == ("send", other, "Text for the second peer") and not ui.following
            ui.receive("send", dict(ok=True, connected=True, messages=[dict(r) for r in rows]))
            assert ui.following and "Other message 20" in seen()  # a message that was sent returns to the newest
            ui.to_address.set(peer)
            until(root, lambda: "Synthetic message 33" in seen())
            assert ui.following and not ui.reveal.winfo_ismapped()
            # The profile reports another address, with the same rows from the same history file. The
            # conversation starts at its newest message, with no offer and no dot from the first address.
            older()
            rows.append(row(peer, "Synthetic message 34"))
            rows.insert(0, row(peer, "Delayed message for the first address"))
            update()
            assert dots() and ui.reveal.winfo_ismapped()
            lose()
            ui.again.invoke()
            same = [dict(r, state="unconfirmed" if r["state"] == "queued" else r["state"]) for r in rows]
            assert same == ui.messages  # what a restarted engine reports is what the window already shows
            ui.backend.events.put(("start", dict(ok=True, connected=True, address=second, messages=same)))
            until(root, lambda: ui.address == second)
            settle()
            assert "Synthetic message 34" in seen() and ui.following and not ui.reveal.winfo_ismapped()
            assert not dots() and not ui.unread
        finally:
            root.after_cancel(ui.timer)  # a stand-in has nothing to stop
            root.destroy()
    print("PASS stand-in engine in a shown 760x540 Tk window: a reader of older messages keeps the same message "
          "and selection through new rows, receipts, the recovery notice, resizing and Reconnect, Tab and Space "
          "show what arrived, and another recipient or address starts at its own newest message")


def selection_and_unseen():
    """A shown Tk window with a stand-in engine. Text selected for copying stays selected only while it is the
    same text of the same messages: never with a message that arrived between its ends, a changed state or a
    look-alike. A message that arrives out of view is offered without moving the view, also when a send is
    rejected. The offer covers no message. A conversation left with it unseen gets a dot and offers it again."""
    me, peer, other = "01" * 16, "de" * 16, "ab" * 16
    ids = iter(range(1, 1000))

    def row(to, text, outgoing=False, state="received"):
        return dict(id=f"{next(ids):064x}", peer=to, text=text, outgoing=outgoing, state=state, timestamp=1767225600)

    with tempfile.TemporaryDirectory() as tmp, patch.object(app, "Backend", StandIn):
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        root = tk.Tk()
        ui = app.Desktop(root)
        view = ui.transcript

        def update():
            ui.receive("status", dict(ok=True, connected=True, messages=[dict(r) for r in rows]))
            root.update()

        def at(text):
            return next(n for n, found in enumerate(rows) if found["text"] == text)

        def top():  # the text of the message at the top edge, where in it the view begins, and how far it is cut
            heading = int(bool({"me", "peer"} & set(view.tag_names("@0,0"))))
            return (view.get(f"@0,0 +{heading} lines linestart", f"@0,0 +{heading} lines lineend"),
                    view.index("@0,0").split(".")[1], view.dlineinfo("@0,0")[1])

        def seen():
            return view.get("@0,0", f"@0,{view.winfo_height()}")

        def choose(first, last):  # from inside the text of one message into the text of another
            view.tag_remove("sel", "1.0", "end")
            view.tag_add("sel", view.search(first, "1.0") + " +10 chars", view.search(last, "1.0") + " +20 chars")
            return view.get("sel.first", "sel.last")

        def copied():
            root.clipboard_clear()
            root.clipboard_append("nothing")
            view.event_generate("<<Copy>>")
            root.update()
            return root.clipboard_get()

        def twin():  # the second of two messages with the same words
            return view.search("Synthetic twin", view.search("Synthetic twin", "1.0") + " lineend")

        def pointer(event, chars, index=None):  # the mouse over a character, of the second twin unless told
            x, y, _, height = view.bbox(f"{index or twin()} +{chars} chars")
            view.event_generate(event, x=x, y=y + height // 2)
            root.update()

        def dots():  # how the conversations with a dot begin
            return [name[2:9] for name in ui.recent.get(0, "end") if name.startswith("•")]

        try:
            root.geometry("760x540")
            ui.name.insert(0, "Local")
            ui.host.insert(0, "127.0.0.1")
            ui.connect.invoke()
            rows = [row(peer, f"Synthetic message {n:02d}", bool(n % 2), "queued" if n % 2 else "received")
                    for n in range(1, 31)] + [row(other, "Other message")]
            ui.receive("start", dict(ok=True, connected=True, address=me, messages=rows))
            ui.to_address.set(other)  # opened once, so that it has no dot of its own
            root.update()
            ui.to_address.set(peer)
            until(root, lambda: "Synthetic message 30" in seen())
            # Selected from message 28 into 30, through the heading of 29. Changes outside it leave it selected.
            chosen = choose("Synthetic message 28", "Synthetic message 30")
            rows[0] = dict(rows[0], state="delivered")
            rows.append(row(peer, "Synthetic message 31"))
            update()
            assert "Synthetic message 29" in chosen and "    Queued · awaiting confirmation\n" in chosen and copied() == chosen
            # A delayed message arrives between the chosen ones. Nothing stays selected, so nothing else is copied.
            rows.insert(at("Synthetic message 29"), row(peer, "Delayed message between"))
            update()
            assert not view.tag_ranges("sel") and copied() == "nothing"
            # The state in a selected heading changes.
            choose("Synthetic message 28", "Synthetic message 30")
            rows[at("Synthetic message 29")] = dict(rows[at("Synthetic message 29")], state="delivered")
            update()
            assert not view.tag_ranges("sel") and copied() == "nothing"
            # A look-alike replaces a message inside the selection: the same words in the same place, another id.
            chosen = choose("Synthetic message 28", "Synthetic message 30")
            ends = [str(index) for index in view.tag_ranges("sel")]
            rows[at("Synthetic message 29")] = dict(rows[at("Synthetic message 29")], id=row(peer, "")["id"])
            update()
            assert view.get(*ends) == chosen and not view.tag_ranges("sel")
            # Of two messages with the same words, the one that was selected stays selected when a row arrives above.
            rows += [row(peer, "Synthetic twin", True, "queued"), row(peer, "Synthetic twin", True, "queued")]
            update()
            view.tag_add("sel", twin(), twin() + " lineend")
            rows.insert(0, row(peer, "Delayed message above"))
            update()
            assert view.index("sel.first") == twin() and copied() == "Synthetic twin"
            # A drag in progress goes on from where it began when a row arrives above. When a state it holds
            # changes it starts again at the pointer, and never reaches back to the first message.
            pointer("<ButtonPress-1>", 4)
            rows[0] = dict(rows[0], text="Delayed message above, changed before the pointer moved")
            update()
            pointer("<B1-Motion>", 9)
            assert copied() == "Synthetic twin"[4:9]
            rows.insert(0, row(peer, "Delayed message above, again"))
            update()
            pointer("<B1-Motion>", 12)
            assert copied() == "Synthetic twin"[4:12]
            pointer("<B1-Motion>", 4, view.search("Synthetic twin", "1.0"))  # back into the first twin
            assert "    Queued · awaiting confirmation\n" in view.get("sel.first", "sel.last")
            rows[-1] = dict(rows[-1], state="delivered")
            update()
            assert not view.tag_ranges("sel")
            for chars in (7, 11):
                pointer("<B1-Motion>", chars)
            pointer("<ButtonRelease-1>", 11)
            assert copied() == "Synthetic twin"[7:11]
            # Everything that arrived is read. Then a delayed message arrives above the newest ones. The view
            # stays, and the offer lies beside the recipient heading: over no message and inside the window.
            for _ in range(9):
                ui.reveal.invoke()
                root.update()
            assert not ui.reveal.winfo_ismapped()
            view.yview_moveto(1)
            until(root, lambda: ui.following)
            newest = top()
            rows.insert(3, row(peer, "Delayed message far above"))
            update()
            assert top() == newest and ui.following and "Delayed" not in seen()
            assert ui.reveal.winfo_ismapped() and ui.reveal["text"].endswith("· 1")
            assert ui.reveal.winfo_rooty() + ui.reveal.winfo_height() <= ui.recipient.winfo_rooty()
            assert ui.heading.winfo_rootx() + ui.heading.winfo_reqwidth() <= ui.reveal.winfo_rootx()
            assert ui.reveal.winfo_rootx() + ui.reveal.winfo_width() <= root.winfo_rootx() + root.winfo_width()
            # The keyboard reaches it from Send, and Space shows the message that arrived.
            ui.send_button.focus_force()
            for _ in range(2):
                root.update()
                root.focus_get().event_generate("<Tab>")
            root.update()
            assert root.focus_get() is ui.reveal
            ui.reveal.event_generate("<KeyPress-space>")
            ui.reveal.event_generate("<KeyRelease-space>")
            until(root, lambda: not ui.reveal.winfo_ismapped())
            assert top()[0] == "Delayed message far above" and root.focus_get() is ui.body
            # Reading there. One message arrives above and one below, and a send is rejected. Nothing moves, both
            # stay offered, and the draft, the recipient and the row chosen in Conversations are the same.
            reading = top()
            rows.insert(0, row(peer, "Delayed message at the start"))
            rows.append(row(peer, "Synthetic message at the end"))
            update()
            ui.body.insert("1.0", "Synthetic draft")
            ui.body.event_generate("<Control-Return>")
            root.update()
            assert ui.backend.calls[-1] == "send"
            ui.receive("send", dict(ok=False, error="Path requested."))
            root.update()
            assert top() == reading and ui.reveal.winfo_ismapped() and ui.reveal["text"].endswith("· 2")
            assert ui.body.get("1.0", "end-1c") == "Synthetic draft" and ui.recipient.get() == peer
            assert [ui.contacts[n] for n in ui.recent.curselection()] == [peer]
            # The arrow keys in the conversation move from where the mouse clicked, not from the first message.
            for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                view.event_generate(event, x=40, y=40)
            view.focus_force()
            rows[at("Synthetic message 03")] = dict(rows[at("Synthetic message 03")], state="sent")
            update()
            assert ui.reveal["text"].endswith("· 2")
            view.event_generate("<Down>")
            root.update()
            assert top() == reading
            # The offer shows the message above first, then the one at the end.
            ui.reveal.invoke()
            root.update()
            assert top()[0] == "Delayed message at the start" and ui.reveal["text"].endswith("· 1")
            assert ui.reveal.winfo_ismapped()
            ui.reveal.invoke()
            root.update()
            assert "Synthetic message at the end" in seen() and ui.following and not ui.reveal.winfo_ismapped()
            # A delayed message that arrives among the newest ones is in view, and so is the newest message.
            rows.insert(len(rows) - 1, row(peer, "Delayed message in view"))
            update()
            assert "Delayed message in view\n" in seen() and "Synthetic message at the end" in seen()
            assert ui.following and not ui.reveal.winfo_ismapped()
            # Someone reading the end of a newest message that is longer than the view is not moved either.
            ui.body.delete("1.0", "end")
            rows.append(row(peer, "Synthetic long message. " * 40))
            update()
            view.yview_moveto(1)
            until(root, lambda: ui.following and not view.dlineinfo(f"{max(ui.heads)}.0"))
            end = top()
            rows.insert(0, row(peer, "Delayed message that is never seen"))
            update()
            assert top() == end and ui.following and ui.reveal["text"].endswith("· 1") and not dots()
            # A conversation that is left with it unseen gets its dot. Back there, it is still offered, also
            # after the reader's own message: that one alone marks no conversation.
            ui.to_address.set(other)
            root.update()
            assert dots() == [peer[:7]] and not ui.reveal.winfo_ismapped()
            ui.to_address.set(peer)
            root.update()
            assert not dots() and ui.reveal.winfo_ismapped() and ui.reveal["text"].endswith("· 1") and ui.following
            ui.reveal.invoke()
            rows.insert(0, row(peer, "Saved by a stopped engine", True, "unconfirmed"))
            update()
            assert ui.reveal["text"].endswith("· 1") and "Saved by a stopped engine" not in seen()
            ui.to_address.set(other)
            root.update()
            assert not dots()
            # Another conversation can remain open across many rotations of
            # the 200-row history. Discard markers for evicted rows and peers.
            rows.append(row(peer, "Newer unread message"))
            update()
            assert peer in ui.unread and rows[0]["id"] in ui.unseen
            rows[:] = [row(other, f"Replacement {n}") for n in range(200)]
            update()
            assert peer not in ui.unread and ui.unseen <= {m["id"] for m in rows}
        finally:
            root.after_cancel(ui.timer)  # a stand-in has nothing to stop
            root.destroy()
    print("PASS stand-in engine in a shown 760x540 Tk window: a selection never takes in a message that arrives "
          "between its ends, a changed state or a look-alike, a message that arrives out of view is offered "
          "beside the recipient heading without moving the view, a rejected send keeps the place, the offer, "
          "the draft and the recipient, and a conversation left with it unseen gets a dot and offers it again")


def small_window():
    """A shown Tk window at the smallest size, with a stand-in engine and synthetic rows. The longest recovery
    notice leaves the newest message, its state and every control in view, by keyboard and by mouse."""
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        root = tk.Tk()
        ui = app.Desktop(root)
        peer = "de" * 16

        def whole(widget):
            x, y = widget.winfo_rootx() - root.winfo_rootx(), widget.winfo_rooty() - root.winfo_rooty()
            return (widget.winfo_viewable() and x >= 0 and y >= 0 and widget.winfo_height() > 4
                    and x + widget.winfo_width() <= root.winfo_width()
                    and y + widget.winfo_height() <= root.winfo_height())

        def readable():
            """The newest message: its heading with the state and its text, wholly inside the conversation."""
            view = ui.transcript
            boxes = [view.dlineinfo(index) for index in (view.tag_prevrange("me", "end")[0], "end-2c")]
            floor = view.winfo_height() - int(str(view["pady"]))
            controls = [ui.recipient, ui.transcript, ui.body, ui.send_button, ui.hint]
            return (all(box and box[1] >= 0 and box[1] + box[3] <= floor for box in boxes)
                    and all(map(whole, controls + [ui.again] * bool(ui.again.winfo_manager()))))

        def press(widget, *events):
            widget.focus_force()
            root.update()
            for event in events:
                widget.event_generate(event, x=5, y=5)
            root.update()

        try:
            root.geometry("760x540")
            local_profile(ui.profile)
            ui.name.insert(0, "Local")
            ui.custom.set(True)
            ui.toggle_mode()
            with patch.object(app, "Backend", StandIn):
                with asked():  # Direct asks before it starts
                    ui.connect.invoke()
                engine = ui.backend
                rows = [dict(id=f"{i:064x}", peer=peer, text=f"Synthetic message {i}", outgoing=bool(i % 2),
                             state="queued" if i == 5 else "received", timestamp=1767225600) for i in range(6)]
                engine.events.put(("start", dict(ok=True, connected=True, address="01" * 16, messages=rows)))
                until(root, lambda: ui.address)
                ui.to_address.set(peer)
                ui.body.insert("1.0", "Synthetic draft")
                press(ui.body, "<Control-Return>")
                assert ui.pending == "send" and engine.calls.count("send") == 1
                # The engine is lost with that send in flight, and its processes never end.
                with patch.multiple(app, STOP_WAIT=0.2, EXIT_WAIT=0.2, SIGNAL_WAIT=0.2):
                    engine.events.put(("exit", dict(error="Messaging stopped.")))
                    until(root, lambda: not ui.backend)
                assert ui.lingering and str(ui.again["state"]) == "disabled" and ui.again.winfo_manager()
                until(root, lambda: ui.recovery_scroll.winfo_manager() and readable())
                assert ui.tight and not ui.keys.winfo_manager() and int(ui.body["height"]) == 2
                ui.show_recovery()  # a later refresh keeps Reconnect outside the scrollbar and its text
                root.update()
                assert ui.again.winfo_rootx() > ui.recovery_scroll.winfo_rootx() > ui.recovery_text.winfo_rootx()
                notice = ui.recovery_text.get("1.0", "end-1c")
                assert app.SEND_UNKNOWN in notice and app.RADIO_UNKNOWN in notice and "4242" in notice
                assert "Synthetic message 5" in ui.transcript.get("@0,0", f"@0,{ui.transcript.winfo_height()}")
                assert ui.body.get("1.0", "end-1c") == "Synthetic draft" and ui.recipient.get() == peer
                # The rest of the notice is one Page Down away, and it can be copied.
                press(ui.recovery_text, "<Next>", "<<SelectAll>>", "<<Copy>>")
                assert ui.recovery_text.yview()[1] == 1.0 and root.clipboard_get().strip() == notice
                # A larger window shows all of it. The smallest one again keeps the conversation.
                root.geometry("1100x720")
                until(root, lambda: not ui.recovery_scroll.winfo_manager() and readable())
                assert not ui.tight and whole(ui.keys) and int(ui.body["height"]) == 3
                assert int(ui.recovery_text["height"]) == ui.recovery_text.tk.call(
                    ui.recovery_text, "count", "-displaylines", "1.0", "end")
                root.geometry("760x540")
                until(root, lambda: ui.recovery_scroll.winfo_manager() and readable() and ui.tight)
                # Tab reaches every control from the message box, and Reconnect waits for the old processes.
                ui.body.focus_force()
                reached = []
                for _ in range(12):
                    root.update()
                    reached.append(root.focus_get())
                    reached[-1].event_generate("<Tab>")
                assert {ui.send_button, ui.again, ui.recovery_text, ui.recipient} <= set(reached)
                press(ui.again, "<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>")
                assert not ui.backend
                engine.alive = False
                until(root, lambda: str(ui.again["state"]) == "normal" and readable())
                # The mouse chooses Reconnect and the question is declined. The keyboard then accepts it.
                for events, agreed in ((("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"), False),
                                       (("<KeyPress-space>", "<KeyRelease-space>"), True)):
                    with asked(agreed) as ask:
                        press(ui.again, *events)
                        until(root, lambda: ask.called)
                    assert ask.call_args.kwargs.get("default", "no") == "no" and bool(ui.backend) == agreed
                assert ui.backend.calls == ["start"] and engine.calls.count("send") == 1
                assert ui.body.get("1.0", "end-1c") == "Synthetic draft"
                # Reading older messages is not interrupted by a row that changes. The normal layout returns
                # with the end of the notice, when the message box is emptied.
                ui.backend.events.put(("start", dict(ok=True, connected=True, address="01" * 16, messages=rows)))
                until(root, lambda: not ui.again.winfo_manager() and ui.recovery.winfo_manager() and readable())
                ui.transcript.yview_moveto(0)
                rows[0] = dict(rows[0], text="Synthetic message 0, changed")
                ui.snapshot(dict(connected=True, messages=rows))
                root.update()
                assert ui.transcript.yview()[0] == 0 and not readable()
                ui.body.delete("1.0", "end")
                until(root, lambda: not ui.recovery.winfo_manager() and not ui.tight and whole(ui.keys))
        finally:
            root.after_cancel(ui.timer)  # a stand-in has nothing to stop
            root.destroy()
    print("PASS stand-in engine in a shown 760x540 Tk window: the longest recovery notice scrolls, the newest "
          "message with its state, recipient, draft, Send and Reconnect stay in view through resizing, and "
          "Ctrl+Enter, Tab, Page Down, copy, Space and the mouse work")


def saved_history():
    """A shown Tk window at the smallest size and no engine. Saved messages reads temporary profile files with
    the engine's own reader: missing, empty, full, over the limit, corrupt, locked, without its key and with
    open permissions. Viewing creates and changes nothing, offers nothing to send, and returns to the form as
    it was left. The keyboard goes from the form through the snapshot and back."""
    peer, other = "de" * 16, "ab" * 16

    def fingerprint(folder):
        """Every file and folder below: content digest, modification time and mode."""
        found = {}
        for path in [folder, *sorted(folder.rglob("*"))]:
            info = path.lstat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
            found[str(path.relative_to(folder))] = digest, info.st_mtime_ns, info.st_mode
        return found

    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp) / "data"  # apart from the home folder, where Tk's font cache may write
        data.mkdir(mode=0o700)
        os.environ["HOME"], os.environ["XDG_DATA_HOME"] = tmp, str(data)
        root = tk.Tk()
        ui = app.Desktop(root)
        profile, view = ui.profile, ui.history

        def form():
            return ui.name.get(), ui.host.get(), ui.port.get(), ui.custom.get()

        def key(name):
            root.focus_get().event_generate(f"<KeyPress-{name}>")
            root.focus_get().event_generate(f"<KeyRelease-{name}>")
            root.update()

        def store(count, raw=None, identity=True):
            """A profile as the engine leaves it: lock file, key and history. The newest row is still queued."""
            rows = [dict(id=f"{n:064x}", peer=peer if n % 3 else other, outgoing=bool(n % 2) or n == count,
                         timestamp=1767225600 + 60 * n, text="é" * 1024 if n == 7 else f"Synthetic saved message {n}",
                         state="queued" if n == count else "received" if not n % 2 else "failed" if n % 10 == 5
                         else "delivered") for n in range(1, count + 1)]
            profile.mkdir(mode=0o700, exist_ok=True)
            (profile / ".instance").touch()
            (profile / "identity").unlink(missing_ok=True)
            if identity:
                (profile / "identity").write_bytes(bytes(64))
            (profile / "history.json").write_bytes(raw if raw is not None else json.dumps(
                dict(version=1, rows=rows, seen=[r["id"] for r in rows])).encode())

        def read(choose=None):
            """Choose Saved messages and wait for its answer. Nothing below the data folder may change, and no
            process, Reticulum or LXMF may be started for it."""
            before, shown = fingerprint(data), ui.hint["text"]
            (choose or ui.saved_button.invoke)()
            until(root, lambda: ui.offline == "viewing" or ui.hint["text"] not in (shown, "Reading saved messages…"))
            root.update()
            assert fingerprint(data) == before, "viewing changed the profile"
            assert ui.backend is None and not app.mp.active_children() and not {"RNS", "LXMF"} & set(sys.modules)
            return view.get("1.0", "end-1c")

        def refused(reason):
            """The reason at the form, which is as it was left. No snapshot, and nothing of an earlier one."""
            ui.note()
            assert read() == "" and ui.offline == "" and ui.landing.winfo_viewable() and not ui.saved.winfo_viewable()
            assert reason in ui.hint["text"] and tmp not in ui.hint["text"], ui.hint["text"]
            assert form() == entered and ui.status["text"] == "Setup"
            assert str(ui.connect["state"]) == str(ui.saved_button["state"]) == "normal"

        def back():
            before = fingerprint(data)
            ui.back.invoke()
            root.update()
            assert ui.landing.winfo_viewable() and not ui.saved.winfo_viewable() and ui.status["text"] == "Setup"
            assert form() == entered and view.get("1.0", "end-1c") == "" and fingerprint(data) == before
            assert root.focus_get() is ui.saved_button and not ui.hint["text"]

        def snapshot(count):
            assert ui.offline == "viewing" and ui.saved.winfo_viewable(), ui.hint["text"]
            assert ui.status["text"] == "Offline snapshot"
            line = ui.snapshot_line["text"]
            assert "snapshot" in line and "Read only" in line and f" {count} message" in line, line
            # Nothing to send, retry, announce or connect with while it is open.
            assert not any(w.winfo_viewable() for w in (ui.send_button, ui.body, ui.recipient, ui.share, ui.again,
                                                        ui.connect, ui.reveal))
            assert str(view["state"]) == "disabled" and root.focus_get() is ui.back

        try:
            root.geometry("760x540")
            ui.name.insert(0, "Synthetic Desk")
            ui.host.insert(0, "192.0.2.1")
            ui.port.delete(0, "end")
            ui.port.insert(0, "4343")
            ui.name.focus_force()
            root.update()
            entered = form()
            # No profile yet: an empty snapshot, and still no profile.
            assert "No saved messages yet" in read() and not profile.exists() and list(data.iterdir()) == []
            snapshot(0)
            back()
            profile.mkdir(mode=0o700)
            assert "No saved messages yet" in read() and list(profile.iterdir()) == []
            back()
            # A full profile, reached by keyboard: five times Tab from the display name, then Space.
            store(200)
            ui.name.focus_force()
            root.update()
            for _ in range(5):
                key("Tab")
            assert root.focus_get() is ui.saved_button
            text = read(lambda: key("space"))
            snapshot(200)
            assert len(view.tag_ranges("me")) + len(view.tag_ranges("peer")) == 400 and view.yview()[1] == 1
            assert text.startswith(f"To {peer}    ") and "\nSynthetic saved message 1\n" in text and "é" * 1024 in text
            # Saved as queued, and nothing is delivering it now.
            assert text.endswith("    Delivery unconfirmed\nSynthetic saved message 200\n") and "queued" not in text
            assert f"From {other}    " in text and "    Received\nSynthetic saved message 6\n" in text
            assert "    Delivery failed\nSynthetic saved message 5\n" in text
            assert "    LXMF acknowledged · inbox unconfirmed\nSynthetic saved message 199\n" in text
            view.tag_add("sel", "1.0", "2.end")  # it can be selected and copied
            view.event_generate("<<Copy>>")
            root.update()
            assert root.clipboard_get() == view.get("1.0", "2.end")
            key("Tab")  # the scrollbar, for the arrow and page keys
            assert root.focus_get().winfo_class() == "Scrollbar"
            key("Prior")
            assert view.yview()[1] < 1 and "Synthetic saved message 200" not in view.get("@0,0", f"@0,{view.winfo_height()}")
            key("Tab")
            assert root.focus_get() is ui.back
            before = fingerprint(data)
            key("space")  # Tk answers Space on a button a moment later
            until(root, lambda: ui.landing.winfo_viewable())
            assert root.focus_get() is ui.saved_button and form() == entered
            assert view.get("1.0", "end-1c") == "" and fingerprint(data) == before
            # More rows than a profile keeps, cut short, or another format: refused, with no row shown.
            store(201)
            refused("Cannot read history.")
            store(0, raw=b'{"version":1,"rows":[{"peer":"')
            refused("Cannot read history.")
            store(0, raw=b'{"version":2,"rows":[],"seen":[]}')
            refused("Cannot read history.")
            # Open elsewhere: the lock an engine holds on this profile. Free again once it is released.
            store(3)
            with open(profile / ".instance", "rb") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                refused("already open")
            assert read().count("Synthetic saved message") == 3
            snapshot(3)
            back()
            store(3, identity=False)
            refused("Restore the original profile")
            store(3)
            profile.chmod(0o755)
            refused("permissions")
            profile.chmod(0o700)
            # Never beside a worker. While one starts or ends, the control is off and does nothing.
            with patch.object(app, "Backend", StandIn):
                ui.connect.invoke()
                assert ui.backend and str(ui.saved_button["state"]) == "disabled"
                ui.read_history()
                assert ui.offline == ""
                ui.receive("start", dict(ok=False, error="Synthetic refusal."))
                ui.read_history()
                assert ui.offline == "" and ui.stopping
                ui.backend.alive = False
                until(root, lambda: ui.status["text"] == "Setup")
            # A slow disk: the window keeps answering, and Connect waits for the read.
            gate, calls, reader = threading.Event(), [], app.read_saved

            def slow(folder):
                calls.append(folder)
                gate.wait(20)
                return reader(folder)
            with patch.object(app, "read_saved", slow), patch.object(app, "Backend", StandIn):
                ui.saved_button.invoke()
                until(root, lambda: calls)
                ui.name.insert("end", "!")  # the form still takes input while the read is out
                root.update()
                assert ui.offline == "reading" and str(ui.connect["state"]) == "disabled"
                ui.start()
                ui.read_history()
                assert ui.backend is None and calls == [str(profile)]
                ui.name.delete(len(ui.name.get()) - 1)
                gate.set()
                until(root, lambda: ui.offline == "viewing")
            snapshot(3)
            back()
        finally:
            root.after_cancel(ui.timer)
            root.destroy()
    print("PASS no engine, real files in a shown 760x540 Tk window: Saved messages shows a missing, empty and full "
          "profile as a read-only snapshot with queued as unconfirmed, refuses one that is over the limit, "
          "corrupt, locked, without its key or open to others, changes no file, digest or time, never runs "
          "beside a worker, and Tab and Space lead from the form through the snapshot and back")


def larger_text():
    """Shown Tk windows with a stand-in engine, at normal size and with text half as large again. New messages
    never lies over the heading's words and stays whole, with Announce and Send. The status in the title bar keeps
    every word, beside the name where both fit and without it where not. When it goes away while it has
    the keyboard, the keyboard goes to the message box. The caption of the own address and the notice for a
    refused route keep every word. The own address can be selected and copied whole, and under a notice the
    conversation keeps room for a message with its heading."""
    me, peer = "01" * 16, "de" * 16
    for factor in (1.0, 1.5):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "Backend", StandIn):
            os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
            root = tk.Tk()
            normal = root.tk.call("tk", "scaling")
            root.tk.call("tk", "scaling", factor * 96 / 72)  # as a display with more pixels per inch reports it
            ui = app.Desktop(root)
            view = ui.transcript

            def whole(widget):  # mapped, inside the window, and no smaller than its words need
                x, y = widget.winfo_rootx() - root.winfo_rootx(), widget.winfo_rooty() - root.winfo_rooty()
                return (widget.winfo_viewable() and x >= 0 and y >= 0
                        and widget.winfo_width() >= widget.winfo_reqwidth()
                        and widget.winfo_height() >= widget.winfo_reqheight()
                        and x + widget.winfo_width() <= root.winfo_width()
                        and y + widget.winfo_height() <= root.winfo_height())

            def wheel(button, notches):
                for _ in range(notches):
                    view.event_generate(button, x=60, y=20)
                    root.update()

            def newest_in_view():  # the newest message's heading with its state, and the first line of its text
                boxes = [view.dlineinfo(f"{line}.0") for line in (max(ui.heads), max(ui.heads) + 1)]
                return all(box and box[1] >= 0 and box[1] + box[3] <= view.winfo_height() for box in boxes)

            def copied(action):  # what the action puts on the clipboard
                root.clipboard_clear()
                root.clipboard_append("nothing")
                action()
                until(root, lambda: root.clipboard_get() != "nothing")
                return root.clipboard_get()

            try:
                root.geometry("760x540")
                root.update()
                # The smallest window grows with the text, as far as the screen allows.
                wide = max(760, min(round(760 * factor), root.winfo_screenwidth() - 24))
                assert root.minsize()[0] == root.winfo_width() == wide, (root.minsize(), root.winfo_width())
                assert whole(ui.connect) and whole(ui.saved_button)
                assert ui.connect.winfo_rootx() + ui.connect.winfo_width() <= ui.saved_button.winfo_rootx()
                ui.saved_button.invoke()  # no profile: an empty snapshot
                until(root, lambda: ui.offline == "viewing")
                root.update()
                assert whole(ui.back) and whole(ui.snapshot_line)
                ui.back.invoke()
                ui.name.insert(0, "Local")
                ui.host.insert(0, "127.0.0.1")
                ui.connect.invoke()
                rows = [dict(id=f"{n:064x}", peer=peer, text=f"Synthetic message {n:02d}", outgoing=bool(n % 2),
                             state="delivered" if n % 2 else "received", timestamp=1767225600) for n in range(1, 31)]
                ui.receive("start", dict(ok=True, connected=True, address=me, messages=rows))
                ui.to_address.set(peer)
                root.update()
                # The status keeps every word in the title bar. Where larger text leaves no room beside the name,
                # the name gives way: the window's own title still shows it.
                for text in ("Waiting for interface  ·  Local stamp pending 12:34", "Interface online"):
                    ui.status.configure(text=text)
                    root.update()
                    assert whole(ui.status), (factor, text, ui.status.winfo_width(), ui.status.winfo_reqwidth())
                    assert not ui.brand.winfo_manager() or whole(ui.brand), (factor, text)
                    room = ui.head.winfo_width() - 2 * int(ui.head["padx"]) - ui.mark.winfo_reqwidth() - 24
                    assert ui.brand.winfo_manager() or ui.brand.winfo_reqwidth() + ui.status.winfo_reqwidth() > room
                assert ui.brand.winfo_manager() and root.title() == "RNode Messenger"
                # The caption keeps every word: on one line, or on two where larger text leaves the row too narrow.
                # The row is no taller for it, and the address beside it stays whole.
                assert ui.caption["text"] == "My LXMF address" and whole(ui.caption) and whole(ui.my_id)
                assert ui.my_id.get() == me and ui.toolbar.winfo_height() == ui.share.winfo_height()
                two_lines = ui.caption.winfo_reqheight() > ui.my_id.winfo_reqheight()
                assert two_lines == (factor > 1 and root.winfo_width() < 800), (factor, root.winfo_width())
                # All 32 digits of the own address are in view and can be taken whole. Tab reaches the address and
                # selects it, Ctrl+C copies it, a drag selects it, and Copy is the next Tab stop. It cannot be
                # edited, by keys, paste or cut.
                field = ui.my_id
                assert field.xview() == (0.0, 1.0) and len(me) == 32
                field.tk_focusPrev().focus_force()
                root.update()
                root.focus_get().event_generate("<Tab>")
                root.update()
                assert root.focus_get() is field and field.selection_get() == me
                assert copied(lambda: field.event_generate("<Control-c>")) == me
                field.selection_clear()
                assert not field.selection_present()
                for event, x in (("<Button-1>", 2), ("<B1-Motion>", field.winfo_width() + 60),
                                 ("<ButtonRelease-1>", field.winfo_width() + 60)):
                    field.event_generate(event, x=x, y=field.winfo_height() // 2)
                root.update()
                assert field.selection_get() == me
                root.clipboard_clear()
                root.clipboard_append("pasted text")
                for event in ("<Key-x>", "<BackSpace>", "<Delete>", "<<Paste>>", "<<Cut>>"):
                    field.event_generate(event)
                root.update()
                assert field.get() == ui.address == me and field.xview() == (0.0, 1.0)
                field.event_generate("<Tab>")
                root.update()
                assert root.focus_get() is ui.copy

                def space():
                    ui.copy.event_generate("<KeyPress-space>")
                    ui.copy.event_generate("<KeyRelease-space>")
                assert copied(space) == me and ui.hint["text"] == "LXMF address copied."
                ui.copy.event_generate("<Tab>")
                root.update()
                assert root.focus_get() is ui.share
                ui.body.focus_force()
                # A Send refused for a missing route, in the newer engine's synthetic words, while older messages
                # are being read. The notice under the recipient is whole, the keyboard stays in the message box
                # and the reader stays at the same line while the notice comes and changes.
                until(root, lambda: ui.following and newest_in_view())
                room = sum(view.dlineinfo(f"{max(ui.heads) + n}.0")[3] for n in (0, 1)) + 2 * int(str(view["pady"]))
                wheel("<Button-4>", 2)
                top = view.index("@0,0")
                assert not ui.following and top != "1.0"
                ui.body.insert("1.0", "Synthetic draft")
                ui.send_button.invoke()
                ui.receive("send", dict(ok=False, error="Path requested.", path_peer=peer, path_state="missing_path"))
                root.update()
                assert ui.guide["text"] == app.NO_ROUTE and whole(ui.guide) and root.focus_get() is ui.body
                assert ui.guide["fg"] == app.ERROR and view.index("@0,0") == top and not ui.hint["text"]
                ui.receive("status", dict(ok=True, connected=True, messages=rows, path_peer=peer, path_state="known"))
                root.update()
                assert ui.guide["text"] == app.ROUTE_KNOWN and whole(ui.guide) and view.index("@0,0") == top
                # Every notice leaves the conversation room for a message with its heading, in the smallest window
                # with larger text as well. The message box and Send stay whole, and the draft stays in view.
                until(root, lambda: view.winfo_height() >= room)
                for state in ("known", *app.ROUTE_NOTICES):
                    ui.receive("status", dict(ok=True, connected=True, messages=rows, path_peer=peer, path_state=state))
                    until(root, lambda: view.winfo_height() >= room and whole(ui.guide))
                    assert view.index("@0,0") == top, (state, view.index("@0,0"), top)
                    assert all(whole(w) for w in (ui.recipient, ui.send_button, ui.share, ui.my_id, ui.caption, ui.body))
                    assert ui.body.dlineinfo("1.0") and ui.my_id.xview() == (0.0, 1.0)
                assert ui.body.get("1.0", "end-1c") == "Synthetic draft"
                assert ui.backend.calls.count("send") == 1 and "announce" not in ui.backend.calls
                ui.body.delete("1.0", "end")
                ui.to_address.set("")  # the address is edited: the notice goes
                ui.to_address.set(peer)
                root.update()
                assert not ui.guide["text"]
                until(root, lambda: ui.following and ui.keys.winfo_ismapped()
                      and "Synthetic message 30" in view.get("@0,0", f"@0,{view.winfo_height()}"))
                assert ui.following, (factor, view.yview(), ui.status["text"])
                # Whoever follows the conversation keeps its newest message under a notice: heading, state and text.
                ui.body.insert("1.0", "Synthetic draft")
                ui.send_button.invoke()
                ui.receive("send", dict(ok=False, error="Path requested.", path_peer=peer, path_state="missing_path"))
                until(root, lambda: view.winfo_height() >= room and ui.following and newest_in_view())
                steady = time.monotonic() + 0.6  # several ticks of the window's timer: the room is not given back
                while time.monotonic() < steady:
                    root.update()
                    assert view.winfo_height() >= room and newest_in_view()
                    time.sleep(0.03)
                assert ui.guide["text"] == app.NO_ROUTE and whole(ui.guide) and whole(ui.body) and whole(ui.send_button)
                assert "Synthetic message 30" in view.get("@0,0", f"@0,{view.winfo_height()}")
                ui.receive("status", dict(ok=True, connected=True, messages=rows))  # the route is named no more
                ui.body.delete("1.0", "end")
                until(root, lambda: not ui.guide["text"] and ui.keys.winfo_ismapped() and ui.following
                      and newest_in_view())
                assert ui.backend.calls.count("send") == 2 and "announce" not in ui.backend.calls
                wheel("<Button-4>", 3)
                rows.insert(2, dict(rows[0], id="a" * 64, text="Delayed message above"))
                rows.append(dict(rows[0], id="b" * 64, text="New message below"))
                ui.receive("status", dict(ok=True, connected=True, messages=rows))
                root.update()
                control = ui.reveal
                assert control.winfo_ismapped() and control["text"] in ("New messages · 2", "New · 2")
                assert factor > 1 or control["text"] == "New messages · 2"
                # Right of the heading's words, never over them, and all of it readable.
                assert control.winfo_rootx() >= ui.heading.winfo_rootx() + ui.heading.winfo_reqwidth()
                assert whole(control) and control.winfo_rooty() + control.winfo_height() <= ui.recipient.winfo_rooty() + 2
                assert whole(ui.share) and whole(ui.my_id) and whole(ui.send_button) and whole(ui.recipient)
                # The keyboard is on the control when the wheel brings every new message into view.
                control.focus_force()
                root.update()
                assert root.focus_get() is control
                top = view.index("@0,0")
                rows.append(dict(rows[1], id="c" * 64, text="Another message below"))
                ui.receive("status", dict(ok=True, connected=True, messages=rows))
                root.update()
                assert control["text"].endswith("· 3") and root.focus_get() is control and view.index("@0,0") == top
                while control.winfo_ismapped():  # each press shows more. The keyboard stays while any is left.
                    assert root.focus_get() is control
                    left = len(ui.unseen)
                    control.event_generate("<KeyPress-space>")
                    control.event_generate("<KeyRelease-space>")
                    until(root, lambda: len(ui.unseen) < left)  # Tk answers Space on a button a moment later
                assert root.focus_get() is ui.body
                if factor == 1:  # a view tall enough for the wheel to bring whole messages in
                    wheel("<Button-4>", 60)
                    rows.append(dict(rows[0], id="d" * 64, text="One more below"))
                    ui.receive("status", dict(ok=True, connected=True, messages=rows))
                    root.update()
                    control.focus_force()
                    root.update()
                    assert control.winfo_ismapped() and root.focus_get() is control
                    wheel("<Button-5>", 120)
                    assert not control.winfo_ismapped() and root.focus_get() is ui.body
            finally:
                root.tk.call("tk", "scaling", normal)
                root.after_cancel(ui.timer)
                root.destroy()
    print("PASS stand-in engine in shown Tk windows with normal and half as large again text: New messages stays "
          "whole and right of the heading's words, with Announce, Send and Saved messages, the keyboard goes "
          "to the message box when the control goes away, the address caption keeps every word, the own address "
          "is selected and copied whole, and a notice for a refused route is whole and leaves room for a message")


def stopped_window():
    """Shown Tk windows with a stand-in engine and synthetic rows, sized as an 800 by 600 screen sizes them, with
    text at normal size, a quarter larger and half as large again. The engine stops unasked with a draft never
    sent or with a send under way, or a close the user asked for ends with unsaved history. The conversation
    keeps room for the newest message with its heading. The draft and the recipient stay whole and can be copied.
    What happened can be read in the line at the bottom, or in the notice above the conversation when the window
    is too short for both. Nothing is sent, announced or started unasked."""
    me, peer = "01" * 16, "de" * 16
    draft = ("Synthetic draft, kept: Größere Übung, naïve café, Ελληνικά, кириллица, 東京の天気, עברית, العربية. " * 3
             + "End of the draft.")
    unsaved = "Stopped with unsaved history. Check storage before restarting."
    rows = [dict(id=f"{n:064x}", peer=peer, text=f"Synthetic message {n:02d}", outgoing=bool(n % 2),
                 state="delivered" if n % 2 else "received", timestamp=1767225600) for n in range(1, 9)]
    rows.append(dict(rows[1], id="e" * 64, text="Synthetic newest message. " + "Ελληνικά, 日本語のテキスト, naïve. " * 8))
    for factor, case in ((1.0, "draft"), (1.25, "sending"), (1.5, "draft"), (1.5, "sending"), (1.5, "closed")):
        made = []

        class Recorded(StandIn):
            def __init__(self, *args):
                super().__init__(*args)
                made.append(self)

        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "Backend", Recorded):
            os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
            root = tk.Tk()
            normal = root.tk.call("tk", "scaling")
            root.tk.call("tk", "scaling", factor * 96 / 72)  # as a display with more pixels per inch reports it
            ui = app.Desktop(root)
            view, notice = ui.transcript, ui.recovery_text

            def whole(widget):  # mapped, inside the window, and no smaller than its words need
                x, y = widget.winfo_rootx() - root.winfo_rootx(), widget.winfo_rooty() - root.winfo_rooty()
                return (widget.winfo_viewable() and x >= 0 and y >= 0
                        and widget.winfo_width() >= widget.winfo_reqwidth()
                        and widget.winfo_height() >= widget.winfo_reqheight()
                        and x + widget.winfo_width() <= root.winfo_width()
                        and y + widget.winfo_height() <= root.winfo_height())

            def in_view(text, index):  # that display line from its top to its bottom. Tk reports a cut one shorter.
                box = text.dlineinfo(index)
                full = text.tk.call(text, "count", "-ypixels", index, f"{index} + 1 display lines")
                return bool(box) and box[1] >= 0 and box[1] + box[3] <= text.winfo_height() and box[3] >= full

            def usable():
                """Room for the newest message: its heading with the state, and the first line of its text. The
                recipient, the draft and the controls are whole, and so is the bottom line while it is there."""
                return (all(in_view(view, f"{max(ui.heads) + n}.0") for n in (0, 1))
                        and all(map(whole, (ui.recipient, ui.body, ui.send_button, ui.copy, ui.my_id)))
                        and in_view(ui.body, "1.0") and ui.recipient.xview() == (0.0, 1.0)
                        and (whole(ui.hint) if ui.hint.winfo_manager() else ui.fold)
                        and (whole(ui.again) or not ui.again.winfo_manager()))

            def pause(seconds=0.5):  # several ticks of the window's timer
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    root.update()
                    time.sleep(0.03)

            def settle():
                """The layout once its timer has run: usable, and it stays so without flipping back and forth."""
                pause()
                until(root, usable)
                fold, end = ui.fold, time.monotonic() + 0.5
                while time.monotonic() < end:
                    root.update()
                    assert usable() and ui.fold == fold, (factor, case, ui.fold, view.winfo_height())
                    time.sleep(0.03)

            def text():
                return notice.get("1.0", "end-1c") if ui.recovery.winfo_manager() else ""

            def copied(*actions):  # what the actions put on the clipboard
                root.clipboard_clear()
                root.clipboard_append("nothing")
                for action in actions:
                    action()
                until(root, lambda: root.clipboard_get() != "nothing")
                return root.clipboard_get()

            def copy_all(widget):
                widget.focus_force()
                root.update()
                return copied(lambda: widget.event_generate("<<SelectAll>>"),
                              lambda: widget.event_generate("<<Copy>>"))

            try:
                wide = max(760, min(round(760 * factor), 776))
                root.minsize(1, 1)  # on any screen, the size an 800 by 600 one gives this text
                root.geometry(f"{wide}x540")
                ui.name.insert(0, "Local")
                ui.host.insert(0, "127.0.0.1")
                ui.connect.invoke()
                engine = ui.backend
                ui.receive("start", dict(ok=True, connected=True, address=me, messages=rows))
                ui.to_address.set(peer)
                ui.body.insert("1.0", draft)
                ui.body.focus_force()
                until(root, lambda: root.focus_get() is ui.body and ui.following
                      and in_view(view, f"{max(ui.heads)}.0"))
                if case == "sending":
                    until(root, ui.can_submit)
                    ui.send_button.invoke()
                    assert ui.pending == "send" and engine.calls.count("send") == 1
                if case == "closed":  # the user closes and accepts the question about the draft
                    ui.close()
                    ui.prompt_close.invoke()
                    engine.events.put(("shutdown", dict(ok=False, error=unsaved)))
                else:
                    engine.events.put(("exit", dict(error="Messaging stopped.")))
                engine.alive = False
                until(root, lambda: not ui.backend and ui.status["text"] == "Stopped")
                said = ui.hint["text"]
                assert said.startswith(unsaved if case == "closed" else "Messaging ended without confirming a clean")
                assert ui.stopped == said and str(ui.hint["fg"]) == app.ERROR
                assert case != "draft" or said.endswith("was not sent. Its text was kept in the message box.")
                # The window as it settles: the explanation is whole at the bottom, or it leads the notice in the
                # same colour. Only the warning about a message that may have been sent comes before it.
                settle()
                folded = ui.fold
                assert ui.hint["text"] == said and (said in text()) == folded and made == [engine]
                assert ui.body.get("1.0", "end-1c") == draft and str(ui.body["state"]) == "normal"
                assert ui.recipient.get() == peer and str(ui.send_button["state"]) == "disabled"
                assert case == "closed" or root.focus_get() is ui.body
                assert case != "sending" or (text().startswith(app.SEND_UNKNOWN) and app.SEND_UNKNOWN not in said)
                if folded:
                    at = notice.search(said, "1.0", "end")
                    assert "error" in notice.tag_names(at) and in_view(notice, "1.0")
                    assert case == "sending" or at == "1.0"
                # Shorter and shorter, until the notice and the line at the bottom cannot both stay: the line is
                # then read in the notice. Its words, the draft, the recipient and the keyboard stay as they were.
                for _ in range(12):
                    if ui.fold:
                        break
                    root.geometry(f"{wide}x{root.winfo_reqheight() - 1}")
                    pause()
                assert ui.fold and not ui.hint.winfo_manager() and ui.hint["text"] == said
                assert "error" in notice.tag_names(notice.search(said, "1.0", "end"))
                assert case == "closed" or root.focus_get() is ui.body
                # Tab reaches every control that works, and a notice that scrolls. Page Down reads it to its end.
                ui.body.focus_force()
                reached, scrolls = [], bool(ui.recovery_scroll.winfo_manager())
                for _ in range(12):
                    root.update()
                    reached.append(root.focus_get())
                    reached[-1].event_generate("<Tab>")
                stops = [ui.recipient, ui.body, ui.copy] + [ui.again] * (case != "closed") + [notice] * scrolls
                assert set(stops) <= set(reached), (factor, case, scrolls, [str(w) for w in reached])
                if scrolls:
                    notice.focus_force()
                    for _ in range(40):
                        notice.event_generate("<Next>", x=5, y=5)
                        root.update()
                    assert notice.yview()[1] == 1.0
                # The notice, the draft and the recipient can each be copied whole.
                assert copy_all(notice).strip() == text() and said in text()
                notice.tag_remove("sel", "1.0", "end")
                notice.yview_moveto(0)
                assert copy_all(ui.body).rstrip("\n") == draft
                ui.body.tag_remove("sel", "1.0", "end")
                ui.recipient.focus_force()
                assert copied(lambda: ui.recipient.selection_range(0, "end"),
                              lambda: ui.recipient.event_generate("<<Copy>>")) == peer
                ui.recipient.selection_clear()
                ui.body.focus_force()
                # A window with room shows the line at the bottom again. The small one is as it was before.
                root.geometry("1180x900")
                until(root, lambda: not ui.fold and usable())
                assert whole(ui.hint) and ui.hint["text"] == said and said not in text()
                root.geometry(f"{wide}x540")
                settle()
                assert ui.fold == folded and ui.hint["text"] == said and root.focus_get() is ui.body
                # A lesser note takes the bottom line. The notice keeps the explanation, and nothing has restarted.
                assert copied(ui.copy.invoke) == me and ui.hint["text"] == "LXMF address copied."
                settle()
                assert not ui.fold and whole(ui.hint)
                assert "error" in notice.tag_names(notice.search(said, "1.0", "end"))
                assert made == [engine] and ui.backend is None and "announce" not in engine.calls
                assert engine.calls.count("send") == (case == "sending")
                if case == "closed":  # no Reconnect after a close the user asked for
                    assert not ui.again.winfo_manager() and engine.calls[-1] == "shutdown"
                else:  # Reconnect is the way back. It starts one engine, which sends and announces nothing.
                    assert whole(ui.again) and str(ui.again["state"]) == "normal"
                    ui.again.invoke()
                    assert len(made) == 2 and ui.backend is made[1] and made[1].calls == ["start"]
                    assert said not in text() and not ui.stopped
                    ui.receive("start", dict(ok=True, connected=True, address=me, messages=rows))
                    settle()
                    assert not ui.again.winfo_manager() and "Nothing was sent or announced." in ui.hint["text"]
                    assert (app.SEND_UNKNOWN in text()) == (case == "sending")
                    assert set(made[1].calls) <= {"start", "status"} and len(made) == 2
                    assert engine.calls.count("send") == (case == "sending") and "announce" not in engine.calls
                    # A note that folded and is then cleared leaves no notice behind, and the line is back.
                    ui.note()
                    pause()
                    assert not ui.fold and whole(ui.hint) and (app.SEND_UNKNOWN in text()) == (case == "sending")
                    assert text() in ("", app.SEND_UNKNOWN)
                assert ui.body.get("1.0", "end-1c") == draft and ui.recipient.get() == peer
                # Older messages are read with the wheel, from the first to the last, and the view stays put.
                for _ in range(60):
                    view.event_generate("<Button-4>", x=60, y=20)
                root.update()
                assert view.yview()[0] == 0.0 and in_view(view, "1.0") and not ui.following
                pause()
                assert view.yview()[0] == 0.0
                for _ in range(120):
                    view.event_generate("<Button-5>", x=60, y=20)
                root.update()
                assert view.yview()[1] == 1.0
            finally:
                root.tk.call("tk", "scaling", normal)
                root.after_cancel(ui.timer)
                root.destroy()
    print("PASS stand-in engine in shown Tk windows sized as on an 800 by 600 screen, with normal, a quarter "
          "larger and half as large again text: after an unexpected stop or a close with unsaved history the "
          "newest message, the draft, the recipient and the controls stay whole, the explanation is read at the "
          "bottom or in the notice, all of it can be copied, and nothing is sent or started unasked")


SENDER, NODE = "5e" * 16, "0d" * 16


def mailbox_window():
    """Shown Tk windows with a stand-in engine, at normal size and with text half as large again. The mailbox
    window stays on the screen with every control whole at each step, the keyboard reaches its controls in order,
    and a page ends when the keyboard leaves the window."""
    me = "01" * 16
    for factor in (1.0, 1.5):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "Backend", StandIn):
            os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
            root = tk.Tk()
            normal = root.tk.call("tk", "scaling")
            root.tk.call("tk", "scaling", factor * 96 / 72)
            ui = app.Desktop(root)

            def whole(widget, box):  # mapped, inside its window, and no smaller than its words need
                x, y = widget.winfo_rootx() - box.winfo_rootx(), widget.winfo_rooty() - box.winfo_rooty()
                return (widget.winfo_viewable() and x >= 0 and y >= 0
                        and widget.winfo_width() >= widget.winfo_reqwidth()
                        and widget.winfo_height() >= widget.winfo_reqheight()
                        and x + widget.winfo_width() <= box.winfo_width()
                        and y + widget.winfo_height() <= box.winfo_height())

            def fits(stage):
                root.update()
                box = ui.mailbox
                assert ui.mail_stage == stage and box.winfo_viewable(), stage
                assert box.winfo_rootx() >= 0 and box.winfo_rooty() >= 0, (factor, stage, box.winfo_geometry())
                assert box.winfo_rootx() + box.winfo_width() <= box.winfo_screenwidth(), (factor, stage)
                assert box.winfo_rooty() + box.winfo_height() <= box.winfo_screenheight(), (factor, stage)
                parts = [ui.mail_title, ui.mail_text, ui.mail_sender, ui.mail_node, ui.mail_check, ui.mail_end]
                parts += [w for w in (ui.mail_go, ui.mail_back, ui.mail_effect)
                          if w.winfo_manager() and (w is not ui.mail_effect or w["text"])]
                cut = [str(w) for w in parts if not whole(w, box)]
                assert not cut, (factor, stage, cut)
                own = box.nametowidget(ui.mail_sender.winfo_parent()).grid_slaves(row=0, column=1)[0]
                assert own.get() == me and whole(own, box) and str(own["state"]) == "readonly"

            try:
                wide = max(760, min(round(760 * factor), root.winfo_screenwidth() - 24))
                root.geometry(f"{wide}x540")
                ui.name.insert(0, "Local")
                ui.host.insert(0, "127.0.0.1")
                ui.connect.invoke()
                engine = ui.backend
                ui.receive("start", dict(ok=True, connected=True, address=me, messages=[]))
                ui.to_address.set(SENDER)
                ui.body.insert("1.0", "Kept draft")
                root.update()
                # The new button costs the window nothing: it and the controls that were there stay whole.
                assert all(whole(w, root) for w in (ui.mail_button, ui.send_button, ui.share)), factor
                assert ui.recent.winfo_height() > 2 * ui.mail_button.winfo_height(), ui.recent.winfo_height()
                assert ui.recent.tk_focusNext() is ui.mail_button  # Tab from the conversation list
                ui.mail_button.focus_force()
                root.update()
                ui.mail_button.event_generate("<space>")
                until(root, lambda: ui.mailbox and ui.mailbox.winfo_viewable() and root.focus_get() is ui.mail_sender)
                assert not engine.pages and str(ui.mail_button["state"]) == "disabled"
                fits("form")
                assert ui.mail_sender.tk_focusNext() is ui.mail_node and ui.mail_node.tk_focusNext() is ui.mail_go
                assert ui.mail_go.tk_focusNext() is ui.mail_end
                ui.mail_sender.event_generate("<Return>")  # an empty form explains itself and requests nothing
                fits("form")
                assert "32-digit" in ui.mail_effect["text"] and root.focus_get() is ui.mail_sender
                ui.mail_sender.insert(0, f"<{SENDER.upper()}>")
                ui.mail_node.insert(0, NODE)
                ui.mail_node.focus_set()
                ui.mail_node.event_generate("<Return>")
                fits("review")
                assert (ui.mail_sender.get(), ui.mail_node.get()) == (SENDER, NODE) and not engine.pages
                assert root.focus_get() is ui.mail_end and ui.mail_check.tk_focusNext() is ui.mail_go
                assert ui.mail_go.tk_focusNext() is ui.mail_back and ui.mail_back.tk_focusNext() is ui.mail_end
                ui.mail_check.focus_set()
                ui.mail_check.event_generate("<space>")  # the longest review: removal chosen
                fits("review")
                assert ui.mail_remove.get() is True and ui.mail_go["text"] == "Check this page, request removal"
                ui.mail_go.focus_set()
                ui.mail_go.event_generate("<Return>")
                fits("checking")
                assert len(engine.pages) == 1 and engine.grant.value == 1
                assert engine.pages[0][:6] == (me, SENDER, NODE, True, False, 1)
                ui.receive("mailbox", dict(ok=True, status="partial", listed=9, requested=3, verified=2,
                                           cleanup_attempted=2, more=True))
                fits("result")
                assert "Deletion is unconfirmed" in ui.mail_text["text"] and ui.mail_go["text"] == "Review next page"
                ui.mail_go.invoke()
                fits("review")  # the next page: the tick is gone, and the page waits for it
                assert ui.mail_remove.get() is False and str(ui.mail_go["state"]) == "disabled"
                assert len(engine.pages) == 1
                ui.mail_check.invoke()
                ui.mail_go.invoke()
                assert engine.pages[1][:6] == (me, SENDER, NODE, True, True, 2) and engine.grant.value == 2
                # The keyboard goes to the main window: the page is over before the worker says anything.
                ui.body.focus_force()
                until(root, lambda: engine.grant.value == 0, 3)
                fits("result")
                assert "no longer in front" in ui.mail_text["text"] and app.MAIL_UNKNOWN in ui.mail_text["text"]
                assert not ui.mail_go.winfo_manager() and ui.pending == "mailbox"
                ui.receive("mailbox", dict(ok=True, status="partial", listed=9, requested=3, verified=3, more=True))
                root.update()
                assert not ui.mail_go.winfo_manager() and "no longer in front" in ui.mail_text["text"]
                ui.mail_end.focus_force()
                root.update()
                ui.mail_end.event_generate("<Escape>")
                until(root, lambda: not ui.mailbox)
                root.update()
                assert root.focus_lastfor() is ui.mail_button and str(ui.mail_button["state"]) == "normal"
                assert sum(isinstance(w, tk.Toplevel) for w in root.winfo_children()) == 0
                assert ui.body.get("1.0", "end-1c") == "Kept draft" and ui.recipient.get() == SENDER
                assert len(engine.pages) == 2 and not root.grab_current()
            finally:
                root.tk.call("tk", "scaling", normal)
                root.after_cancel(ui.timer)
                root.destroy()
    print("PASS stand-in engine in shown Tk windows with normal and half as large again text: the mailbox window "
          "stays on the screen with every control whole as form, review, check and result, Tab and "
          "Enter reach its controls in order, nothing is requested before the approval, the next page needs its "
          "own tick, and a page ends when the keyboard leaves the window")


def waiting_worker(channel, approved_config, grant=None, build=None):
    """The real worker loop and its real grant, over an engine that connects nowhere and whose mailbox check only
    waits, as for a node that never answers, until the page is withdrawn."""
    def check(recipient, sender, node, cleanup, foreground, more):
        began = time.monotonic()
        while foreground.allowed():  # the engine asks this about ten times a second
            time.sleep(0.02)
        assert not foreground.allowed()
        return json.dumps(dict(ok=True, status="partial", listed=9, requested=3, verified=3, cleanup_attempted=0,
                               more=True, waited=time.monotonic() - began))

    def state(*args):
        return json.dumps(dict(ok=True, connected=True, address="01" * 16, messages=[]))

    fake = SimpleNamespace(start=state, status=state, send=None, announce=None,
                           shutdown=lambda: json.dumps(dict(ok=True)))
    with patch.dict(sys.modules, messenger=fake, mailbox_api=SimpleNamespace(check=check)):
        app.worker(channel, approved_config, grant, build)


def blocked_check():
    """Two processes. The worker sits in a mailbox check that never ends by itself. Each way of withdrawing the
    page reaches it through shared memory alone, while it cannot read a request."""
    with tempfile.TemporaryDirectory() as tmp, patch.object(app, "worker", waiting_worker):
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        root = tk.Tk()
        ui = app.Desktop(root)
        answers = []
        received = ui.receive
        ui.receive = lambda op, data: (answers.append(data) if op == "mailbox" else None, received(op, data))[1]

        # A single Tk update can process both the focus event and the worker's
        # reply. Observe withdrawal before control goes back to that event loop.
        withdrawals = []
        revoke = ui.revoke

        def observe_revoke(reason):
            active = ui.grant is not None
            revoke(reason)
            if active:
                withdrawals.append((ui.backend.grant.value, ui.pending, len(answers)))

        ui.revoke = observe_revoke

        def approve(number):
            before = len(answers)
            until(root, lambda: str(ui.mail_button["state"]) == "normal")
            ui.mail_button.invoke()
            until(root, lambda: ui.mailbox.winfo_viewable() and root.focus_get() is ui.mail_sender)
            ui.mail_sender.insert(0, SENDER)
            ui.mail_node.insert(0, NODE)
            ui.mail_go.invoke()
            ui.mail_go.invoke()
            assert ui.pending == "mailbox" and ui.backend.grant.value == number, ui.mail_text["text"]
            end = time.monotonic() + 0.6
            while time.monotonic() < end:  # the worker holds the page, and Tk keeps answering
                began = time.monotonic()
                root.update()
                assert time.monotonic() - began < 0.25
                time.sleep(0.02)
            assert ui.mail_stage == "checking" and ui.backend.grant.value == number and len(answers) == before

        def released(number, said):
            # Withdrawn in this process at once. The worker notices by itself and only then answers.
            assert withdrawals[-1] == (0, "mailbox", number - 1), withdrawals
            assert ui.backend.grant.value == 0
            assert ui.mail_stage == "result" and said in ui.mail_text["text"], ui.mail_text["text"]
            until(root, lambda: len(answers) == number and not ui.pending, 5)
            assert answers[-1]["more"] is True and 0.5 < answers[-1]["waited"] < 5, answers[-1]
            root.update()
            assert said in ui.mail_text["text"] and not ui.mail_go.winfo_manager() and not ui.mail_more

        try:
            ui.name.insert(0, "Local")
            ui.host.insert(0, "127.0.0.1")
            ui.connect.invoke()
            until(root, lambda: ui.address or not ui.backend)
            first = ui.backend
            assert ui.address == "01" * 16 and first.grant.value == 0
            ui.body.insert("1.0", "Kept draft")
            approve(1)
            ui.mail_end.invoke()
            released(1, "You cancelled the check.")
            ui.mail_end.invoke()
            approve(2)
            ui.body.focus_force()
            until(root, lambda: first.grant.value == 0, 3)
            released(2, "no longer in front")
            ui.mail_end.invoke()
            approve(3)
            ui.close()
            released(3, "Close again to exit")
            assert not ui.stopping and first.proc.is_alive()
            ui.mail_end.invoke()
            # The worker is stopped by a signal while it holds a page: the page ends with it, and the session
            # that replaces it starts with nothing approved.
            approve(4)
            os.kill(first.proc.pid, signal.SIGKILL)
            until(root, lambda: ui.backend is None)
            assert not ui.mailbox and first.grant.value == 0 and ui.grant is None and len(answers) == 3
            assert "A mailbox check was interrupted." in ui.hint["text"]
            assert ui.body.get("1.0", "end-1c") == "Kept draft"
            ui.again.invoke()
            until(root, lambda: ui.backend is not None and ui.connected)
            assert ui.backend is not first and ui.backend.grant.value == 0 and first.grant.value == 0
            approve(5)
            second = ui.backend
            ui.close()
            released(4, "Close again to exit")  # the fourth answer: the killed worker never gave one
            ui.body.delete("1.0", "end")
        finally:
            shut(root, ui)
        assert not first.proc.is_alive() and not second.proc.is_alive() and second.grant.value == 0
    print("PASS stand-in engine under the real worker loop and grant, two processes: a worker held in a mailbox "
          "check is released by Cancel, by the keyboard leaving, by a close request and by its own end, each "
          "time through shared memory alone while Tk keeps answering, its late answer offers no next page, and "
          "a replacement session starts with nothing approved")


def mailbox_refusal():
    """The real engine in its worker, on TCP loopback with a passive listener. The engine's own mailbox entry
    point takes the approved page and refuses it, because no identity is known here for the synthetic sender. No
    node exists and nothing is sent to one."""
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        root = tk.Tk()
        ui = app.Desktop(root)
        try:
            ui.name.insert(0, "Loopback")
            ui.host.insert(0, "127.0.0.1")
            ui.port.delete(0, "end")
            ui.port.insert(0, str(listener.getsockname()[1]))
            ui.connect.invoke()
            until(root, lambda: ui.address or not ui.backend)
            assert len(ui.address) == 32, ui.hint["text"]
            listener.settimeout(4)
            link, _ = listener.accept()
            with link:
                until(root, lambda: str(ui.mail_button["state"]) == "normal")
                for removal in (False, True):
                    ui.mail_button.invoke()
                    until(root, lambda: ui.mailbox.winfo_viewable() and root.focus_get() is ui.mail_sender)
                    ui.mail_sender.insert(0, SENDER)
                    ui.mail_node.insert(0, NODE)
                    ui.mail_go.invoke()
                    if removal:
                        ui.mail_check.invoke()
                    ui.mail_go.invoke()
                    assert ui.pending == "mailbox" and ui.backend.grant.value, ui.mail_text["text"]
                    until(root, lambda: not ui.pending, 20)
                    text = ui.mail_text["text"]
                    assert ui.mail_stage == "result" and text.startswith(app.MAIL_RESULTS["unavailable"]), text
                    assert ("No removal was requested." in text) == removal and "unconfirmed" not in text, text
                    assert ui.backend.grant.value == 0 and not ui.mail_go.winfo_manager()
                    ui.mail_end.invoke()
                    assert ui.backend.proc.is_alive() and not ui.stopping
                # Direct messaging goes on as before, and a refused Send names no mailbox.
                ui.to_address.set(SENDER)
                ui.body.insert("1.0", "Direct text")
                until(root, ui.can_submit)
                ui.send_button.invoke()
                until(root, lambda: not ui.pending)
                said = (ui.hint["text"] + ui.guide["text"]).lower()
                assert ui.body.get("1.0", "end-1c") == "Direct text" and not ui.mailbox
                assert "mailbox" not in said and "node" not in said, said
                ui.body.delete("1.0", "end")
        finally:
            shut(root, ui)
    print("PASS real engine and its real mailbox entry point on TCP loopback: an approved page for a sender "
          "unknown here is refused before any node is contacted, with and without removal, the session and "
          "direct sending go on, and a refused Send names no mailbox")


def usb_double(usb):
    """A local double of the engine for the real worker loop. Its start_linux_usb, the entry point agreed for the
    engine, opens nothing: it answers with a fingerprint of the bytes it was handed where the address goes, so the
    window shows what crossed the process boundary. Its start() fails the check if a local profile reaches it."""
    def started(profile, name, approved):
        assert type(approved) is bytes and Path(profile).is_absolute() and name == "Local"
        return state(hashlib.sha256(approved).hexdigest()[:32], usb != "waiting")

    def state(address="01" * 16, connected=False):
        if usb == "dropping" and not connected:  # a status request, during which the driver loses its port
            app.port_lost(SimpleNamespace())
        return json.dumps(dict(ok=True, connected=connected, address=address, messages=[]))

    def raw(*args):
        return json.dumps(dict(ok=False, error="The raw profile was opened through start()."))

    double = SimpleNamespace(start=raw, status=state, send=None, announce=None,
                             shutdown=lambda: json.dumps(dict(ok=True)))
    if usb:
        double.start_linux_usb = started
    return double


def usb_worker(channel, approved_config, grant=None, build=None):
    with patch.dict(sys.modules, messenger=usb_double(True)):
        app.worker(channel, approved_config, grant, build)


def older_engine_worker(channel, approved_config, grant=None, build=None):
    with patch.dict(sys.modules, messenger=usb_double(False)):
        app.worker(channel, approved_config, grant, build)


def waiting_engine_worker(channel, approved_config, grant=None, build=None):
    with patch.dict(sys.modules, messenger=usb_double("waiting")):  # started, and its radio is not online
        app.worker(channel, approved_config, grant, build)


def dropping_engine_worker(channel, approved_config, grant=None, build=None):
    with patch.dict(sys.modules, messenger=usb_double("dropping")):  # online, then its port is lost
        app.worker(channel, approved_config, grant, build)


def silent_worker(channel, approved_config, grant=None, build=None):
    time.sleep(600)  # a start that never answers


def usb_start():
    """Direct only. A hidden Tk window, the real worker process, pipe and build check, and a local double where
    the engine goes. The profile is reviewed in the window and again in the worker, and the approved bytes reach
    start_linux_usb unchanged. An engine without that entry point, a window older than the files on disk and an
    unplugged port each start nothing and say why."""
    (master, port), asked = virtual_port(), []

    def agree(title, question, parent):
        asked.append(question)
        return True

    def window():
        root = tk.Tk()
        root.withdraw()
        ui = app.Desktop(root)
        ui.name.insert(0, "Local")
        ui.custom.set(True)
        ui.toggle_mode()
        return root, ui

    def refused(ui, root, worker, build=None):
        with patch.object(app, "worker", worker), patch.object(app, "BUILD", build or app.BUILD):
            ui.connect.invoke()
            assert ui.backend, ui.hint["text"]
            until(root, lambda: ui.backend is None and ui.status["text"] == "Setup")
        assert not ui.address and str(ui.connect["state"]) == "normal" and ui.landing.winfo_manager()
        return ui.hint["text"]

    with tempfile.TemporaryDirectory() as tmp, patch.object(app, "review", agree):
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tmp
        root, ui = window()
        try:
            local_profile(ui.profile, port)
            source = ui.profile / "reticulum" / "config"
            source.write_bytes(b"# as exported\n" + source.read_bytes().replace(b"enabled = yes", b"enabled = True"))
            written = source.read_bytes()
            with patch.object(app, "worker", usb_worker):
                ui.connect.invoke()
                until(root, lambda: ui.address or not ui.backend)
            # The engine was handed the canonical form of what the question showed, not the file.
            assert ui.address == hashlib.sha256(USB.format(port=port).encode()).hexdigest()[:32], ui.hint["text"]
            assert len(asked) == 1 and f"Serial port: {port}" in asked[0] and "Frequency: 868000000 Hz" in asked[0]
            assert source.read_bytes() == written and not ui.mail_button.winfo_manager()
            worker = ui.backend.proc
            shut(root, ui)
            assert worker.exitcode == 0
            # A session whose port is lost: the worker stops the engine, says so and ends by itself. The window
            # stops, keeps the draft and offers Reconnect, which asks again before anything starts.
            root, ui = window()
            with patch.object(app, "worker", dropping_engine_worker):
                ui.connect.invoke()
                until(root, lambda: ui.address or not ui.backend)
                assert ui.address, ui.hint["text"]
                worker = ui.backend.proc
                ui.body.insert("1.0", "Kept")
                until(root, lambda: ui.backend is None and ui.status["text"] == "Stopped")
            assert worker.exitcode == 0 and ui.hint["text"].startswith(app.USB_LOST), ui.hint["text"]
            assert "The last message was not sent. Its text was kept in the message box." in ui.hint["text"]
            assert str(ui.again["state"]) == "normal" and len(asked) == 2 and ui.body.get("1.0", "end-1c") == "Kept"
            with patch.object(app, "worker", usb_worker):
                ui.again.invoke()
                until(root, lambda: ui.status["text"] != "Stopped" and not ui.reconnecting)
            assert ui.backend and ui.address and len(asked) == 3 and "Reconnect starts" in asked[2], ui.hint["text"]
            ui.body.delete("1.0", "end")
            worker = ui.backend.proc
            shut(root, ui)
            assert worker.exitcode == 0
            root, ui = window()
            said = refused(ui, root, older_engine_worker)
            assert said.startswith(app.NO_USB_START) and "raw profile" not in said, said
            # As after an upgrade under an open window: the worker runs the files on disk, the window is older.
            said = refused(ui, root, usb_worker, (app.MODE, "0.1.0~alpha25-1"))
            assert said.startswith(app.STALE), said
            said = refused(ui, root, usb_worker, ("private", app.VERSION))
            assert said.startswith(app.STALE) and len(asked) == 6, said
            # An engine that started while no radio came online: the worker ends the start instead of waiting,
            # the window is back at Setup, and each further Connect asks again.
            for attempt in (7, 8):
                said = refused(ui, root, waiting_engine_worker)
                assert said == app.USB_SILENT + " " + app.RADIO_UNKNOWN and len(asked) == attempt, said
            # A start that never answers: the window ends that process itself, once, and is back at Setup.
            with patch.object(app, "START_WAIT", 1.5):
                said = refused(ui, root, silent_worker)
            assert said == app.USB_STALLED + " " + app.RADIO_UNKNOWN and len(asked) == 9, said
            os.close(master)
            master = None
            ui.connect.invoke()  # unplugged: refused in the window, before any question or process
            assert ui.backend is None and "no device at" in ui.hint["text"] and len(asked) == 9, ui.hint["text"]
        finally:
            if master is not None:
                os.close(master)
            shut(root, ui)
    print("PASS stand-in engine under the real worker loop, two processes, a pseudo-terminal as the port: a "
          "reviewed USB profile reaches start_linux_usb as the approved bytes, an engine without it, a window "
          "of another build and an unplugged port start nothing, a start that leaves no radio online or never "
          "answers ends at Setup and asks again, and a session whose port is lost stops and asks before Reconnect")


def radio_question():
    """The real Tk window that asks before a USB profile starts, with normal and half as large again text. The
    platform's message box cut this text off on an 800 by 600 screen. Before it, the setup screen with the local
    profile ticked, where one more line of explanation pushed Connect out of the window. Nothing is started."""
    found = dict(name="Bench RNode", port="/dev/serial/by-id/usb-Synthetic_adapter_0001-if00", node="/dev/ttyACM0",
                 frequency=868000000, bandwidth=125000, txpower=14, spreadingfactor=8, codingrate=5,
                 airtime_limit_short="10", airtime_limit_long="1.5")
    text = ("Connect starts Reticulum as Local with these settings from\n/synthetic/profile/reticulum/config\n\n"
            f"{app.usb_profile.summary(found)}\n\n{app.USB_WARNING}")
    assert text.endswith("Bring this radio online?") and "Airtime limit, long: 1.5 %" in text

    def whole(widget, outer):
        left, top = widget.winfo_rootx(), widget.winfo_rooty()
        return (left >= outer[0] and top >= outer[1] and left + widget.winfo_width() <= outer[2]
                and top + widget.winfo_height() <= outer[3])

    def shown(widget):  # mapped, and inside every frame around it
        outer, fits = widget.master, bool(widget.winfo_ismapped())
        while outer is not None and fits:
            fits = whole(widget, (outer.winfo_rootx(), outer.winfo_rooty(), outer.winfo_rootx() + outer.winfo_width(),
                                  outer.winfo_rooty() + outer.winfo_height()))
            outer = outer.master
        return fits

    for factor in (1.0, 1.5):
        os.environ["XDG_DATA_HOME"] = os.environ["HOME"] = tempfile.gettempdir() + "/as-long-as/a-real-one/share"
        root = tk.Tk()
        try:
            root.tk.call("tk", "scaling", factor * 96 / 72)
            ui = app.Desktop(root)  # creates nothing on disk before Connect
            root.after_cancel(ui.timer)
            root.geometry("760x540")
            ui.custom.set(True)
            ui.toggle_mode()
            root.update()
            assert shown(ui.explain) and shown(ui.connect) and shown(ui.saved_button), factor
            assert not ui.host.winfo_ismapped()
            ui.profile = ui.profile / ("example-" * 12)
            ui.toggle_mode()
            ui.name.insert(0, "Local")
            ui.connect.invoke()
            root.update()
            assert "reticulum/config" in ui.hint["text"] and ui.backend is None
            assert all(shown(w) for w in (ui.explain, ui.connect, ui.saved_button, ui.name, ui.hint)), factor
            ui.custom.set(False)
            ui.toggle_mode()
            root.update()
            assert shown(ui.host) and ui.port.get() == "4242"
            assert shown(ui.connect) and shown(ui.saved_button), factor
            assert not ui.hint["text"]
            ui.note("Keep this history warning", True)
            ui.custom.set(True)
            ui.toggle_mode()
            assert ui.hint["text"] == "Keep this history warning"
            for way, expected in (("escape", False), ("yes", True), ("close", False), ("no", False), ("enter", False)):
                def answer():
                    box = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                    row, bar, view = box.winfo_children()
                    no, yes = row.winfo_children()
                    screen = (0, 0, box.winfo_screenwidth(), box.winfo_screenheight())
                    inside = (box.winfo_rootx(), box.winfo_rooty(), box.winfo_rootx() + box.winfo_width(),
                              box.winfo_rooty() + box.winfo_height())
                    seen.append((whole(box, screen), whole(no, inside), whole(yes, inside), whole(view, inside),
                                 (no["text"], yes["text"]), root.focus_get() is no, view.get("1.0", "end-1c") == text,
                                 view.yview()[0], str(view["state"])))
                    view.yview_moveto(1)  # every line can be reached, down to the question itself
                    root.update()
                    seen.append((view.yview()[1], view.bbox("end-2c") is not None))
                    if way == "escape":
                        box.event_generate("<Escape>")
                    elif way == "enter":
                        no.event_generate("<Return>")  # Enter presses the button the keyboard is on: No
                    elif way == "close":
                        box.destroy()
                    else:
                        (yes if way == "yes" else no).invoke()

                seen = []
                root.after(300, answer)
                assert app.review("Connect to this RNode", text, root) is expected, (factor, way)
                assert seen == [(True, True, True, True, ("No", "Yes"), True, True, 0.0, "disabled"), (1.0, True)], \
                    (factor, way, seen)
                assert not [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
            # A long saved retry can leave only a pixel of the last line on screen after Page Down.
            # Its full text must be readable with the keyboard, with selection and copy still usable.
            def page_review():
                box, = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
                try:
                    view, = [w for w in box.winfo_children() if isinstance(w, tk.Text)]
                    view.focus_force()
                    root.update()
                    for key in ("<Next>", "<Prior>"):
                        for _ in range(8):
                            view.event_generate(key)
                            root.update()
                        seen.append(view.yview())
                    view.event_generate("<Control-End>")
                    root.update()
                    for _ in range(3):
                        view.event_generate("<Shift-Left>")
                        root.update()
                    view.event_generate("<<Copy>>")
                    root.update()
                    seen.append(root.clipboard_get())
                finally:
                    box.destroy()

            seen = []
            root.after(300, page_review)
            assert not app.review("Retry same message?", "Priority test. Confirm the full message. \n" * 48 + "END",
                                  root, yes="Retry", no="Cancel")
            assert seen[0][1] == 1.0 and seen[1][0] == 0.0 and seen[2] == "END", (factor, seen)
        finally:
            root.destroy()
    print("PASS no engine, with normal and half as large again text: Connect and Saved messages stay whole under "
          "the explanation of the local profile, and the real Tk question for a USB profile stays on the screen "
          "with No, Yes and the text whole, every line can be reached, No has the keyboard, and only Yes agrees")


if __name__ == "__main__":
    print("mode", app.MODE, "version", app.VERSION)
    private = (mailbox_window, mailbox_refusal, two_desktops, blocked_check, recovery,
               peers_and_routes)  # mailbox, or any profile
    for check in (peers_and_routes,) if PEERS else (
            saved_history, larger_text, stopped_window, mailbox_window, draft_owner, reading_position,
            selection_and_unseen, small_window, exchange, mailbox_refusal, two_desktops, interrupted_reply,
            blocked_check, recovery, radio_question, usb_start):
        if (app.MODE == "direct") == (check in private) and (check in private or check is usb_start):
            print("SKIP", check.__name__, "(Private build only)" if check in private else "(Direct build only)")
            continue
        check()
