"""Desktop state checks without a display. Recording widgets stand in for Tk and a recording engine for the
worker, so nothing connects, announces, sends, opens a window or touches the clipboard. An empty temporary
folder stands in for the profile, and a recording reader for its saved messages. Three checks let the
real engine answer the window: its send() and status() run over doubles for Reticulum and LXMF, in a temporary
profile and on a clock the check sets, so they have no interface, router, identity or network either. The
mailbox checks use the recording engine, and a stand-in for the engine's mailbox entry point on the worker's
side: no node is contacted and no mailbox module is imported.

Usage: test_states.py [FOLDER] [direct|private]. The checks run as the mode the tree ships in build_mode.py. With a
mode named they run as that mode instead, which works because window and worker are stand-ins in this one
process. An installed build has no such choice. Checks that belong to the other mode are listed as SKIP. The USB
checks use a pseudo-terminal as the serial port: nothing is attached to it and nothing is written to it."""

from contextlib import contextmanager
import hashlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import queue
import re
import stat
import subprocess
import sys
import tempfile
import traceback
import threading
import types
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
MODES = [arg for arg in sys.argv[1:] if arg in ("direct", "private")]
FOLDERS = [arg for arg in sys.argv[1:] if arg not in ("direct", "private")]
SOURCE = Path(FOLDERS[0]).resolve() if len(FOLDERS) == 1 else HERE
sys.path.insert(0, str(SOURCE))
import app
import usb_profile

SHIPPED = app.MODE
if MODES:
    app.MODE = MODES[-1]
    app.BUILD = (app.MODE, app.VERSION)

SCRATCH = tempfile.TemporaryDirectory()
PROFILE = Path(SCRATCH.name) / "rnode-messenger"
app.private_profile = lambda: PROFILE  # never the profile of whoever runs the checks
ME, PEER, OTHER = "0123456789abcdef" * 2, "de" * 16, "ab" * 16
SUBMITTED = ("start", (str(PROFILE), "127.0.0.1", 4242, "Local"))
LOST = dict(error="Messaging stopped. Check your profile and restart.")
ACK = "LXMF acknowledged · inbox unconfirmed"
IDS = itertools.count(1)
USB = ("[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n[[Bench RNode]]\n"
       "type = RNodeInterface\nenabled = yes\nport = {port}\nfrequency = 868000000\nbandwidth = 125000\n"
       "txpower = 14\nspreadingfactor = 8\ncodingrate = 5\n")
PTY = os.openpty() if hasattr(os, "openpty") else None  # a virtual serial port with nothing behind it
PORT = os.ttyname(PTY[1]) if PTY else ""


def asked(answer=True, **how):
    """In place of the question a start from the local profile asks in this mode: Direct's own scrolling window
    for the USB settings, or the platform's message box."""
    return patch.object(*((app, "review") if app.MODE == "direct" else (app.messagebox, "askyesno")),
                        return_value=answer, **how)


def profile_file(data=None):
    """reticulum/config for a local-profile start in this mode, in a profile only this user can open: the one
    USB radio Direct accepts, or any file at all for Private."""
    config = PROFILE / "reticulum" / "config"
    config.parent.mkdir(parents=True, exist_ok=True)
    PROFILE.chmod(0o700)
    if data is None:
        data = USB.format(port=PORT).encode() if app.MODE == "direct" else b"[reticulum]\n"
    config.write_bytes(data)
    return config


class Widget:
    """Just enough of a Tk widget for Desktop. Like Tk, a disabled widget ignores edits and selection changes."""
    focus = None

    def __init__(self, master=None, **options):
        self.options, self.content, self.chosen, self.manager = dict(options), [], (), ""
        self.master = master
        self.tk = types.SimpleNamespace(call=self.measure)

    def measure(self, what, action, font, text):
        assert (what, action) == ("font", "measure")
        return 8 * len(text)  # layout estimate only, actual text sizes are checked in Tk

    def __getattr__(self, name):  # layout and styling calls do not change state
        return lambda *args, **kw: 0

    def __getitem__(self, key):
        return self.options.get(key, "")

    def configure(self, **options):
        self.options.update(options)

    def pack(self, **kw):
        self.manager = "pack"

    def pack_forget(self):
        self.manager = ""

    def focus_set(self):
        Widget.focus = self

    def focus_get(self):
        return Widget.focus

    focus_displayof = focus_get

    def invoke(self):
        return self.options["command"]()

    def editable(self):
        return self["state"] != "disabled"

    def get(self, first=None, last=None):
        if "textvariable" in self.options:
            return self["textvariable"].get()
        return tuple(self.content) if first == 0 else "".join(self.content)

    def insert(self, index, text, *tags):  # appends: the checks only type into empty fields
        if not self.editable():
            return
        if "textvariable" in self.options:
            self["textvariable"].set(self.get() + text)
        else:
            self.content.append(text)

    def delete(self, first, last=None):
        if not self.editable():
            return
        if "textvariable" in self.options:
            self["textvariable"].set("")
        else:
            self.content = []

    def size(self):
        return len(self.content)

    def selection_set(self, index):
        if self.editable():
            self.chosen = (index,)

    def selection_clear(self, first, last=None):
        if self.editable():
            self.chosen = ()

    def curselection(self):
        return self.chosen

    def yview(self, *args):
        return (0.0, 1.0)

    def index(self, index):
        return "1.0"

    def tag_ranges(self, tag):
        return ()

    def mark_names(self):
        return ()


class Var:
    def __init__(self, master=None, value=""):
        self.value, self.traces = value, []

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        for callback in self.traces:
            callback("var", "", "write")

    def trace_add(self, mode, callback):
        self.traces.append(callback)


class Engine:
    """Stands in for Backend: records requests and signals, and never starts the worker."""

    def __init__(self, approved_config=None):
        self.approved_config = approved_config
        self.calls, self.events, self.signals, self.alive = [], queue.Queue(), [], True
        self.proc = types.SimpleNamespace(pid=4242, is_alive=lambda: self.alive)
        self.grant = types.SimpleNamespace(value=0)  # the number the worker would read for a mailbox page

    def call(self, op, *args):
        self.calls.append((op, args))

    def running(self):  # the worker or any job left in its session
        return self.alive

    def end(self, step):
        self.signals.append(step)


app.tk = types.SimpleNamespace(StringVar=Var, BooleanVar=Var, TclError=type("TclError", (Exception,), {}),
                               **{name: Widget for name in ("Frame", "Label", "Button", "Entry", "Text", "Listbox",
                                                            "Canvas", "Scrollbar", "Checkbutton", "Toplevel")})


def row(peer, text, outgoing=False, state="received"):
    return dict(id=format(next(IDS), "064x"), peer=peer, text=text, outgoing=outgoing, state=state,
                timestamp=1767225600)


def snapshot(*messages, **counts):
    return dict(ok=True, connected=True, address=ME, messages=list(messages), **counts)


def connected(*messages, custom=False, **counts):
    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.host.insert(0, "127.0.0.1")
    ui.custom.set(custom)
    if custom and app.MODE == "direct":
        profile_file()
    with patch.object(app, "Backend", Engine), asked():
        ui.connect.invoke()
    assert ui.backend.calls == [("start", (str(PROFILE), "", 0, "Local")) if custom else SUBMITTED]
    ui.backend.calls.clear()
    ui.receive("start", snapshot(*messages, **counts))
    assert ui.inbox.manager == "pack" and Widget.focus is ui.recipient
    return ui


def lost(ui, alive=False, at=100):
    """The engine ends unasked after connecting. The wait for its processes ends with them gone, or still alive
    after both signals."""
    engine = ui.backend
    with patch.object(app.time, "monotonic", return_value=at):
        ui.receive("exit", LOST)
    engine.alive = alive
    for now in (at + 10, at + 12, at + 14) if alive else (at + 0.2,):
        with patch.object(app.time, "monotonic", return_value=now):
            ui.respond()
    assert ui.backend is None and ui.status["text"] == "Stopped" and engine.signals == ([0, 1] if alive else [])
    return engine


def banner(ui):
    return ui.recovery_text.get("1.0", "end-1c") if ui.recovery.manager == "pack" else ""


def reconnect(ui):
    """Activate Reconnect, even while it is disabled. Returns the engine this started, or None."""
    with patch.object(app, "Backend", side_effect=Engine) as made:
        ui.again.invoke()
    return ui.backend if made.called else None


def shown(ui):
    return ui.transcript.get("1.0", "end")


def draft(ui):
    return ui.body.get("1.0", "end-1c")


def pasted_addresses_follow_the_android_rule():
    upper = ME.upper()
    for text in (ME, upper, f"<{ME}>", f"  <{upper[:16]} {upper[16:]}>\n", f"{ME[:8]}\t{ME[8:]}\r\n",
                 f"\u00a0{ME[:16]}\u200b{ME[16:]}\ufeff", f"<\u2028{ME}\u3000>", ME + " " * 224):
        assert app.address(text) == ME, repr(text)
    # A label or a second address is ambiguous, and nothing other than spacing is ever removed.
    for text in (None, 7, "", " ", ME[1:], ME + "0", f"<{ME}", f"{ME}>", f"<<{ME}>>", ME[:-1] + "g",
                 f"lxmf:{ME}", f"RNS <{ME}>", f"<{ME[2:]}>", f"{ME} {PEER}", f"<{ME}> <{PEER}>",
                 ME[:-1] + "\u0661", ME[:-1] + "\uff10", ME + " " * 225):
        assert app.address(text) is None, repr(text)


def absent_or_invalid_counts_are_zero():
    for value, expected in ((None, 0), (True, 0), (-1, 0), ("3", 0), (2.0, 0), (0, 0), (3, 3)):
        assert app.count({"n": value}, "n") == expected, value
    assert app.count({}, "n") == 0


def verification_banner_tracks_each_snapshot():
    ui = connected()
    engine = ui.backend
    ui.note("Earlier error", True)
    assert ui.verify.manager == "" and not ui.verify["text"]
    ui.receive("status", snapshot(pending_verification=2))
    text = ui.verify["text"]
    assert ui.verify.manager == "pack" and text.startswith("2 incoming messages waiting"), text
    assert "Announce" in text and "received" not in text and not re.search("[0-9a-f]{32}", text)
    ui.receive("status", snapshot(pending_verification=1))
    assert ui.verify["text"].startswith("1 incoming message waiting")
    ui.receive("status", snapshot(pending_verification=0, expired_unverified=3))
    text = ui.verify["text"]
    assert ui.verify.manager == "pack" and "waiting" not in text, text
    assert text.startswith("3 unverified messages discarded this session without reaching your inbox"), text
    assert "acknowledgement" in text and "received" not in text
    ui.receive("status", snapshot(pending_verification=1, expired_unverified=3))
    assert len(ui.verify["text"].splitlines()) == 2
    ui.receive("status", snapshot())  # an engine without the new fields
    assert ui.verify.manager == "" and not ui.verify["text"]
    ui.receive("status", snapshot(pending_verification=-4, expired_unverified="9"))
    assert ui.verify.manager == ""
    ui.receive("status", snapshot(pending_verification=1))
    assert ui.hint["text"] == "Earlier error" and ui.hint["fg"] == app.ERROR
    assert engine.calls == []
    ui.receive("exit", {"error": "Messaging stopped. Check your profile and restart."})
    assert ui.verify.manager == "" and ui.stopping
    engine.alive = False
    ui.respond()
    assert ui.backend is None and ui.verify.manager == ""


def polling_keeps_errors_and_drafts():
    ui = connected(row(PEER, "Hello"))
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Reply draft")
    ui.send_button.invoke()
    assert ui.backend.calls == [("send", (PEER, "Reply draft"))] and ui.pending == "send"
    ui.receive("status", snapshot(row(PEER, "Hello"), row(OTHER, "New"), pending_verification=1))
    assert draft(ui) == "Reply draft" and ui.recipient.get() == PEER and ui.body["state"] == "disabled"
    ui.receive("send", dict(ok=False, error="Path requested. Ask the recipient to announce, then retry."))
    assert draft(ui) == "Reply draft" and not ui.pending and ui.body["state"] == "normal"
    assert ui.hint["text"].startswith("Path requested") and Widget.focus is ui.body
    ui.receive("status", snapshot(row(PEER, "Hello"), row(OTHER, "New")))
    assert ui.hint["text"].startswith("Path requested") and ui.hint["fg"] == app.ERROR
    assert draft(ui) == "Reply draft" and OTHER in ui.unread
    ui.send()
    pending = row(PEER, "Reply draft", outgoing=True, state="unconfirmed")
    warning = "Send status may be incomplete. Check the conversation before resending."
    ui.receive("send", snapshot(pending, warning=warning))
    ui.receive("status", snapshot(pending))
    assert not draft(ui) and not ui.pending and "Reply draft" in shown(ui)
    assert ui.hint["text"] == warning and ui.hint["fg"] == app.ERROR


def sending_uses_one_checked_address():
    ui = connected()
    ui.body.insert("1.0", "Hi")
    for bad in (f"lxmf:{PEER}", f"{PEER} {OTHER}", PEER[:-1], f"RNS <{PEER}>"):
        ui.to_address.set(bad)
        ui.body.focus_set()
        ui.send_button.invoke()
        assert not ui.backend.calls and "32-digit" in ui.hint["text"] and Widget.focus is ui.recipient, bad
        assert ui.recipient.get() == bad and draft(ui) == "Hi"
    ui.to_address.set(f" <{PEER.upper()[:16]}\u00a0{PEER.upper()[16:]}>\n")
    for body in (" \n ", "é" * 1025):
        ui.body.delete("1.0", "end")
        ui.body.insert("1.0", body)
        ui.recipient.focus_set()
        assert ui.send() == "break"  # the Ctrl+Enter handler
        assert not ui.backend.calls and "2,048" in ui.hint["text"] and Widget.focus is ui.body
    ui.body.delete("1.0", "end")
    ui.body.insert("1.0", "é" * 1024)
    ui.send()
    assert ui.backend.calls == [("send", (PEER, "é" * 1024))] and ui.recipient.get() == PEER
    assert ui.recipient["state"] == ui.body["state"] == ui.recent["state"] == "disabled"
    ui.send()
    assert len(ui.backend.calls) == 1
    ui.receive("send", snapshot(row(PEER, "é" * 1024, outgoing=True, state="queued")))
    assert not draft(ui) and Widget.focus is ui.body and not ui.pending


def conversations_match_any_accepted_form():
    ui = connected(row(PEER, "From peer"), row(OTHER, "From other"))
    assert ui.unread == {PEER, OTHER}
    ui.to_address.set(f"<{PEER.upper()}>")
    assert ui.selected == PEER and PEER not in ui.unread
    assert ui.recent.curselection() == (ui.contacts.index(PEER),)
    assert "From peer" in shown(ui) and "From other" not in shown(ui)
    ui.body.insert("1.0", "Unsent")
    ui.recent.selection_set(ui.contacts.index(PEER))  # the open conversation, typed differently
    ui.select(None)
    assert "Clear or send" not in ui.hint["text"] and ui.recipient.get() == PEER and Widget.focus is ui.body
    ui.recent.selection_set(ui.contacts.index(OTHER))
    ui.select(None)
    assert "Clear or send" in ui.hint["text"] and ui.recipient.get() == PEER and draft(ui) == "Unsent"
    assert ui.recent.curselection() == (ui.contacts.index(PEER),) and "From other" not in shown(ui)
    ui.body.delete("1.0", "end")
    ui.recent.selection_set(ui.contacts.index(OTHER))
    ui.select(None)
    assert ui.recipient.get() == OTHER and Widget.focus is ui.body and "From other" in shown(ui)


def replacing_recipient_requires_draft_confirmation():
    ui = connected(row(PEER, "Hello"), row(OTHER, "Other conversation"))
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Reply draft")
    ui.recipient.delete(0, "end")
    ui.recipient.insert(0, f"<{OTHER.upper()}>")
    with patch.object(app.messagebox, "askyesno", return_value=False) as ask:
        assert ui.send() == "break"
        ask.assert_called_once()
        assert ask.call_args.kwargs["default"] == "no"
        assert all(p in ask.call_args.args[1] for p in (PEER, OTHER))
        assert not ui.backend.calls and draft(ui) == "Reply draft" and not ui.pending
    with patch.object(app.messagebox, "askyesno", return_value=True):
        ui.send_button.invoke()
    assert ui.backend.calls == [("send", (OTHER, "Reply draft"))]
    ui.receive("send", snapshot())
    assert not draft(ui)

    for cleared in (False, True):
        ui = connected()
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Reply draft")
        ui.to_address.set(OTHER)
        if cleared:
            ui.body.delete("1.0", "end")
            with patch.object(ui.body, "edit_modified", return_value=True):
                ui.draft_changed()
            ui.body.insert("1.0", "New draft")
        else:
            ui.to_address.set(f"<{PEER.upper()}>")
        with patch.object(app.messagebox, "askyesno", return_value=False) as ask:
            ui.send()
            ask.assert_not_called()
        expected = (OTHER, "New draft") if cleared else (PEER, "Reply draft")
        assert ui.backend.calls == [("send", expected)]


def offline_actions_wait_for_positive_status():
    ui = connected()
    ui.to_address.set(PEER)
    unknown = snapshot()
    del unknown["connected"]
    for data in (dict(snapshot(), connected=False), unknown, dict(snapshot(), connected="yes"),
                 dict(ok=False, error="Cannot check status.")):
        ui.receive("status", data)
        assert ui.status["text"] in ("Waiting for interface", "Interface status unknown")
        assert ui.share["state"] == ui.send_button["state"] == "disabled"
        ui.body.delete("1.0", "end")
        ui.body.insert("1.0", "Offline draft")
        with patch.object(app.messagebox, "askokcancel", return_value=True) as ask:
            ui.share.invoke()
            ask.assert_not_called()
        ui.send_button.invoke()
        assert ui.send() == "break" and not ui.backend.calls and draft(ui) == "Offline draft"
    ui.receive("status", snapshot())
    assert ui.share["state"] == ui.send_button["state"] == "normal" and not ui.backend.calls
    ui.send()
    ui.receive("status", snapshot())
    assert ui.share["state"] == ui.send_button["state"] == "disabled"  # still sending
    ui.receive("send", dict(ok=False, error="Path requested."))
    ui.send()
    assert len(ui.backend.calls) == 1 and draft(ui) == "Offline draft"
    ui.receive("status", snapshot())
    ui.send()
    assert ui.backend.calls == [("send", (PEER, "Offline draft"))] * 2
    ui.receive("send", snapshot(warning="Send status may be incomplete."))
    assert ui.share["state"] == ui.send_button["state"] == "disabled" and not draft(ui)


def connection_change_during_confirmation_cancels_dispatch():
    for action in ("send", "announce"):
        for failure in ("offline", "unknown", "exit"):
            ui = connected()
            engine = ui.backend
            ui.to_address.set(PEER)
            ui.body.insert("1.0", "Keep this")
            ui.to_address.set(OTHER)

            def disconnect(*args, **kwargs):
                if failure == "offline":
                    ui.receive("status", dict(snapshot(), connected=False))
                else:
                    ui.receive("status" if failure == "unknown" else "exit", dict(ok=False, error="Stopped."))
                return True

            with patch.object(app.messagebox, "askyesno" if action == "send" else "askokcancel",
                              side_effect=disconnect) as ask:
                (ui.send_button if action == "send" else ui.share).invoke()
                ask.assert_called_once()
            assert not engine.calls and not ui.pending and draft(ui) == "Keep this"
            assert ui.body.editable() and ui.share["state"] == ui.send_button["state"] == "disabled"


def first_contact_guidance_on_compose():
    rows = row(PEER, "Hello"), row(OTHER, "Sent earlier", outgoing=True, state="delivered")
    ui = connected(*rows)
    for typed in ("", PEER[:10], f" {PEER} "):
        ui.to_address.set(typed)
        assert not ui.guide["text"], typed
    ui.to_address.set(OTHER)
    assert "choose Announce" in ui.guide["text"]
    with patch.object(app.messagebox, "askokcancel", return_value=False):
        ui.share.invoke()
    assert not ui.backend.calls and not ui.pending
    with patch.object(app.messagebox, "askokcancel", return_value=True):
        ui.share.invoke()
    assert ui.backend.calls == [("announce", ())] and ui.share["state"] == "disabled"
    ui.receive("announce", dict(ok=False, error="Messaging is not running."))
    assert "choose Announce" in ui.guide["text"]
    assert ui.share["state"] == "disabled"
    ui.receive("status", snapshot(*rows))
    with patch.object(app.messagebox, "askokcancel", return_value=True):
        ui.share.invoke()
    ui.receive("announce", snapshot(*rows))
    assert ui.guide["text"].startswith("First contact") and "choose Announce" not in ui.guide["text"]
    assert ui.backend.calls == [("announce", ())] * 2


def local_stamp_tracks_announcement_only():
    ui = connected(destination_stamp="pending")
    ui.to_address.set(OTHER)
    assert "stamp" not in ui.status["text"]
    with patch.object(app.time, "monotonic", return_value=100):
        ui.receive("announce", snapshot(destination_stamp="pending"))
    assert "pending 0:00" in ui.status["text"] and "several minutes" in ui.guide["text"]
    with patch.object(app.time, "monotonic", return_value=225):
        ui.receive("status", dict(snapshot(destination_stamp="pending"), connected=False))
    assert ui.status["text"] == "Waiting for interface  ·  Local stamp pending 2:05"
    ui.receive("status", snapshot(destination_stamp="ready"))
    assert ui.status["text"] == "Interface online  ·  Local stamp ready"
    assert "ask them to announce" in ui.guide["text"]
    ui.receive("status", snapshot())
    assert ui.status["text"] == "Interface online" and not ui.backend.calls


def unverified_rows_never_show():
    held = row(OTHER, "Unverified text", state="pending")  # in case an engine ever lists a held message
    ui = connected(row(PEER, "Verified"), held, pending_verification=1)
    assert ui.contacts == [PEER] and OTHER not in ui.unread
    assert not any(OTHER[:7] in entry for entry in ui.recent.get(0, "end"))
    ui.to_address.set(OTHER)
    assert "Unverified text" not in shown(ui)


def acknowledgement_wording_is_kept():
    """The six agreed labels, in the conversation and in Saved messages. The engine's words are never shown raw,
    and a state this build does not know is called unknown."""
    labels = dict(queued="Queued · awaiting confirmation", delivered=ACK, failed="Delivery failed",
                  unconfirmed="Delivery unconfirmed", relayed="Status unknown")
    assert app.STATES == dict(list(labels.items())[:4], received="Received")
    ui = connected(row(PEER, "Their reply"), *(row(PEER, f"Mine {state}", outgoing=True, state=state)
                                               for state in labels))
    ui.to_address.set(PEER)
    lines = shown(ui).splitlines()
    assert lines[0].startswith("Peer    ") and lines[0].endswith("    Received") and "Recipient    " not in shown(ui)
    for (state, label), head, text in zip(labels.items(), lines[2::2], lines[3::2]):
        assert head.startswith("You    ") and head.endswith("    " + label) and text == f"Mine {state}", head
    assert [app.shown_state(odd) for odd in (None, 7, ["queued"], "", "QUEUED")] == ["Status unknown"] * 5
    assert not any(head.endswith(tuple("    " + raw for raw in (*labels, "received"))) for head in lines[0::2])


def polling_requests_status_only():
    ui = connected(pending_verification=3, expired_unverified=1)
    for _ in range(3):
        ui.next_status = 0
        ui.respond()
        ui.receive("status", snapshot(pending_verification=3, expired_unverified=1))
    assert ui.backend.calls == [("status", ())] * 3


def sending(text, *rows):
    ui = connected(*rows)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", text)
    ui.send()
    assert ui.pending == "send"
    return ui, ui.backend


def closing_without_losses_asks_nothing():
    ui = app.Desktop(Widget())
    ui.close()  # never connected
    assert ui.closed and not ui.prompt
    ui = connected(row(PEER, "Hello"))
    engine = ui.backend
    ui.close()
    assert not ui.prompt and engine.calls == [("shutdown", ())] and ui.stopping and ui.status["text"] == "Closing…"
    assert ui.body["state"] == ui.recipient["state"] == ui.send_button["state"] == "disabled"
    ui.close()
    assert engine.calls == [("shutdown", ())] and ui.hint["text"].startswith("Still closing")
    ui.receive("status", snapshot())  # a late reply must not re-enable anything
    assert ui.send_button["state"] == ui.share["state"] == ui.body["state"] == "disabled"
    engine.events.put(("shutdown", dict(ok=True)))
    ui.respond()
    assert not ui.closed  # answered, but the worker has not exited yet
    engine.alive = False
    ui.respond()
    assert ui.closed and not engine.signals and engine.calls == [("shutdown", ())]
    # Closing while still connecting. The engine never started, so there is nothing to save.
    ui = app.Desktop(Widget())
    ui.backend = engine = Engine()
    ui.close()
    engine.events.put(("start", dict(ok=False, error="Cannot connect.")))
    engine.alive = False
    ui.respond()
    assert ui.closed and engine.calls == [("shutdown", ())]
    # The worker dies while still connecting. No session started, so no history is at stake.
    ui = app.Desktop(Widget())
    ui.backend = engine = Engine()
    ui.close()
    engine.events.put(("exit", dict(error="Messaging stopped. Check your profile and restart.")))
    engine.alive = False
    ui.respond()
    assert not ui.closed and ui.hint["text"] == "Messaging ended without confirming a clean stop."


def failed_start_is_reaped_without_blocking_tk():
    for close_at in ("before", "after", "never"):
        ui = app.Desktop(Widget())
        ui.custom.set(True)
        ui.name.insert(0, "Local")
        engine = Engine()
        profile_file()
        with patch.object(app, "Backend", return_value=engine), asked():
            ui.start()
        assert ui.session_custom and engine.calls[0][1][1:3] == ("", 0)
        ui.custom.set(False)  # User changes setup while the worker is still connecting.
        if close_at == "before":
            ui.close()
        engine.events.put(("start", dict(ok=False, error="Cannot connect.")))
        ui.respond()
        assert ui.stopping and not ui.closed and ui.connect["state"] == "disabled"
        if close_at == "after":
            ui.close()
        engine.alive = False
        ui.respond()
        assert not ui.closed and not ui.stopping and ui.backend is None
        assert app.RADIO_UNKNOWN in ui.hint["text"]
        if close_at == "never":
            assert ui.hint["text"].startswith("Cannot connect.")
            assert ui.status["text"] == "Setup" and ui.connect["state"] == "normal"
        else:
            assert ui.status["text"] == "Stopped"
            # Direct keeps what the failed USB start said of the radio. Private says what it always said.
            assert ui.hint["text"] == ("Cannot connect. " if app.MODE == "direct" else "") + app.RADIO_UNKNOWN
        ui.close()
        assert ui.closed


def cancel_keeps_draft_recipient_polling_and_session():
    ui = connected(row(PEER, "Hello"))
    engine = ui.backend
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Unsent reply")
    ui.body.focus_set()
    ui.close()
    box = ui.prompt
    assert box and ui.prompt_text["text"] == "• The draft in the message box will be discarded."
    assert Widget.focus is ui.prompt_keep and not engine.calls
    ui.body.focus_set()
    ui.close()  # a second close shows the same question and focuses the safe choice again
    assert ui.prompt is box and Widget.focus is ui.prompt_keep and not engine.calls
    ui.respond()  # status polling continues and interrupting updates reach the question
    assert engine.calls == [("status", ())]
    engine.events.put(("status", snapshot(row(PEER, "Hello"), pending_verification=2)))
    ui.respond()
    assert "2 unverified incoming messages held in memory" in ui.prompt_text["text"] and ui.held == 2
    ui.prompt_keep.invoke()
    assert not ui.prompt and Widget.focus is ui.body and draft(ui) == "Unsent reply" and ui.recipient.get() == PEER
    assert ui.backend is engine and not ui.stopping and ui.send_button["state"] == "normal"
    assert ("shutdown", ()) not in engine.calls
    ui.next_status = 0
    ui.respond()
    assert engine.calls == [("status", ())] * 2
    # A close from the taskbar while minimized restores the window, so the question can be seen.
    shown = []
    ui.root.state, ui.root.deiconify = (lambda: "iconic"), (lambda: shown.append(True))
    ui.close()
    assert ui.prompt and shown == [True]


def queued_and_in_flight_sends_are_named():
    ui, engine = sending("On its way")
    ui.close()
    text = ui.prompt_text["text"]
    assert "still being sent" in text and "draft" not in text and ("shutdown", ()) not in engine.calls
    # The send finishes during the question. LXMF now holds it in memory only.
    engine.events.put(("send", snapshot(row(PEER, "On its way", outgoing=True, state="queued"))))
    ui.respond()
    assert not draft(ui) and Widget.focus is ui.prompt_keep
    assert ui.prompt_text["text"].startswith("• 1 outgoing message is still queued. Closing stops delivery")
    ui.prompt_close.invoke()
    ui.prompt_close.invoke()  # a second press launches nothing
    assert engine.calls.count(("shutdown", ())) == 1 and not ui.prompt
    engine.events.put(("shutdown", dict(ok=True)))
    engine.alive = False
    ui.respond()
    assert ui.closed


def send_answered_during_close_stays_visible():
    warning = "Send status may be incomplete. Check the conversation before resending."
    for rejected in (True, False):
        ui, engine = sending("Needs a path")
        ui.close()
        ui.prompt_close.invoke()
        engine.events.put(("send", dict(ok=False, error="Path requested. Ask the recipient to announce, then retry.")
                           if rejected else snapshot(row(PEER, "Needs a path", outgoing=True, state="unconfirmed"),
                                                     warning=warning)))
        ui.respond()
        assert ui.body["state"] == ui.send_button["state"] == "disabled"
        assert draft(ui) == ("Needs a path" if rejected else "")
        engine.events.put(("shutdown", dict(ok=True)))
        engine.alive = False
        ui.respond()
        assert not ui.closed and ui.backend is None and ui.status["text"] == "Stopped"
        assert ui.send_button["state"] == ui.share["state"] == "disabled" and ui.body["state"] == "normal"
        if not rejected:  # an uncertain handoff is reported, and there is nothing left to discard
            assert ui.hint["text"] == warning and not draft(ui)
            ui.close()
            assert ui.closed
            continue
        assert ui.hint["text"] == ("The last message was not sent: Path requested. Ask the recipient to announce, "
                                   "then retry. Its text was kept in the message box.")
        assert draft(ui) == "Needs a path" and Widget.focus is ui.body
        ui.close()  # the draft is offered again before anything discards it
        assert ui.prompt_text["text"] == "• The draft in the message box will be discarded."
        ui.prompt_close.invoke()
        assert ui.closed


def stalled_shutdown_is_bounded_and_reported():
    for custom, dies in ((False, False), (True, False), (False, True)):
        ui, engine = sending("Maybe sent", row(PEER, "Hello"))
        ui.session_custom = custom
        ui.custom.set(not custom)  # the submitted mode must determine the warning
        with patch.object(app.time, "monotonic", return_value=1000):
            ui.close()
            ui.prompt_close.invoke()
        for now, signals in ((1009.9, []), (1010, [0]), (1011.9, [0]), (1012, [0, 1])):
            with patch.object(app.time, "monotonic", return_value=now):
                ui.respond()
                if now == 1011.9:
                    ui.close()
                    assert "within 3 seconds" in ui.hint["text"]
            assert engine.signals == signals and not ui.closed and ui.stopping, now
            if dies:
                engine.alive = False
                engine.events.put(("exit", dict(error="Messaging stopped. Check your profile and restart.")))
                break
        with patch.object(app.time, "monotonic", return_value=1010.1 if dies else 1014):
            ui.respond()
        text = ui.hint["text"]
        assert not ui.closed and not ui.stopping and ui.backend is None and ui.status["text"] == "Stopped"
        assert text.startswith("Messaging ended without confirming a clean stop. Recent history may not be saved.")
        assert app.SEND_UNKNOWN in text and "not sent" not in text
        assert ("(4242) or a job it started has not exited" in text) != dies and ("radio" in text) == custom
        assert "standby" not in text and draft(ui) == "Maybe sent" and ui.body["state"] == "normal"
        assert ui.send_button["state"] == ui.share["state"] == "disabled"
        assert engine.calls.count(("shutdown", ())) == 1


def failed_shutdown_is_reported():
    ui = connected(row(PEER, "Hello"))
    engine = ui.backend
    ui.receive("status", dict(ok=False, error="Cannot save history. Check free space and profile permissions."))
    ui.close()
    assert "The last status check failed: Cannot save history." in ui.prompt_text["text"]
    ui.prompt_keep.invoke()
    ui.receive("status", snapshot(row(PEER, "Hello")))  # storage recovered
    assert not ui.losses()
    ui.receive("status", dict(ok=False, error="Cannot save history. Check free space and profile permissions."))
    ui.close()
    ui.prompt_close.invoke()
    error = "Stopped with unsaved history. Check storage before restarting."
    engine.events.put(("shutdown", dict(ok=False, error=error)))
    engine.alive = False
    ui.respond()
    assert not ui.closed and ui.hint["text"].startswith(error) and "resend anything missing" in ui.hint["text"]
    assert ui.status["text"] == "Stopped" and not ui.losses()
    ui.close()
    assert ui.closed


def a_session_lost_while_history_is_not_saved_says_what_may_be_missing():
    # Arrivals are acknowledged to their sender before they are saved. Ended unasked, they are gone unseen.
    failed = "Cannot save history. Check free space and profile permissions."
    for failing in (True, False):
        ui = connected(row(PEER, "Hello"), row(PEER, "Sent", outgoing=True, state="queued"))
        if failing:
            ui.receive("status", dict(ok=False, error=failed))
        lost(ui)
        text = ui.hint["text"]
        assert text.startswith("Messaging ended without confirming a clean stop."), text
        assert (f"The last status check failed: {failed}" in text) == failing, text
        assert ("Ask contacts to resend anything missing." in text) == failing
        assert ("Recent history may not be saved. Reconnect or restart Messenger" in text) != failing
        assert "1 queued message now shows as Delivery unconfirmed." in text and ui.again["state"] == "normal"
        assert not ui.history_error


UNSAVED = "Cannot save history. Check free space and profile permissions."


def memory(*rows, **more):
    """A failed status check of an engine that keeps verified rows in memory while history cannot be saved."""
    return dict(ok=False, error=UNSAVED, history="unsaved", messages=list(rows), **more)


UNSURE = (" Messages marked Save not confirmed may be held only in memory until a save succeeds. Send and Retry wait "
          "until then.")


def read_back(*pairs):
    """The optional local history_rows of a newer engine: each listed row with what reading saved history back
    found for it."""
    return dict(version=1, by_id={m["id"]: dict(state=m["state"], storage=token) for m, token in pairs})


def a_message_held_only_in_memory_can_be_read_until_history_is_saved():
    """While history cannot be saved, a failed status check can still carry the verified rows the engine holds in
    memory. They are shown under one warning, each one new or changed since the last saved view marked Save not
    confirmed: a failed save alone does not say which of them it lost.
    The draft stays, nothing can be sent or retried, and closing stays possible. Once a check succeeds, each row
    is shown once and unmarked, and Send works again."""
    hello, sent = row(PEER, "Hello"), mine("queued", "Sent before the disk filled")
    unsure = mine("unconfirmed", "Unconfirmed earlier", retry=1767225600.25)
    ui = connected(hello, sent, unsure)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    arrived, proved, other = row(PEER, "Arrived while full"), dict(sent, state="delivered"), row(OTHER, "Elsewhere")
    held = (hello, proved, unsure, arrived, other)
    ui.receive("status", memory(*held))
    with patch.object(ui.transcript, "delete", wraps=ui.transcript.delete) as redrawn:
        ui.receive("status", memory(*held))  # every later check while the disk stays full
    assert not redrawn.called  # the same view is not drawn again
    text = shown(ui)
    assert text.count("Arrived while full") == 1 and text.count("Save not confirmed") == 2, text
    assert f"Peer    {app.when(arrived['timestamp'])}    Received · Save not confirmed\nArrived while full" in text
    assert f"{ACK} · Save not confirmed\nSent before the disk filled" in text  # a late proof, perhaps unsaved
    assert ui.hint["text"] == UNSAVED + UNSURE and ui.hint["fg"] == app.ERROR
    assert ui.status["text"] == "Interface status unknown" and OTHER in ui.unread
    assert ui.send_button["state"] == ui.retry_button["state"] == ui.share["state"] == "disabled"
    ui.send_button.invoke()
    ui.retry_button.invoke()
    assert not ui.backend.calls and draft(ui) == "Kept draft" and ui.body.editable()
    ui.close()  # closing stays possible and says what is at stake
    assert f"The last status check failed: {UNSAVED}" in ui.prompt_text["text"]
    ui.prompt_keep.invoke()
    ui.receive("status", snapshot(*held))  # a save succeeded
    text = shown(ui)
    assert "not confirmed" not in text and text.count("Arrived while full") == text.count("Hello") == 1, text
    assert not ui.hint["text"] and ui.send_button["state"] == "normal" and draft(ui) == "Kept draft"
    ui.send_button.invoke()
    assert sends(ui) == [("send", (PEER, "Kept draft"))]


def a_close_question_says_what_only_memory_holds_and_is_withdrawn_when_that_changes():
    """While history cannot be saved, a first-contact draft refused for its missing route keeps its notice, even when
    another conversation is chosen. The close question says that messages marked Save not confirmed may be held
    only in memory and how closing can lose them. A failure that begins, an arrival or a late proof under the open
    question withdraws it: Close anyway never acts on what it no longer describes, and the draft, the notice and closing
    stay. A check that changes nothing, or one that saves, leaves it open. Once messaging has ended with such
    messages, closing the window says that it takes them with it."""
    hello, sent = row(PEER, "Hello"), mine("queued", "Sent before the disk filled")
    ui = connected(hello, sent)
    ui.to_address.set(OTHER)
    ui.body.insert("1.0", "Kept draft")
    ui.send_button.invoke()
    ui.receive("send", dict(ok=False, error="Path requested.", path_peer=OTHER, path_state="missing_path"))
    assert ui.guide["text"] == app.NO_ROUTE and draft(ui) == "Kept draft"
    ui.close()
    assert ui.prompt and app.UNSURE_HELD not in ui.prompt_text["text"]  # the draft and the queued message only
    arrived, proved, later = row(PEER, "Arrived while full"), dict(sent, state="delivered"), row(PEER, "Arrived later")
    ui.receive("status", memory(hello, sent, arrived))
    assert not ui.prompt  # the failure began, with an arrival, under the open question
    ui.recent.selection_set(ui.contacts.index(PEER))
    ui.select(None)  # the arrival's conversation, chosen while the draft is kept
    assert ui.hint["text"] == "Clear or send the current draft before switching conversations."
    assert ui.guide["text"] == app.NO_ROUTE and app.address(ui.to_address.get()) == OTHER
    ui.close()
    question = ui.prompt_text["text"]
    assert f"The last status check failed: {UNSAVED}" in question and "• " + app.UNSURE_HELD in question, question
    ui.receive("status", memory(hello, sent, arrived))
    assert ui.prompt  # nothing changed
    for change in (memory(hello, sent, arrived, later), memory(hello, proved, arrived, later)):
        ui.receive("status", change)
        assert not ui.prompt and ui.backend.calls == [("send", (OTHER, "Kept draft"))], change
        assert draft(ui) == "Kept draft" and ui.guide["text"] == app.NO_ROUTE, change
        assert ui.hint["text"] == UNSAVED + UNSURE, change
        ui.close()
        assert ui.prompt and app.UNSURE_HELD in ui.prompt_text["text"], change
    ui.receive("status", snapshot(hello, proved, arrived, later))  # saved under the open question
    ui.update_prompt()
    assert ui.prompt and ui.prompt_text["text"] == "• The draft in the message box will be discarded."
    ui.prompt_keep.invoke()
    ui.receive("status", memory(hello, proved, arrived, later, row(PEER, "Arrived last")))
    lost(ui)
    ui.close()
    assert ui.prompt_text["text"] == "• The draft in the message box will be discarded.\n• " + app.UNSURE_LOST
    ui.prompt_keep.invoke()
    assert reconnect(ui)  # a new engine never held them
    ui.close()
    assert ui.prompt and ui.prompt_text["text"].endswith("• " + app.UNSURE_LOST), ui.prompt_text["text"]
    ui = connected(hello)  # an older engine's failure, without rows, also withdraws an open question
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    ui.close()
    ui.receive("status", dict(ok=False, error=UNSAVED))
    assert not ui.prompt and "Messages marked" not in "\n".join(ui.losses())


def a_send_answered_with_a_warning_is_not_taken_for_saved_history():
    """The engine answers a send whose own refresh failed with the rows of that moment and a warning. A receipt
    that arrived during the handoff and could not be saved can be among them. The next check that holds it only in
    memory, and does not say what reading history back found, still marks it Save not confirmed, and nothing can be
    sent until a check succeeds. An answer that says nothing of
    history, as an older engine's, marks each row that changed since saved history Save not confirmed."""
    hello, sent = row(PEER, "Hello"), mine("queued", "Sent before the disk filled")
    ui = connected(hello, sent)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Next")
    ui.send_button.invoke()
    proved, new = dict(sent, state="delivered"), mine("queued", "Next")
    warning = "Send status may be incomplete. Check the conversation before resending."
    ui.receive("send", snapshot(hello, proved, new, warning=warning))
    assert ui.hint["text"] == warning and ui.send_button["state"] == "disabled"
    text = shown(ui)
    assert f"{ACK} · Save not confirmed\nSent before the disk filled" in text, text
    assert text.count("Save not confirmed") == 2 and "Hello" in text, text  # the proof and the new row
    ui.receive("status", memory(hello, proved, new))
    text = shown(ui)
    assert f"{ACK} · Save not confirmed\nSent before the disk filled" in text, text
    assert ui.hint["text"] == UNSAVED + UNSURE and ui.send_button["state"] == "disabled"
    ui.receive("status", snapshot(hello, proved, new))  # saved
    assert "not confirmed" not in shown(ui) and ui.send_button["state"] == "normal"


def rows_that_cannot_be_trusted_never_replace_the_last_view():
    """Only well-formed rows of this session's address stand in for saved history. An older engine's failed check,
    unverified history, missing or malformed rows, an ID that names another message, or an answer for another
    address leave the last view as it was, under the engine's own error."""
    hello, fresh = row(PEER, "Hello"), row(PEER, "Not to be shown")
    unverified = "History could not be verified. Check storage and reopen Messenger."
    cases = [dict(ok=False, error=UNSAVED), dict(ok=False, error=UNSAVED, history="unsaved"),
             dict(ok=False, error=unverified, history="unverified", messages=[hello, fresh]),
             dict(memory(hello, fresh), history="Unsaved"), dict(memory(hello), messages={"rows": [hello, fresh]}),
             memory(hello, fresh, address=OTHER), memory(hello, "not a row"), memory(hello, fresh, fresh),
             memory(dict(hello, text="Another message under its ID"), fresh),
             memory(*[row(PEER, f"Row {n}") for n in range(201)])]
    cases += [memory(hello, dict(fresh, **change)) for change in (
        dict(id="1"), dict(id=hello["id"]), dict(id=fresh["id"][:-1] + "A"), dict(peer=ME[:-1]), dict(peer=PEER.upper()),
        dict(state="queued"), dict(outgoing="no"), dict(text=None), dict(timestamp=1.5), dict(timestamp=True),
        dict(peer=None), dict(peer=""), dict(text=" "), dict(text="a" * 2049), dict(timestamp=-1),
        dict(text="a\0b"), dict(retry_ts=1.0))]
    for case in cases:
        ui = connected(hello)
        ui.to_address.set(PEER)
        before = shown(ui)
        ui.receive("status", case)
        assert shown(ui) == before and ui.messages == [hello], case
        assert ui.hint["text"] == case["error"] and ui.send_button["state"] == "disabled", case


def a_question_answered_while_history_is_not_saved_sends_nothing():
    """Retry same message? answered after a failed save arrived under it sends nothing. If messaging then ends
    unasked, what was held only in memory stays readable and marked until the next session's own history replaces
    it, which no longer has it."""
    hello, unsure = row(PEER, "Hello"), mine("unconfirmed", "Unconfirmed earlier", retry=1767225600.25)
    ui = connected(hello, unsure)
    ui.to_address.set(PEER)
    arrived = row(PEER, "Arrived while full")
    with patch.object(app, "review", side_effect=lambda *a, **k: ui.receive("status", memory(hello, unsure, arrived))
                      or True) as ask:
        ui.retry_button.invoke()
        ask.assert_called_once()
    assert not sends(ui) and ui.hint["text"].startswith("Send status changed") and "Arrived while full" in shown(ui)
    lost(ui)
    text = ui.hint["text"]
    assert f"The last status check failed: {UNSAVED}" in text and "Ask contacts to resend anything missing." in text
    assert "Received · Save not confirmed\nArrived while full" in shown(ui)
    engine = reconnect(ui)
    engine.events.put(("start", snapshot(hello, unsure)))
    ui.respond()
    assert "Arrived while full" not in shown(ui) and "not confirmed" not in shown(ui) and not sends(ui)


def engine_exit_during_question():
    ui, engine = sending("In flight", row(PEER, "Hello"))
    ui.close()
    assert ui.prompt
    with patch.object(app.time, "monotonic", return_value=1000):
        ui.receive("exit", dict(error="Messaging stopped. Check your profile and restart."))
    # The question gives way. The text can be copied at once, but nothing is reported or enabled yet.
    assert not ui.prompt and ui.stopping and ui.backend is engine and ui.status["text"] == "Stopping…"
    assert ui.hint["text"] == "Messaging stopped unexpectedly. Waiting for its processes to end…"
    assert draft(ui) == "In flight" and ui.body["state"] == "normal" and ui.send_button["state"] == "disabled"
    engine.alive = False
    with patch.object(app.time, "monotonic", return_value=1000.2):
        ui.respond()
    text = ui.hint["text"]
    assert ui.backend is None and not ui.stopping and ui.status["text"] == "Stopped" and not engine.signals
    assert text == ("Messaging ended without confirming a clean stop. Recent history may not be saved. "
                    "Reconnect or restart Messenger and check your conversations.")
    assert app.SEND_UNKNOWN in banner(ui) and "radio" not in banner(ui) and Widget.focus is ui.body
    assert draft(ui) == "In flight" and ui.body["state"] == "normal" and ui.send_button["state"] == "disabled"
    ui.close()
    assert ui.prompt_text["text"] == "• The draft in the message box will be discarded."
    ui.prompt_keep.invoke()
    assert not ui.closed and draft(ui) == "In flight"
    ui.close()
    ui.prompt_close.invoke()
    assert ui.closed and ("shutdown", ()) not in engine.calls


def unexpected_exit_while_connecting_returns_to_setup():
    for custom, lingers in ((True, False), (False, False), (True, True)):
        ui = app.Desktop(Widget())
        ui.name.insert(0, "Local")
        ui.host.insert(0, "127.0.0.1")
        ui.custom.set(custom)
        engine = Engine()
        profile_file()
        with patch.object(app, "Backend", return_value=engine), patch.object(app.time, "monotonic", return_value=50), \
                asked():
            ui.start()
            ui.custom.set(not custom)  # a stale toggle while the worker is still starting
            engine.events.put(("exit", dict(error="Messaging stopped. Check your profile and restart.")))
            ui.respond()
        assert ui.stopping and ui.status["text"] == "Stopping…" and ui.connect["state"] == "disabled"
        assert ui.hint["text"].startswith("Messaging stopped unexpectedly") and len(engine.calls) == 1
        ui.start()  # nothing new starts while the failed session may still hold the profile
        assert ui.backend is engine and len(engine.calls) == 1
        if lingers:  # the worker, or jobs it forked, never end
            for now in (53, 55, 57):
                with patch.object(app.time, "monotonic", return_value=now):
                    ui.respond()
            text = ui.hint["text"]
            assert engine.signals == [0, 1] and ui.backend is None and ui.status["text"] == "Stopped"
            assert text.startswith(app.STARTUP_EXIT) and app.RADIO_UNKNOWN in text
            assert "(4242) or a job it started has not exited" in text and "before restarting" in text
            assert ui.connect["state"] == "disabled" and "standby" not in text
            continue
        engine.alive = False
        with patch.object(app.time, "monotonic", return_value=50.2):
            ui.respond()
        # Setup again, with the reason and the mode that actually ran. Nothing retries by itself.
        assert ui.backend is None and not engine.signals and len(engine.calls) == 1
        assert ui.status["text"] == "Setup" and ui.connect["state"] == "normal"
        assert ui.hint["text"] == app.STARTUP_EXIT + (" " + app.RADIO_UNKNOWN if custom else "")
        follow = Engine()
        with patch.object(app, "Backend", return_value=follow), asked():
            ui.connect.invoke()
        assert follow.calls[0][1][1:3] == (("127.0.0.1", 4242) if custom else ("", 0))
        assert ui.session_custom != custom and ui.connect["state"] == "disabled"
        ui.receive("start", snapshot())
        assert ui.address == ME and ui.inbox.manager == "pack" and not ui.stopping
    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.host.insert(0, "127.0.0.1")
    engine = Engine()
    with patch.object(app, "Backend", return_value=engine), patch.object(app.time, "monotonic", return_value=50):
        ui.start()
        ui.receive("exit", dict(error="Messaging stopped. Check your profile and restart."))
        ui.close()  # a close while the failed session ends supersedes returning to Setup
    assert ui.hint["text"].startswith("Still closing") and not ui.closed
    engine.alive = False
    with patch.object(app.time, "monotonic", return_value=50.2):
        ui.respond()
    assert ui.closed and engine.calls == [("start", engine.calls[0][1])] and not engine.signals


def unexpected_exit_reaps_jobs_and_marks_queued_rows():
    for jobs_outlive_worker in (False, True):
        sent = row(PEER, "Queued reply", outgoing=True, state="queued")
        ui = connected(row(PEER, "Hello"), sent, row(PEER, "Earlier", outgoing=True, state="delivered"))
        engine = ui.backend
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Unsent words")
        assert "    Queued · awaiting confirmation\nQueued reply" in shown(ui)
        with patch.object(app.time, "monotonic", return_value=100):
            ui.receive("exit", dict(error="Messaging stopped. Check your profile and restart."))
        assert ui.stopping and ui.share["state"] == ui.send_button["state"] == "disabled"
        if jobs_outlive_worker:  # the worker is gone, but stamp jobs it forked still hold the profile
            engine.proc = types.SimpleNamespace(pid=4242, is_alive=lambda: False)
            for now, signals in ((109.9, []), (110, [0])):
                with patch.object(app.time, "monotonic", return_value=now):
                    ui.respond()
                assert engine.signals == signals and ui.stopping, now
        engine.alive = False
        with patch.object(app.time, "monotonic", return_value=110.1):
            ui.respond()
        text = ui.hint["text"]
        assert ui.backend is None and ui.status["text"] == "Stopped" and Widget.focus is ui.body
        assert "Reconnect or restart Messenger and check your conversations." in text
        assert app.SEND_UNKNOWN not in text + banner(ui) and ui.again["state"] == "normal"
        assert "1 queued message now shows as Delivery unconfirmed. Delivery attempts stopped. Check with the recipient " \
               "before resending." in text
        assert "The last message was not sent. Its text was kept in the message box." in text
        assert not any(word in text + banner(ui) for word in ("has not exited", "radio", "standby"))
        assert "awaiting" not in shown(ui) and "    Delivery unconfirmed\nQueued reply" in shown(ui) and ACK in shown(ui)
        assert draft(ui) == "Unsent words" and ui.body["state"] == ui.recipient["state"] == "normal"
        assert ui.recipient.get() == PEER and ui.send_button["state"] == ui.share["state"] == "disabled"
        assert ("shutdown", ()) not in engine.calls and ("send", (PEER, "Unsent words")) not in engine.calls


def queued_outcome_after_failed_stop():
    for alive in (False, True):
        ui = connected(row(PEER, "Earlier", outgoing=True, state="queued"))
        ui.to_address.set(PEER)
        ui.close()
        ui.prompt_close.invoke()
        ui.answer = dict(ok=False, error="Stopped with unsaved history.")
        ui.finish(alive)
        note = ui.hint["text"]
        assert note.startswith("Stopped with unsaved history.") and "    Delivery unconfirmed\n" in shown(ui)
        assert ("Delivery attempts stopped." in note) == (not alive)
        assert ("Delivery attempts may still be active." in note) == alive


def reaped_worker_id_is_never_retargeted():
    backend = object.__new__(app.Backend)
    backend.proc = types.SimpleNamespace(pid=4242, is_alive=lambda: False)
    backend.session = True
    with patch.object(app.os, "killpg", create=True) as signal_group, \
            patch.object(app.os, "getpgid", create=True, return_value=4242):
        # A live process with this number after we reaped the worker means PID reuse.
        assert not backend.running()
        backend.end(1)
        signal_group.assert_called_once_with(4242, 0)


def close_waits_for_an_open_confirmation():
    ui = connected()
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Reply draft")
    ui.to_address.set(OTHER)

    def close_meanwhile(*args, **kwargs):  # the window manager delivers a close during Recipient changed
        ui.close()
        assert not ui.prompt and not ui.stopping and ui.hint["text"].startswith("Answer the open question first")
        return False

    with patch.object(app.messagebox, "askyesno", side_effect=close_meanwhile) as ask:
        ui.send()
        ask.assert_called_once()
    assert not ui.asking and not ui.backend.calls and draft(ui) == "Reply draft"
    ui.close()
    assert ui.prompt and "draft" in ui.prompt_text["text"]


def reconnect_reuses_only_what_connect_submitted():
    ui = connected(row(PEER, "Hello"))
    first = ui.backend
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Unsent words")
    ui.body.focus_set()
    ui.next_status = 0
    ui.respond()  # this status check is still unanswered when the engine ends
    assert ui.polling and not banner(ui)
    for field, more in ((ui.name, " Other"), (ui.host, ".example"), (ui.port, "9")):
        field.insert(0, more)  # the hidden form no longer matches what was submitted
    lost(ui)
    assert "Local, TCP host 127.0.0.1, port 4242." in banner(ui) and ui.again["state"] == "normal"
    assert ui.send_button["state"] == ui.share["state"] == "disabled" and Widget.focus is ui.body
    with patch.object(app, "Backend") as made:  # nothing starts until Reconnect is chosen, and never the form
        for _ in range(3):
            ui.respond()
        ui.start()
        made.assert_not_called()
    engine = reconnect(ui)
    assert engine.calls == [SUBMITTED] and ui.status["text"] == "Reconnecting…" and ui.again["state"] == "disabled"
    assert reconnect(ui) is None and ui.backend is engine  # a second activation starts nothing
    ui.next_status = 0
    first.events.put(("status", snapshot(row(OTHER, "Late"))))  # late answers stay with the old worker
    first.events.put(("exit", LOST))
    ui.respond()
    assert engine.calls == [SUBMITTED] and not ui.stopping and OTHER not in ui.unread  # and no early status check
    engine.events.put(("start", snapshot(row(PEER, "Hello"))))
    ui.respond()
    assert ui.address == ui.my_id.get() == ME and not banner(ui) and not ui.announced
    assert ui.hint["text"].startswith("Messaging runs again") and ui.hint["fg"] == app.ACCENT
    assert draft(ui) == "Unsent words" and ui.recipient.get() == PEER and Widget.focus is ui.body
    # Status checks run again. Nothing was sent or announced, and the kept draft goes only when the user sends it.
    assert engine.calls == [SUBMITTED, ("status", ())] and ui.send_button["state"] == "normal"
    with patch.object(app.messagebox, "askyesno") as ask:
        ui.send_button.invoke()
        ask.assert_not_called()
    assert engine.calls[2:] == [("send", (PEER, "Unsent words"))]


def uncertain_send_survives_failed_reconnects():
    ui, _ = sending("Maybe sent", row(PEER, "Hello"))
    lost(ui)
    assert app.SEND_UNKNOWN in banner(ui) and app.SEND_UNKNOWN not in ui.hint["text"]
    for failure in ("answer", "exit", "spawn"):
        if failure == "spawn":
            with patch.object(app, "Backend", side_effect=OSError):
                ui.again.invoke()
            assert ui.hint["text"] == "Could not start the messaging process."
        else:
            engine = reconnect(ui)
            engine.events.put(("exit", LOST) if failure == "exit" else
                              ("start", dict(ok=False, error="This profile is already open or cannot be locked.")))
            with patch.object(app.time, "monotonic", return_value=200):
                ui.respond()
            assert ui.stopping and ui.again["state"] == "disabled" and reconnect(ui) is None
            engine.alive = False
            with patch.object(app.time, "monotonic", return_value=200.2):
                ui.respond()
            assert ui.hint["text"] == (app.STARTUP_EXIT if failure == "exit" else
                                       "This profile is already open or cannot be locked.")
            assert engine.calls == [SUBMITTED] and not engine.signals
        # Each failure leaves the same safe state, with the warning, the draft, the identity and another try.
        assert ui.backend is None and ui.status["text"] == "Stopped" and ui.again["state"] == "normal"
        assert app.SEND_UNKNOWN in banner(ui) and draft(ui) == "Maybe sent" and ui.recipient.get() == PEER
        assert ui.my_id.get() == ME and ui.body["state"] == "normal" and ui.send_button["state"] == "disabled"
    engine = reconnect(ui)
    engine.events.put(("start", snapshot(row(PEER, "Hello"))))
    ui.respond()
    ui.receive("status", dict(ok=False, error="Cannot check status."))  # a later error replaces the hint only
    assert app.SEND_UNKNOWN in banner(ui) and ui.again.manager == "" and draft(ui) == "Maybe sent"
    # A copy that the stopped engine had saved is named in the question, with the state the conversation shows.
    for agreed, answer, saved in ((False, None, "delivered"), (True, dict(ok=False, error="Path requested."), ""),
                                  (True, snapshot(row(PEER, "Maybe sent", outgoing=True, state="queued")), "")):
        kept = [row(PEER, "Maybe sent", outgoing=True, state=saved)] if saved else []
        ui.receive("status", snapshot(row(PEER, "Hello"), *kept))
        with patch.object(app.messagebox, "askyesno", return_value=agreed) as ask:
            ui.send_button.invoke()
            ask.assert_called_once()
            assert ask.call_args.args[0] == "Possible duplicate" and ask.call_args.kwargs["default"] == "no"
            assert "could not confirm whether this text was already handed to LXMF" in ask.call_args.args[1]
            assert (f"shows the same text as a message from you, marked {ACK}." in ask.call_args.args[1]) \
                == bool(saved)
        assert (ui.pending == "send") == agreed and app.SEND_UNKNOWN in banner(ui)
        if answer:
            ui.receive("send", answer)
    assert engine.calls.count(("send", (PEER, "Maybe sent"))) == 2 and not banner(ui) and not draft(ui)
    ui, engine = sending("Maybe sent")  # emptied while the lost session ends: said once, tied to no later text
    ui.receive("exit", LOST)
    ui.body.delete("1.0", "end")
    with patch.object(ui.body, "edit_modified", return_value=True):
        ui.draft_changed()
    engine.alive = False
    ui.respond()
    assert "earlier message" in ui.hint["text"] and "Reconnect uses" in banner(ui)
    assert "kept in the message box" not in ui.hint["text"]
    assert app.SEND_UNKNOWN not in banner(ui) and not ui.uncertain


def mine(state, text="Same", retry=None):
    """A message from you to PEER. With retry, the time an engine of the Direct 50 contract saves for a retry."""
    found = row(PEER, text, outgoing=True, state=state)
    if retry is not None:
        found["retry_ts"] = retry
    return found


def again(*rows, answer=True, line=""):
    """Send "Same" to PEER again over this history, with `line` left at the bottom by something earlier. Returns the
    window and both questions it could ask."""
    ui = connected(*rows)
    if line:
        ui.note(line, True)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Same")
    with patch.object(app.messagebox, "askyesno", return_value=answer) as yes, \
            patch.object(app.messagebox, "askretrycancel", return_value=answer) as retry:
        ui.send_button.invoke()
    return ui, yes, retry


def sends(ui):
    return [call for call in ui.backend.calls if call[0] == "send"]


def a_repeat_without_a_receipt_waits_retries_or_asks():
    """The same text to the same address again, as DIRECT50-CONTRACT has it. A queued copy waits. The one copy without
    an outcome is sent again under its own ID after Retry, if its engine saved it for that. Any other copy without an
    outcome is not sent again. Only copies that failed can become a new message, after Yes. Nothing else is asked."""
    copy = mine("unconfirmed", retry=1767225600.25)
    # A queued copy, even an older one, waits: nothing is asked or sent, and the draft stays.
    for rows in ([mine("queued")], [mine("queued"), mine("delivered")], [copy, mine("queued")]):
        ui, yes, retry = again(*rows)
        assert not yes.called and not retry.called and not sends(ui) and draft(ui) == "Same", rows
        assert ui.hint["text"] == app.REPEAT_WAIT and ui.hint["fg"] == app.ERROR and Widget.focus is ui.body
        assert ui.body.editable() and ui.recipient.get() == PEER
    # The one copy its engine can retry: Retry or Cancel, Cancel first, with the whole address. Retry sends its ID.
    for answer in (False, True):
        ui, yes, retry = again(mine("delivered"), row(OTHER, "Same", True, "unconfirmed"), copy,
                               mine("failed"), answer=answer, line=app.REPEAT_WAIT)  # about another text, earlier
        retry.assert_called_once()
        assert answer or not ui.hint["text"], "a line about another text outlives Cancel"
        title, question = retry.call_args.args
        assert title == "Retry same message?" and retry.call_args.kwargs["default"] == "cancel", retry.call_args
        assert "\n" + PEER in question and "may already have arrived" in question and "twice" in question
        assert "before messaging stopped" not in question and not yes.called and draft(ui) == "Same"
        assert sends(ui) == ([("send", (PEER, "Same", copy["id"]))] if answer else [])
    ui.receive("send", snapshot(dict(copy, state="queued")))
    assert not draft(ui) and ui.pending is None and ui.body.editable()
    # Any other copy without an outcome stays as it is: nothing is asked or sent, and the draft stays.
    unfit = [dict(copy, retry_ts=value) for value in (5, 0.0, -1.5, float("nan"), float("inf"), "1767225600.25",
                                                       None, True)]
    unfit += [mine("unconfirmed"), dict(copy, id="AB" * 32), dict(copy, id="ab" * 31), dict(copy, state="checking")]
    held = [[copy, dict(copy, id="cd" * 32)], [mine("unconfirmed"), mine("failed")],
            [mine("unconfirmed"), mine("delivered")],
            [mine("unconfirmed"), mine("delivered"), mine("failed"), mine("failed")],
            [copy, mine("delivered"), dict(copy, id="cd" * 32)]]
    for rows in [[one] for one in unfit] + held:
        ui, yes, retry = again(*rows)
        assert not yes.called and not retry.called and not sends(ui) and draft(ui) == "Same", rows
        assert ui.hint["text"] == app.REPEAT_HELD and ui.hint["fg"] == app.ERROR and Widget.focus is ui.body
    ui, yes, retry = again(copy, mine("delivered"))
    retry.assert_called_once()
    assert not yes.called and sends(ui) == [("send", (PEER, "Same", copy["id"]))]
    # Copies that all failed since the last acknowledged one can become a new message, after Yes. No is the default.
    for rows in ([mine("failed")], [mine("delivered"), mine("failed"), mine("failed")]):
        for answer in (False, True):
            ui, yes, retry = again(*rows, answer=answer, line=app.REPEAT_HELD)
            yes.assert_called_once()
            assert answer or not ui.hint["text"], "a line about another text outlives No"
            assert yes.call_args.args[0] == "Possible duplicate" and yes.call_args.kwargs["default"] == "no"
            assert f"marked {app.shown_state('failed')}. " in yes.call_args.args[1] and PEER in yes.call_args.args[1]
            assert not retry.called and sends(ui) == ([("send", (PEER, "Same"))] if answer else [])
            assert draft(ui) == "Same"
    # No unsettled copy and no subsequent failure allows an ordinary new message.
    for rows in ([], [mine("delivered")], [mine("failed"), mine("delivered")]):
        ui, yes, retry = again(*rows)
        assert not yes.called and not retry.called and sends(ui) == [("send", (PEER, "Same"))], rows
    rows = copy, mine("queued", "Waiting"), row(OTHER, "Other", outgoing=True, state="queued")
    ui = connected(*rows)
    for peer, text in ((PEER, "Other"), (OTHER, "Same"), (PEER, "Same "), (PEER, "same")):  # another text or address
        ui.to_address.set(peer)
        ui.body.delete("1.0", "end")
        ui.body.insert("1.0", text)
        with patch.object(app.messagebox, "askyesno") as yes, patch.object(app.messagebox, "askretrycancel") as retry:
            ui.send_button.invoke()
        assert not yes.called and not retry.called and ui.backend.calls[-1] == ("send", (peer, text))
        ui.receive("send", snapshot(*rows))
    # A receipt, another copy or a changed retry time while the question is open: nothing is sent.
    for kind, start, late in (("askretrycancel", copy, dict(copy, state="delivered")),
                              ("askretrycancel", copy, dict(copy, retry_ts=copy["retry_ts"] + 1)),
                              ("askretrycancel", copy, dict(copy, state="queued")),
                              ("askyesno", mine("failed"), dict(copy, state="queued"))):
        ui = connected(start)
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Same")
        changed = snapshot(*([start, late] if late["id"] != start["id"] else [late]))
        with patch.object(app.messagebox, kind, side_effect=lambda *_a, **_k: ui.receive("status", changed) or True):
            ui.send_button.invoke()
        assert not sends(ui) and draft(ui) == "Same", late
        assert ui.hint["text"].startswith("Send status changed") and ui.hint["fg"] == app.ERROR
    # A send lost when messaging stopped, whose copy the engine saved for retry: Retry names both.
    ui, engine = sending("Same")
    lost(ui)
    engine = reconnect(ui)
    engine.events.put(("start", snapshot(copy)))
    ui.respond()
    assert app.SEND_UNKNOWN in banner(ui)
    with patch.object(app.messagebox, "askretrycancel", return_value=True) as retry:
        ui.send_button.invoke()
    assert "before messaging stopped" in retry.call_args.args[1]
    assert engine.calls[-1] == ("send", (PEER, "Same", copy["id"]))


def an_answer_given_after_messaging_stopped_sends_nothing_and_says_so():
    """Retry same message? or Possible duplicate answered only after messaging stopped under it, as the package's own
    worker did in the lab: nothing is sent, the line says so beside what ended the session, and the next session asks
    again before anything is sent."""
    copy = mine("unconfirmed", retry=1767225600.25)
    for kind, rows, sent in (("askretrycancel", [copy], (PEER, "Same", copy["id"])),
                             ("askyesno", [mine("failed")], (PEER, "Same"))):
        ui = connected(*rows)
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Same")
        said, first = [], ui.backend
        with patch.object(app.messagebox, kind, side_effect=lambda *_a, **_k: said.append(lost(ui) and ui.hint["text"])
                          or True) as ask:
            ui.send_button.invoke()
            ask.assert_called_once()
        assert not first.calls and ui.backend is None and draft(ui) == "Same" and ui.recipient.get() == PEER, kind
        assert ui.hint["text"].startswith("Send status changed") and ui.hint["fg"] == app.ERROR, kind
        assert said[0].startswith("Messaging ended") and said[0] in banner(ui), kind
        engine = reconnect(ui)
        engine.events.put(("start", snapshot(*rows)))
        ui.respond()
        with patch.object(app.messagebox, kind, return_value=True) as ask:
            ui.send_button.invoke()
            ask.assert_called_once()  # the answer given to the stopped session is not reused
        assert sends(ui) == [("send", sent)], kind


def a_saved_message_is_retried_from_the_conversation_as_itself():
    """Retry unconfirmed… reviews the one message from you that its engine can send again under its own ID, without
    typing it again: the whole text and address, Retry or Cancel with Cancel first. It never replaces a draft,
    sends an edited copy or answers for a conversation that changed, and it is offered only for such a message."""
    copy = mine("unconfirmed", "Same\nsecond line", retry=1767225600.25)

    def press(ui, answer=False, during=None):
        def box(*args, **kw):
            if during:
                during(ui)
            return answer
        with patch.object(app, "review", side_effect=box) as review, \
                patch.object(app.messagebox, "askretrycancel") as old, patch.object(app.messagebox, "askyesno") as yes:
            ui.retry_button.invoke()
        assert not old.called and not yes.called
        return review

    def opened(*rows):
        ui = connected(*rows)
        ui.to_address.set(PEER)
        return ui

    # Empty message box: the whole message and address. Cancel, the default, sends nothing. Retry sends its ID.
    for answer in (False, True):
        ui = opened(mine("delivered", "Same\nsecond line"), copy, row(OTHER, "Same\nsecond line", True, "unconfirmed"))
        assert ui.retry_candidate() == copy and ui.retry_button.manager == "pack"
        review = press(ui, answer)
        (title, text), kw = review.call_args
        assert title == "Retry same message?" and (kw["yes"], kw["no"]) == ("Retry", "Cancel"), review.call_args
        assert text.endswith(f"Recipient:\n{PEER}\n\nMessage:\nSame\nsecond line") and "twice" in text
        assert sends(ui) == ([("send", (PEER, "Same\nsecond line", copy["id"]))] if answer else [])
        assert draft(ui) == "" and bool(ui.pending) == answer and not ui.hint["fg"] == app.ERROR
    # A draft, unrelated or one character away from the message: kept, nothing asked or sent. Send then sends
    # only what the box holds, as a new message: never the saved ID with other text.
    for kept in ("Unrelated draft", "Same\nsecond lime"):
        ui = opened(copy)
        ui.body.insert("1.0", kept)
        review = press(ui, True)
        assert not review.called and not sends(ui) and draft(ui) == kept and ui.hint["fg"] == app.ERROR
        with patch.object(app.messagebox, "askyesno") as yes, patch.object(app.messagebox, "askretrycancel") as retry:
            ui.send_button.invoke()
        assert not yes.called and not retry.called and sends(ui) == [("send", (PEER, kept))]
    # What can change while Retry same message? is open: a late proof, a stop, another conversation or a new
    # draft. Retry then sends nothing.
    late = (lambda ui: ui.receive("status", snapshot(dict(copy, state="delivered"))),
            lambda ui: ui.receive("status", snapshot(copy, mine("unconfirmed", "Same\nsecond line"))),
            lambda ui: setattr(ui, "connected", False),
            lambda ui: ui.to_address.set(OTHER),
            lambda ui: ui.body.insert("1.0", "typed meanwhile"))
    for during in late:
        ui = opened(copy)
        press(ui, True, during)
        assert not sends(ui) and ui.hint["text"].startswith("Send status changed") and ui.hint["fg"] == app.ERROR
    # Even whitespace belongs to the editor, including edits while the review was open.
    for before in (True, False):
        ui = opened(copy)
        def indent(window):
            window.body.insert("1.0", "  \n\t")
        if before:
            indent(ui)
        review = press(ui, True, None if before else indent)
        assert review.called != before and not sends(ui) and draft(ui) == "  \n\t"
    # This send came from history. The empty editor is not the retry action, even when a route appears.
    refusal = dict(ok=False, error="Path requested.", path_peer=PEER, path_state="missing_path")
    ui = opened(copy)
    press(ui, True)
    ui.receive("send", refusal)
    assert "no route" in ui.guide["text"] and "kept" not in ui.guide["text"] and not ui.draft_peer
    known = dict(path_peer=PEER, path_state="known")
    ui.receive("status", snapshot(copy, **known))
    assert "Retry unconfirmed" in ui.guide["text"] and "Send again" not in ui.guide["text"]
    assert not draft(ui) and len(sends(ui)) == 1
    press(ui, True)
    assert sends(ui) == [("send", (PEER, copy["text"], copy["id"]))] * 2
    ui.receive("send", snapshot(dict(copy, state="queued")))
    assert not ui.pending and not ui.route and not draft(ui)
    # A late proof leaves a different message eligible. Never point this user to that other ID.
    ui = opened(copy)
    press(ui, True)
    ui.receive("send", refusal)
    other = mine("unconfirmed", "Other", retry=1767225600.5)
    ui.receive("status", snapshot(dict(copy, state="delivered"), other, **known))
    assert ui.retry_candidate() == other and "Retry unconfirmed" not in ui.guide["text"]
    assert "Send again" not in ui.guide["text"] and len(sends(ui)) == 1
    ui.body.insert("1.0", "Typed")
    ui.send_button.invoke()
    ui.receive("send", refusal)
    ui.receive("status", snapshot(other, **known))
    assert ui.guide["text"] == app.ROUTE_KNOWN and draft(ui) == "Typed"
    # No claim that a saved retry is in the editor on a delayed answer, refusal at close, or worker exit.
    ui = opened(copy)
    press(ui, True)
    ui.receive("send", dict(refusal, path_until_monotonic=0))
    assert "Retry" in ui.hint["text"] and "kept" not in ui.hint["text"]
    ui = opened(copy)
    press(ui, True)
    ui.close()
    ui.prompt_close.invoke()
    ui.receive("send", refusal)
    assert refusal["error"] in ui.late_warning and "message box" not in ui.late_warning
    ui = opened(copy)
    press(ui, True)
    lost(ui)
    assert "retry" in ui.stopped and "message box" not in ui.stopped and not ui.uncertain
    # Offered only for a message its engine can retry, in the open conversation, and never while it cannot ask.
    for rows in ([mine("unconfirmed", "Same\nsecond line")], [copy, dict(copy, id="cd" * 32)], [dict(copy, state="queued")],
                 [copy, dict(mine("queued", "Same\nsecond line"))], [dict(copy, state="delivered")], [dict(copy, peer=OTHER)]):
        ui = opened(*rows)
        assert ui.retry_candidate() is None, rows
        review = press(ui, True)
        assert not review.called and not sends(ui), rows
    ui = opened(copy)
    ui.connected = False
    assert not press(ui, True).called and not sends(ui)
    # A worker restart: the engine reloads the row unconfirmed with its time, and Retry is offered again.
    ui = opened(dict(copy, state="queued"))
    assert ui.retry_candidate() is None
    lost(ui)
    assert not press(ui, True).called
    engine = reconnect(ui)
    ui.receive("start", snapshot(copy))
    assert engine and ui.retry_candidate() == copy
    press(ui, True)
    assert sends(ui) == [("send", (PEER, "Same\nsecond line", copy["id"]))]


def a_late_proof_never_makes_the_next_send_a_new_message_unasked():
    """As in Android Direct 55: once Send has found an earlier copy of this text to this address, to retry or to wait
    for, a proof that settles that copy later never lets the next Send of the same draft become a new message
    without Possible duplicate, No first. Other text is a new message as before."""
    copy = mine("unconfirmed", retry=1767225600.25)

    def send_again(ui, answer):
        with patch.object(app.messagebox, "askyesno", return_value=answer) as yes, \
                patch.object(app.messagebox, "askretrycancel") as retry:
            ui.send_button.invoke()
        assert not retry.called
        return yes

    # Retry was chosen, no route was known, and the original's proof came with the route. The notice asks for Send.
    ui, _, _ = again(copy)
    ui.receive("send", dict(ok=False, error="Path requested.", path_peer=PEER, path_state="missing_path"))
    ui.receive("status", snapshot(dict(copy, state="delivered"), path_peer=PEER, path_state="known"))
    assert ui.guide["text"] == app.ROUTE_KNOWN and draft(ui) == "Same" and len(sends(ui)) == 1
    yes = send_again(ui, False)
    yes.assert_called_once()
    title, question = yes.call_args.args
    assert title == "Possible duplicate" and yes.call_args.kwargs["default"] == "no", yes.call_args
    assert f"marked {ACK}. " in question and question.endswith(f"\n\nSend it again to\n{PEER}?"), question
    assert len(sends(ui)) == 1 and draft(ui) == "Same"
    send_again(ui, True).assert_called_once()
    assert sends(ui)[1:] == [("send", (PEER, "Same"))]
    # A proof while Retry same message? was open, and a queued copy that arrived later: the same question first.
    for start in (copy, mine("queued")):
        ui = connected(start)
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Same")
        settled = snapshot(dict(start, state="delivered"))
        with patch.object(app.messagebox, "askretrycancel",
                          side_effect=lambda *_a, **_k: ui.receive("status", settled) or True):
            ui.send_button.invoke()
        ui.receive("status", settled)
        assert not sends(ui) and draft(ui) == "Same", start
        send_again(ui, False).assert_called_once()
        assert not sends(ui), start
        # Text typed afresh into an emptied box, or other text: a new message as before, without a question.
        for text in ("Same", "Other"):
            ui.body.delete("1.0", "end")
            with patch.object(ui.body, "edit_modified", return_value=True):
                ui.draft_changed()
            ui.body.insert("1.0", text)
            assert not send_again(ui, False).called and sends(ui)[-1] == ("send", (PEER, text)), start
            ui.receive("send", snapshot(dict(start, state="delivered")))


def a_recipient_detour_keeps_the_duplicate_warning_for_the_original_draft():
    for state in ("unconfirmed", "queued", "failed"):
        original = mine("queued")
        other = dict(mine(state, retry=1767225600.25), peer=OTHER)
        ui, _, _ = again(other, original, answer=False)
        assert not sends(ui) and draft(ui) == "Same"
        ui.to_address.set(OTHER)
        with patch.object(app.messagebox, "askyesno", return_value=False) as yes, \
                patch.object(app.messagebox, "askretrycancel") as retry:
            ui.send_button.invoke()
            assert not retry.called and not sends(ui) and ui.draft_peer == PEER, state
            if state == "queued":
                assert not yes.called
            else:
                yes.assert_called_once()
                assert yes.call_args.args[0] == "Recipient changed"
            yes.reset_mock()
            ui.receive("status", snapshot(other, dict(original, state="delivered")))
            ui.to_address.set(PEER)
            ui.send_button.invoke()
            assert not retry.called and not sends(ui) and draft(ui) == "Same", state
            yes.assert_called_once()
            assert yes.call_args.args[0] == "Possible duplicate" and yes.call_args.kwargs["default"] == "no"
            yes.return_value = True
            ui.send_button.invoke()
            assert yes.call_count == 2 and not retry.called
        assert sends(ui) == [("send", (PEER, "Same"))], state


def a_single_arrival_cannot_erase_the_warning_during_a_recipient_detour():
    original = mine("unconfirmed", retry=1767225600.25)
    other = dict(mine("unconfirmed", retry=1767225601.25), peer=OTHER)
    rest = [row(OTHER, "Incoming") for _ in range(198)]
    ui, yes, retry = again(original, other, *rest, answer=False)
    assert retry.call_count == 1 and not yes.called and not sends(ui)
    ui.receive("status", snapshot(other, *rest, row(OTHER, "One more")))
    assert len(ui.messages) == 200 and original not in ui.messages
    with patch.object(app.messagebox, "askyesno", return_value=False) as yes, \
            patch.object(app.messagebox, "askretrycancel") as retry:
        ui.to_address.set(OTHER)
        ui.send_button.invoke()
        assert yes.call_args.args[0] == "Recipient changed" and not sends(ui)
        yes.reset_mock()
        ui.to_address.set(PEER)
        ui.send_button.invoke()
        assert not sends(ui) and draft(ui) == "Same" and not retry.called
        yes.assert_called_once()
        assert yes.call_args.args[0] == "Possible duplicate" and yes.call_args.kwargs["default"] == "no"
        yes.return_value = True
        ui.send_button.invoke()
        assert yes.call_count == 2 and sends(ui) == [("send", (PEER, "Same"))]


def overflow_keeps_a_warning_until_the_draft_ends():
    with patch.object(app, "DRAFT_MATCH_LIMIT", 2):
        ui, _, _ = again(mine("queued"), answer=False)
        with patch.object(app.messagebox, "askyesno", return_value=False) as yes:
            for peer in (OTHER, "cd" * 16):
                ui.receive("status", snapshot(dict(mine("queued"), peer=peer)))
                ui.to_address.set(peer)
                ui.send_button.invoke()
            assert len(ui.retried) == 2 and not yes.called and not sends(ui)
            ui.receive("status", snapshot())
            ui.to_address.set(PEER)
            ui.body.insert("end", " edit")
            ui.send_button.invoke()
            assert yes.call_args.args[0] == "Possible duplicate" and not sends(ui)
            ui.body.delete("1.0", "end")
            with patch.object(ui.body, "edit_modified", return_value=True):
                ui.draft_changed()
            assert not ui.retried
            ui.body.insert("1.0", "New")
            ui.send_button.invoke()
            assert sends(ui) == [("send", (PEER, "New"))] and yes.call_count == 1


def the_duplicate_warning_belongs_to_the_draft_and_ends_with_it():
    """What Send found an earlier copy of is kept for the draft in the message box only. Declined detours to other
    recipients send nothing and retain only bounded match digests. Sending the draft or emptying the box
    ends it."""
    third = "cd" * 16
    first, failed = mine("queued"), dict(mine("failed"), peer=OTHER)
    open_retry = dict(mine("unconfirmed", retry=1767225600.5), peer=third)
    ui, yes, retry = again(failed, open_retry, first, answer=False)
    assert not yes.called and not retry.called and not sends(ui) and draft(ui) == "Same"
    with patch.object(app.messagebox, "askyesno", return_value=False) as yes, \
            patch.object(app.messagebox, "askretrycancel") as retry:
        for _ in range(25):
            for peer in (OTHER, third):
                ui.to_address.set(peer)
                ui.send_button.invoke()
                assert yes.call_args.args[0] == "Recipient changed" and not retry.called, peer
        assert yes.call_count == 50 and not sends(ui) and draft(ui) == "Same" and ui.draft_peer == PEER
        # The failed copy leaves the bounded history, and the first copy's proof arrives.
        ui.receive("status", snapshot(open_retry, dict(first, state="delivered")))
        ui.to_address.set(third)
        ui.send_button.invoke()
        yes.reset_mock()
        ui.to_address.set(PEER)
        ui.send_button.invoke()
        yes.assert_called_once()
        assert yes.call_args.args[0] == "Possible duplicate" and yes.call_args.kwargs["default"] == "no"
        assert not retry.called and not sends(ui) and draft(ui) == "Same"
        assert ui.retried == {app.draft_match(p, "Same") for p in (PEER, OTHER, third)}
        yes.return_value = True
        ui.send_button.invoke()
    assert sends(ui) == [("send", (PEER, "Same"))]
    again_queued = mine("queued")
    ui.receive("send", snapshot(open_retry, dict(first, state="delivered"), again_queued))
    assert draft(ui) == "" and not ui.retried and not ui.draft_peer
    ui.body.insert("1.0", "Same")
    ui.send_button.invoke()
    assert ui.hint["text"] == app.REPEAT_WAIT and ui.retried == {app.draft_match(PEER, "Same")} and len(sends(ui)) == 1
    ui.body.delete("1.0", "end")
    with patch.object(ui.body, "edit_modified", return_value=True):
        ui.draft_changed()
    assert not ui.retried and not ui.draft_peer


def a_kept_draft_keeps_its_warning_through_reconnect_but_never_under_another_identity():
    """Send found a queued copy of the draft, and the engine ended unasked. After Reconnect, the same profile shows
    that copy unconfirmed and then acknowledged: Possible duplicate first, and No sends nothing. A profile that
    reports another address gets neither the draft nor its warning. Both come back with the first address."""
    first = mine("queued")
    ui, _, _ = again(first, answer=False)
    assert not sends(ui) and ui.hint["text"] == app.REPEAT_WAIT
    lost(ui)
    engine = reconnect(ui)
    engine.events.put(("start", snapshot(dict(first, state="unconfirmed"))))
    ui.respond()
    with patch.object(app.messagebox, "askyesno", return_value=False) as yes, \
            patch.object(app.messagebox, "askretrycancel") as retry:
        ui.send_button.invoke()
        assert not yes.called and ui.hint["text"] == app.REPEAT_HELD
        ui.receive("status", snapshot(dict(first, state="delivered")))
        ui.send_button.invoke()
        yes.assert_called_once()
        assert yes.call_args.args[0] == "Possible duplicate" and not sends(ui) and draft(ui) == "Same"
        yes.reset_mock()
        lost(ui)
        engine = reconnect(ui)
        engine.events.put(("start", dict(snapshot(dict(first, state="delivered")), address=OTHER)))
        ui.respond()
        ui.send_button.invoke()
        assert ui.foreign == ME and not yes.called and "Clear the message box" in ui.hint["text"]
        lost(ui)
        engine = reconnect(ui)
        engine.events.put(("start", snapshot(dict(first, state="delivered"))))
        ui.respond()
        ui.send_button.invoke()
        yes.assert_called_once()
        assert yes.call_args.args[0] == "Possible duplicate" and not ui.foreign
        assert not retry.called and not sends(ui) and draft(ui) == "Same"
    ui.body.delete("1.0", "end")
    with patch.object(ui.body, "edit_modified", return_value=True):
        ui.draft_changed()
    ui.body.insert("1.0", "Same")
    with patch.object(app.messagebox, "askyesno") as yes:
        ui.send_button.invoke()
    assert not yes.called and sends(ui) == [("send", (PEER, "Same"))]


def each_recipient_of_the_same_text_is_retried_only_as_its_own_message():
    """Two recipients each have the same text unconfirmed. After the change of recipient is confirmed, Retry same
    message? names that recipient and sends that recipient's own message under its own ID. A refused retry keeps
    the draft, and a later proof for it means Possible duplicate first."""
    first = mine("unconfirmed", retry=1767225600.25)
    second = dict(mine("unconfirmed", retry=1767225600.75), peer=OTHER)
    ui, yes, retry = again(first, second, answer=False)
    assert retry.call_count == 1 and not yes.called and not sends(ui)
    ui.to_address.set(OTHER)
    with patch.object(app.messagebox, "askyesno", return_value=True) as yes, \
            patch.object(app.messagebox, "askretrycancel", return_value=True) as retry:
        ui.send_button.invoke()
    assert yes.call_args.args[0] == "Recipient changed" and retry.call_args.args[1].endswith(f"\n{OTHER}")
    assert sends(ui) == [("send", (OTHER, "Same", second["id"]))] and ui.draft_peer == OTHER
    ui.receive("send", dict(ok=False, error="Path requested.", path_peer=OTHER, path_state="missing_path"))
    ui.receive("status", snapshot(first, dict(second, state="delivered")))
    assert draft(ui) == "Same"
    with patch.object(app.messagebox, "askyesno", return_value=False) as yes, \
            patch.object(app.messagebox, "askretrycancel") as retry:
        ui.send_button.invoke()
    yes.assert_called_once()
    assert yes.call_args.args[0] == "Possible duplicate" and not retry.called and len(sends(ui)) == 1
    ui.to_address.set(PEER)
    with patch.object(app.messagebox, "askyesno", return_value=True) as yes, \
            patch.object(app.messagebox, "askretrycancel", return_value=True) as retry:
        ui.send_button.invoke()
    assert [call.args[0] for call in yes.call_args_list] == ["Recipient changed"] and retry.call_count == 1
    assert sends(ui)[1:] == [("send", (PEER, "Same", first["id"]))]


def a_retry_route_notice_ends_with_its_message():
    """The notice about a refused retry from the conversation lasts while that message is still the one Retry
    unconfirmed… would send. A proof that settles it during the lookup ends the request to ask for an announcement,
    as Android Direct 55 does, whatever the route state."""
    copy = mine("unconfirmed", retry=1767225600.25)
    for state in ("missing_path", "missing_identity", "offline", "unknown"):
        ui = connected(copy)
        ui.to_address.set(PEER)
        with patch.object(app, "review", return_value=True):
            ui.retry_button.invoke()
        assert sends(ui) == [("send", (PEER, "Same", copy["id"]))], state
        ui.receive("send", dict(ok=False, error="Path requested.", path_peer=PEER, path_state=state))
        assert ui.guide["text"] == app.ROUTE_NOTICES[state].removesuffix(" Your text is kept."), state
        ui.receive("status", snapshot(dict(copy, state="delivered"), path_peer=PEER, path_state=state))
        assert ui.retry_candidate() is None and ui.route and len(sends(ui)) == 1, state
        assert ui.guide["text"] == "Nothing sent. The retry choice changed. Check the conversation.", ui.guide["text"]
        assert ui.guide["fg"] == app.ERROR and not draft(ui), state


def a_start_refused_before_any_port_opened_says_nothing_of_a_radio():
    """A start that the worker refused before it opened a port or called the engine says so and no more, as the same
    refusals do where the window finds them itself. Any other failed start, and every start after one in this
    window, still says that the state of a radio cannot be confirmed."""
    profile_file()
    local = (str(PROFILE), "", 0, "Local")
    channel = Channel(["start", list(local)])
    with patch.dict(sys.modules, messenger=None):
        app.serve(channel, None, None, None, os.getpid())  # the window of another build
    engine = engine_double()
    stale, refused = channel.answers[0], json.loads(app.begin(engine, None, *local))
    assert stale["error"] == app.STALE and refused["error"] == app.CONFIG_CHANGED and not engine_calls(engine)
    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.custom.set(True)

    def fail(answer):
        with patch.object(app, "Backend", Engine), asked():
            ui.connect.invoke()
        worker = ui.backend
        worker.events.put(("start", answer))
        ui.respond()
        worker.alive = False
        ui.respond()
        assert ui.backend is None and ui.status["text"] == "Setup" and ui.hint["fg"] == app.ERROR
        return ui.hint["text"]

    for answer in (stale, refused):
        assert fail(answer) == answer["error"], answer
    assert fail(dict(ok=False, error="Cannot connect.")) == "Cannot connect. " + app.RADIO_UNKNOWN
    for answer in (stale, refused):  # a radio that start may have changed is not forgotten
        assert fail(answer) == answer["error"] + " " + app.RADIO_UNKNOWN, answer


def a_start_the_engine_never_began_claims_no_radio_and_connects_nothing():
    """A start the engine refused before anything began (started: false), such as a profile it cannot write,
    returns to Setup with the engine's words alone. It never starts again by itself. A failed start without that
    answer, and every start after one, still says that the state of a radio cannot be confirmed."""
    profile_file()
    never = dict(ok=False, started=False, error="Cannot write to the profile. Check free space and profile "
                 "permissions. Nothing was started.")

    def window():
        ui = app.Desktop(Widget())
        ui.name.insert(0, "Local")
        ui.custom.set(True)
        return ui

    def fail(ui, answer):
        with patch.object(app, "Backend", side_effect=Engine) as made, asked():
            ui.connect.invoke()
        worker = ui.backend
        worker.events.put(("start", answer))
        ui.respond()
        worker.alive = False
        for _ in range(3):
            ui.respond()
        assert made.call_count == 1 and worker.calls == [("start", (str(PROFILE), "", 0, "Local"))]
        assert ui.backend is None and ui.status["text"] == "Setup" and ui.hint["fg"] == app.ERROR
        return ui.hint["text"]

    ui = window()
    assert fail(ui, never) == never["error"]
    for loose in ("false", 0, None):
        assert fail(window(), dict(never, started=loose)) == never["error"] + " " + app.RADIO_UNKNOWN, loose
    assert fail(ui, dict(never, started="false")) == never["error"] + " " + app.RADIO_UNKNOWN
    assert fail(ui, never) == never["error"] + " " + app.RADIO_UNKNOWN
    for close_at in ("before", "after"):  # a close during the start, before or after the engine's answer
        ui = window()
        with patch.object(app, "Backend", side_effect=Engine), asked():
            ui.connect.invoke()
        worker = ui.backend
        if close_at == "before":
            ui.close()
        worker.events.put(("start", never))
        ui.respond()
        if close_at == "after":
            ui.close()
        worker.alive = False
        ui.respond()
        assert worker.calls[0] == ("start", (str(PROFILE), "", 0, "Local")) and ui.backend is None, close_at
        # Direct keeps the engine's words on the screen, as for any failed USB start. Nothing claims a radio.
        if app.MODE == "direct":
            assert ui.status["text"] == "Stopped" and ui.hint["text"] == never["error"], (close_at, ui.hint["text"])
        else:
            assert ui.closed, close_at


def a_reconnect_refused_before_any_port_opened_keeps_what_the_lost_session_left_unknown():
    """A Reconnect the worker refused before it opened a port, as after an upgrade under the open window, says nothing
    of a radio itself. Nor does it make the window forget that the session before it ended without a confirmed stop:
    the radio that session used is as unknown as it was, until a session starts again."""
    for refusal in (dict(ok=False, error=app.STALE, untouched=True),
                    dict(ok=False, error=app.CONFIG_CHANGED, untouched=True)):
        profile_file()
        ui = connected(custom=True)
        lost(ui)
        assert app.RADIO_UNKNOWN in banner(ui) and ui.again["state"] == "normal", banner(ui)
        with asked():
            engine = reconnect(ui)
        engine.events.put(("start", refusal))
        ui.respond()
        engine.alive = False
        ui.respond()
        assert ui.backend is None and ui.status["text"] == "Stopped", ui.status["text"]
        assert ui.hint["text"] == refusal["error"] and app.RADIO_UNKNOWN in banner(ui), (ui.hint["text"], banner(ui))
        with asked():  # closed while such a Reconnect starts: it ends as a close without that start would
            engine = reconnect(ui)
        ui.close()
        engine.events.put(("start", refusal))
        ui.respond()
        engine.alive = False
        ui.respond()
        assert ui.backend is None and app.RADIO_UNKNOWN not in ui.hint["text"] + banner(ui), ui.hint["text"]
        if app.MODE == "direct":  # Direct keeps the refusal on the screen, as for any failed USB start
            assert ui.status["text"] == "Stopped" and ui.hint["text"] == refusal["error"], ui.hint["text"]
        else:
            assert ui.closed
        ui = connected(custom=True)
        lost(ui)
    with asked():  # a session that starts has the radio again: the notice ends
        engine = reconnect(ui)
    engine.events.put(("start", snapshot()))
    ui.respond()
    assert ui.status["text"] == "Interface online" and app.RADIO_UNKNOWN not in banner(ui), banner(ui)


def the_window_and_the_engine_agree_on_every_retained_copy():
    """For one history, what the window does with the same text and what the checked-out engine would accept. A
    copy acknowledged under a newer ID settles nothing about an older queued or unconfirmed one."""
    import messenger  # app.py has put the engine's folder on the path
    retry = 1767225600.25
    histories = ([("queued", None), ("delivered", None)], [("unconfirmed", retry), ("delivered", None)],
                 [("unconfirmed", None), ("delivered", None)], [("delivered", None), ("unconfirmed", retry)],
                 [("unconfirmed", retry), ("unconfirmed", retry)], [("failed", None), ("delivered", None)],
                 [("delivered", None), ("failed", None)], [("unconfirmed", retry), ("delivered", None), ("failed", None)])
    for history in histories:
        with tempfile.TemporaryDirectory() as folder:
            inbox = messenger._Inbox(Path(folder), "Synthetic")
            for state, when in history:
                inbox.add(format(next(IDS), "064x"), bytes.fromhex(PEER), "Same", True, retry_ts=when)
                inbox.rows[-1]["state"] = state
            rows = [dict(r) for r in inbox.rows]
            ui = connected(*rows)
            decision, found = ui.repeat_of(PEER, "Same")

            def engine(retry_id=None):
                try:
                    return inbox.retry_target(bytes.fromhex(PEER), "Same", retry_id)
                except messenger.UserError as refusal:
                    return str(refusal)
            plain = engine()
            if decision in (None, "failed"):  # a new message, at most after Possible duplicate
                assert plain is None, (history, plain)
            else:  # wait, held or retry: never a new message, and the engine refuses one too
                assert isinstance(plain, str), (history, decision)
            if decision == "retry":
                assert engine(found["id"])["id"] == found["id"], history
            assert (decision == "wait") == ("queued" in [s for s, _ in history]), history


def a_stop_under_an_open_question_still_offers_reconnect():
    ui = connected()
    with patch.object(app.messagebox, "askokcancel", side_effect=lambda *_a, **_k: bool(lost(ui))) as ask:
        ui.share.invoke()  # messaging stops and is reaped while the Announce question is open
        ask.assert_called_once()
    assert ui.pending is None and ui.again["state"] == "normal"
    assert reconnect(ui).calls == [SUBMITTED]


def reconnect_waits_until_every_old_process_has_ended():
    ui = connected(row(PEER, "Hello"))
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Unsent words")
    first = lost(ui, alive=True)  # neither signal ended the session
    assert "Reconnect waits until the messaging process (4242)" in banner(ui) and "TCP host" not in banner(ui)
    assert "(4242)" not in ui.hint["text"] and ui.again["state"] == "disabled"
    assert reconnect(ui) is None
    ui.respond()
    assert ui.again["state"] == "disabled" and ui.lingering is first
    first.alive = False
    ui.respond()  # seen without another signal
    assert ui.again["state"] == "normal" and "(4242)" not in banner(ui) and "TCP host" in banner(ui)
    assert first.signals == [0, 1]
    engine = reconnect(ui)  # a failed Reconnect whose own worker lingers is held the same way
    engine.events.put(("start", dict(ok=False, error="Cannot connect.")))
    for now in (300, 303, 305, 307):
        with patch.object(app.time, "monotonic", return_value=now):
            ui.respond()
    assert ui.backend is None and engine.signals == [0, 1] and ui.hint["text"].startswith("Cannot connect.")
    assert ui.again["state"] == "disabled" and reconnect(ui) is None and draft(ui) == "Unsent words"
    engine.alive = False
    ui.respond()
    assert reconnect(ui).calls == [SUBMITTED]


def custom_profile_reconnect_asks_first():
    config = PROFILE / "reticulum" / "config"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_bytes(b"[reticulum]\n")
    ui = connected(custom=True)
    ui.custom.set(False)  # the hidden form now describes a TCP connection
    lost(ui)
    assert banner(ui) == app.RADIO_UNKNOWN and "radio" not in ui.hint["text"] and ui.again["state"] == "normal"

    def interrupted(*args, **kwargs):  # a second activation and a close arrive while the question is open
        assert reconnect(ui) is None
        ui.close()
        assert not ui.closed and ui.hint["text"].startswith("Answer the open question first")
        return True

    for state, answer in (("is unchanged since you connected", False), ("has changed since you connected", interrupted)):
        with patch.object(app.messagebox, "askyesno", side_effect=answer if callable(answer) else None,
                          return_value=answer) as ask:
            engine = reconnect(ui)
            ask.assert_called_once()
            question = ask.call_args.args[1]
        assert ask.call_args.kwargs["default"] == "no" and state in question and "radio" in question
        assert f"as Local with\n{PROFILE / 'reticulum/config'}\n" in question
        assert "sends and announces nothing" in question
        if not answer:  # declined: nothing starts and the offer stays
            assert engine is None and ui.backend is None and ui.again["state"] == "normal"
            config.write_bytes(b"[reticulum]\n# edited\n")
            continue
        assert engine.calls == [("start", (str(PROFILE), "", 0, "Local"))]
        engine.events.put(("start", snapshot()))
        ui.respond()
        assert not banner(ui) and ui.session_custom and ui.status["text"] == "Interface online"
        config.unlink(missing_ok=True)
        lost(ui)
        assert app.RADIO_UNKNOWN in banner(ui)
    # No consent for a file the client cannot read, even if it appears again at worker startup.
    with patch.object(app.messagebox, "askyesno", return_value=True) as ask:
        assert reconnect(ui) is None
        ask.assert_not_called()
    assert "config" in ui.hint["text"] and ui.again["state"] == "normal"


def custom_profile_changed_during_confirmation():
    config = PROFILE / "reticulum" / "config"
    config.parent.mkdir(parents=True, exist_ok=True)
    for remove in (False, True):
        config.write_bytes(b"[reticulum]\n")
        ui = connected(custom=True)
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Keep this draft")
        lost(ui)

        def edited(*args, **kwargs):
            assert "is unchanged" in args[1]
            if remove:
                config.unlink()
            else:
                config.write_bytes(b"[reticulum]\n# new interface\n")
            return True

        with patch.object(app.messagebox, "askyesno", side_effect=edited) as ask:
            assert reconnect(ui) is None
            ask.assert_called_once()
        assert not ui.backend and not ui.can_submit() and ui.again["state"] == "normal"
        assert "config" in ui.hint["text"] and app.RADIO_UNKNOWN in banner(ui)
        assert draft(ui) == "Keep this draft" and ui.recipient.get() == PEER
        config.write_bytes(b"[reticulum]\n# reviewed change\n")
        with patch.object(app.messagebox, "askyesno", return_value=True) as ask:
            engine = reconnect(ui)
            assert engine.calls == [("start", (str(PROFILE), "", 0, "Local"))]
            assert engine.approved_config == app.config_digest(PROFILE)
            assert "has changed" in ask.call_args.args[1]
        config.unlink()


def changed_identity_never_inherits_the_draft():
    for written in ("Written as me", ""):
        ui = connected(row(PEER, "Hello"))
        ui.to_address.set(PEER)
        ui.body.insert("1.0", written)
        lost(ui)
        engine = reconnect(ui)
        engine.events.put(("start", dict(snapshot(row(PEER, "Hello")), address=OTHER)))
        ui.respond()
        assert ui.my_id.get() == OTHER and ME in ui.hint["text"] and ui.hint["fg"] == app.ERROR
        if not written:
            assert not banner(ui)
            continue
        assert ME in banner(ui) and ui.again.manager == "" and ui.send_button["state"] == "normal"
        with patch.object(app.messagebox, "askyesno", return_value=True) as ask:
            ui.send_button.invoke()
            ask.assert_not_called()
        assert engine.calls == [SUBMITTED, ("status", ())] and "Clear the message box" in ui.hint["text"]
        assert draft(ui) == written and ui.body["state"] == "normal" and Widget.focus is ui.body
        ui.body.delete("1.0", "end")
        with patch.object(ui.body, "edit_modified", return_value=True):
            ui.draft_changed()
        assert not banner(ui)
        ui.body.insert("1.0", "Written again")
        ui.send()
        assert engine.calls[2:] == [("send", (PEER, "Written again"))]
    ui = connected()  # a second change still names the address the text was written under. Its return frees it.
    ui.body.insert("1.0", "Written as me")
    for now, kept in ((OTHER, ME), ("cd" * 16, ME), (ME, "")):
        lost(ui)
        engine = reconnect(ui)
        engine.events.put(("start", dict(snapshot(), address=now)))
        ui.respond()
        assert ui.my_id.get() == now and ui.foreign == kept
        assert kept in banner(ui) if kept else not banner(ui)


def edited_draft_never_returns_to_the_old_identity():
    ui = connected()
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "First draft")
    lost(ui)
    reconnect(ui).events.put(("start", dict(snapshot(), address=OTHER)))
    ui.respond()
    ui.body.insert("end", " edited under another identity")
    with patch.object(ui.body, "edit_modified", return_value=True):
        ui.draft_changed()
    lost(ui)
    engine = reconnect(ui)
    engine.events.put(("start", snapshot()))
    ui.respond()
    assert ui.address == ME and ui.recipient.get() == PEER
    ui.send()
    assert engine.calls == [SUBMITTED, ("status", ())]
    assert "Clear" in ui.hint["text"] and "edited" in banner(ui)
    assert draft(ui) == "First draft edited under another identity"
    ui.body.delete("1.0", "end")
    with patch.object(ui.body, "edit_modified", return_value=True):
        ui.draft_changed()
    ui.body.insert("1.0", "New draft")
    ui.send()
    assert engine.calls[-1] == ("send", (PEER, "New draft")) and not banner(ui)


def closing_never_offers_or_becomes_a_reconnect():
    ui, engine = sending("Maybe sent")  # a close that could not confirm the stop
    with patch.object(app.time, "monotonic", return_value=1000):
        ui.close()
        ui.prompt_close.invoke()
    for now in (1010, 1012, 1014):
        with patch.object(app.time, "monotonic", return_value=now):
            ui.respond()
    assert ui.status["text"] == "Stopped" and app.SEND_UNKNOWN in ui.hint["text"]
    assert not banner(ui) and reconnect(ui) is None
    ui = connected()  # a close while a lost session is still ending
    engine = ui.backend
    ui.receive("exit", LOST)
    assert "Reconnect uses" in banner(ui) and ui.again["state"] == "disabled"
    ui.close()
    engine.alive = False
    ui.respond()
    assert ui.status["text"] == "Stopped" and "Restart Messenger" in ui.hint["text"]
    assert not banner(ui) and reconnect(ui) is None
    ui.close()
    assert ui.closed
    ui = connected()  # a close during Reconnect closes the new engine and then the window
    lost(ui)
    engine = reconnect(ui)
    ui.close()
    assert engine.calls == [SUBMITTED, ("shutdown", ())] and ui.status["text"] == "Closing…"
    assert not banner(ui) and reconnect(ui) is None
    engine.events.put(("start", snapshot()))
    ui.respond()
    assert ui.status["text"] == "Closing…" and ui.send_button["state"] == "disabled"
    engine.events.put(("shutdown", dict(ok=True)))
    engine.alive = False
    ui.respond()
    assert ui.closed and engine.calls == [SUBMITTED, ("shutdown", ())]
    ui = connected()  # closing from the stopped state asks about the draft and starts nothing
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Unsent words")
    lost(ui)
    with patch.object(app, "Backend") as made:
        ui.close()
        assert ui.prompt_text["text"] == "• The draft in the message box will be discarded."
        ui.prompt_close.invoke()
        made.assert_not_called()
    assert ui.closed
    ui = connected()  # a refused Reconnect withdraws an open close question, so it cannot act on the ended start
    ui.body.insert("1.0", "Unsent words")
    lost(ui)
    engine = reconnect(ui)
    ui.close()
    assert ui.prompt
    engine.events.put(("start", dict(ok=False, error="Cannot connect.")))
    ui.respond()
    assert not ui.prompt and ui.status["text"] == "Stopping…" and engine.calls == [SUBMITTED]
    engine.alive = False
    ui.respond()
    assert ui.status["text"] == "Stopped" and ui.again["state"] == "normal" and draft(ui) == "Unsent words"


class Inline:
    """Runs a thread's work at once, so a read of saved messages needs no waiting."""

    def __init__(self, target, daemon=None):
        self.start = target


def saved(ui, rows=None, error=""):
    """Choose Saved messages, then Connect and Saved messages again while that read is still unanswered, then
    let it answer. Returns the profiles that were read. No worker is ever made."""
    read = []

    def reader(profile):
        read.append(profile)
        return rows, error
    engine = ui.backend
    with patch.object(app, "read_saved", reader), patch.object(app.threading, "Thread", Inline), \
            patch.object(app, "Backend", side_effect=Engine) as made:
        ui.saved_button.invoke()
        reading = ui.offline == "reading"
        ui.connect.invoke()
        ui.saved_button.invoke()
        assert not made.called and ui.backend is engine and bool(read) == reading
        if reading:
            assert ui.connect["state"] == ui.saved_button["state"] == "disabled" and ui.hint["text"].startswith("Reading")
            ui.respond()
    return read


def what_ended_the_session_stays_readable_after_a_later_note():
    ui = connected(row(PEER, "Hello"))
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Unsent words")
    lost(ui)
    said = ui.hint["text"]
    assert said.startswith("Messaging ended without confirming a clean stop.") and "was not sent" in said
    assert said not in banner(ui) and "Reconnect uses" in banner(ui) and not ui.fold  # the bottom line has it
    ui.copy.invoke()  # a lesser note takes the bottom line: the notice keeps the explanation before Reconnect's
    assert ui.hint["text"] == "LXMF address copied." and banner(ui).startswith(said + " Reconnect uses")
    ui.note(said, True)
    assert said not in banner(ui)  # never twice
    ui.note()
    assert not ui.hint["text"] and said in banner(ui)
    engine = reconnect(ui)  # the user's answer to it. Nothing is repeated beside the new session.
    assert engine.calls == [SUBMITTED] and said not in banner(ui) and not ui.stopped
    ui.receive("start", dict(ok=False, error="Could not start messaging."))  # a failed Reconnect says so itself
    engine.alive = False
    with patch.object(app.time, "monotonic", return_value=500):
        ui.respond()
    assert ui.status["text"] == "Stopped" and ui.stopped == ui.hint["text"] != said
    assert "Could not start messaging." in ui.hint["text"] and said not in banner(ui)
    assert ui.body.get("1.0", "end-1c") == "Unsent words" and ui.recipient.get() == PEER
    # A close the user asked for that ends with unsaved history offers no Reconnect, and keeps its reason too.
    ui = connected(row(PEER, "Hello"))
    engine = ui.backend
    ui.close()
    error = "Stopped with unsaved history. Check storage before restarting."
    engine.events.put(("shutdown", dict(ok=False, error=error)))
    engine.alive = False
    ui.respond()
    said = ui.hint["text"]
    assert said.startswith(error) and not banner(ui) and not ui.closed
    ui.copy.invoke()
    assert banner(ui) == said and not ui.again.manager and reconnect(ui) is None


def stop_notice_describes_the_draft_at_shutdown_after_edits():
    ui = connected()
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Unsent words")
    lost(ui)
    assert draft(ui) == "Unsent words"
    assert NOT_SENT in ui.hint["text"]
    for replacement in ("", "Different draft"):
        ui.body.delete("1.0", "end")
        ui.body.insert("1.0", replacement)
        with patch.object(ui.body, "edit_modified", return_value=True):
            ui.draft_changed()
        ui.copy.invoke()  # the explanation now appears in the banner
        assert draft(ui) == replacement
        assert "The last message was not sent." in banner(ui)
        assert "Its text is kept" not in banner(ui) and app.KEPT not in banner(ui)


def saved_messages_are_a_snapshot_that_never_meets_a_worker():
    rows = [dict(peer=PEER, text="Earlier text", outgoing=True, state="queued", timestamp=1767225600),
            dict(peer=PEER, text="Acknowledged text", outgoing=True, state="delivered", timestamp=1767225660),
            dict(peer=OTHER, text="Their text", outgoing=False, state="received", timestamp=1767225720),
            dict(peer=OTHER, text="Held text", outgoing=False, state="held", timestamp=1767225780)]
    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.host.insert(0, "192.0.2.1")
    form = ui.name.get(), ui.host.get(), ui.port.get(), ui.custom.get()

    def at_setup(hint):
        assert ui.offline == "" and ui.landing.manager == "pack" and ui.saved.manager == "" and ui.backend is None
        assert ui.status["text"] == "Setup" and ui.hint["text"] == hint and not ui.history.get("1.0", "end")
        assert (ui.name.get(), ui.host.get(), ui.port.get(), ui.custom.get()) == form
        assert ui.connect["state"] == ui.saved_button["state"] == "normal"

    # The profile Connect would use, read once. A snapshot with no message box, Send, recipient or retry.
    assert saved(ui, rows) == [str(PROFILE)]
    text = ui.history.get("1.0", "end")
    assert ui.offline == "viewing" and ui.saved.manager == "pack" and ui.landing.manager == ui.inbox.manager == ""
    assert Widget.focus is ui.back and ui.status["text"] == "Offline snapshot" and not ui.hint["text"]
    assert "snapshot" in ui.snapshot_line["text"] and "Read only" in ui.snapshot_line["text"]
    assert "3 messages" in ui.snapshot_line["text"] and "newest 200" in ui.snapshot_line["text"]
    assert f"To {PEER}" in text and f"From {OTHER}" in text and "Earlier text" in text and "Their text" in text
    # Nothing is delivering: queued shows as unconfirmed. A row the live inbox would hide stays hidden.
    assert "    Delivery unconfirmed\nEarlier text" in text and "ueued" not in text and ACK in text
    assert "    Received\nTheir text" in text and "Held text" not in text
    assert ui.backend is None and not ui.address and not ui.messages and not ui.unread and not ui.contacts
    assert ui.send_button["state"] == ui.share["state"] == "disabled" and not ui.body.get("1.0", "end")
    assert saved(ui, rows) == []  # while it is open, Connect and a second read do nothing
    assert ui.offline == "viewing" and ui.history.get("1.0", "end") == text
    ui.back.invoke()
    at_setup("")
    assert Widget.focus is ui.saved_button
    ui.back.invoke()  # a stale activation changes nothing
    at_setup("")
    # A profile that cannot be read: its reason at Setup, and nothing of the earlier snapshot.
    locked = "This profile is already open or cannot be locked."
    assert saved(ui, None, locked) == [str(PROFILE)]
    at_setup(locked)
    assert saved(ui, []) == [str(PROFILE)] and "No saved messages yet" in ui.history.get("1.0", "end")
    assert "0 messages" in ui.snapshot_line["text"]
    ui.back.invoke()
    # Never beside a worker: starting, exiting, lingering, connected, stopped with Reconnect offered,
    # reconnecting and closing.
    engine = Engine()
    with patch.object(app, "Backend", return_value=engine):
        ui.connect.invoke()
    assert ui.backend is engine and saved(ui, rows) == [] and ui.saved_button["state"] == "disabled"
    engine.events.put(("start", dict(ok=False, error="Cannot connect.")))
    ui.respond()
    assert ui.stopping and saved(ui, rows) == []
    engine.alive = False
    ui.respond()
    at_setup("Cannot connect.")  # the failed worker is confirmed gone, so the profile is free again
    assert saved(ui, rows) == [str(PROFILE)]
    ui.back.invoke()
    engine = Engine()
    with patch.object(app, "Backend", return_value=engine), patch.object(app.time, "monotonic", return_value=50):
        ui.connect.invoke()
        engine.events.put(("exit", LOST))
        ui.respond()
    for now in (53, 55, 57):  # its processes never end
        with patch.object(app.time, "monotonic", return_value=now):
            ui.respond()
    assert ui.backend is None and ui.status["text"] == "Stopped" and ui.landing.manager == "pack"
    assert saved(ui, rows) == [] and ui.saved_button["state"] == ui.connect["state"] == "disabled"
    ui = connected(row(PEER, "Live text"))
    assert saved(ui, rows) == [] and ui.inbox.manager == "pack" and ui.saved.manager == ""
    lost(ui)
    assert ui.recover and saved(ui, rows) == []
    assert reconnect(ui) and ui.reconnecting and saved(ui, rows) == []
    ui.close()
    assert ui.stopping and saved(ui, rows) == [] and ui.inbox.manager == "pack" and ui.saved.manager == ""


def saved_rows_are_checked_before_they_are_shown():
    good = dict(peer=PEER, text="Text", outgoing=False, state="received", timestamp=1767225600)

    def read(answer):
        engine = types.SimpleNamespace(saved_messages=lambda profile: answer(profile))
        with patch.dict(sys.modules, messenger=engine):
            return app.read_saved(str(PROFILE))

    def fails(profile):
        raise OSError(str(PROFILE) + " private detail")
    assert read(lambda profile: app.json.dumps(dict(ok=True, messages=[good]))) == ([good], "")
    assert read(lambda profile: app.json.dumps(dict(ok=True, messages=[]))) == ([], "")
    refused = "Cannot read history. Preserve the profile and restore a valid backup."
    assert read(lambda profile: app.json.dumps(dict(ok=False, error=refused))) == (None, refused)
    for answer in (fails, lambda profile: "{", lambda profile: "[]", lambda profile: app.json.dumps(dict(ok=True)),
                   lambda profile: app.json.dumps(dict(ok="yes", messages=[good])),
                   lambda profile: app.json.dumps(dict(ok=True, messages=dict(good))),
                   lambda profile: app.json.dumps(dict(ok=True, messages=[dict(good, peer="not an address")])),
                   lambda profile: app.json.dumps(dict(ok=True, messages=[dict(good, outgoing="no")])),
                   lambda profile: app.json.dumps(dict(ok=True, messages=[dict(good, timestamp="now")])),
                   lambda profile: app.json.dumps(dict(ok=True, messages=[dict(good, text=None)])),
                   lambda profile: app.json.dumps(dict(ok=True, messages=[{}]))):
        rows, reason = read(answer)
        assert rows is None and reason == "Could not load saved messages.", (rows, reason)


def a_refused_route_is_noticed_for_one_address_and_thirty_seconds():
    """Synthetic answers in the form of the newer engine: a Send refused for a missing route names the address
    and a route state, and status repeats both for a while. An older engine names neither."""
    refusal = "Path requested. Ask the recipient to announce, then retry."
    history = row(PEER, "Hello"), row(OTHER, "Other")
    notices = set(app.ROUTE_NOTICES.values()) | {app.ROUTE_KNOWN}
    assert len(notices) == 5 and "Send again" in app.ROUTE_KNOWN and "Nothing was sent" in app.ROUTE_KNOWN
    assert max(map(len, notices)) <= 90  # two lines of larger text in the smallest window, test_desktop.py
    assert all("kept" in text and text.startswith("Not sent") for text in app.ROUTE_NOTICES.values())
    assert not any(word in text.lower() for text in notices for word in ("delivered", "online", "retry", "resend"))

    def status(ui, connected=True, **more):
        ui.receive("status", dict(snapshot(*history, **more), connected=connected))

    def refuse(ui, at, **more):
        status(ui)
        with patch.object(app.time, "monotonic", return_value=at):
            ui.send_button.invoke()
            assert ui.pending == "send" and ui.guide["text"] not in notices  # a new attempt drops the old notice
            ui.receive("send", dict(ok=False, error=refusal, **more))
        assert not ui.pending and Widget.focus is ui.body and draft(ui) == "Kept draft" and ui.recipient.get() == PEER
        assert ui.body["state"] == ui.recipient["state"] == "normal"
        # As after any refused Send: nothing is available again until the interface itself reports.
        assert ui.send_button["state"] == ui.share["state"] == "disabled"

    def tick(ui, at):
        with patch.object(app.time, "monotonic", return_value=at):
            ui.respond()

    def asked(ui):  # everything asked of the engine but its ordinary status checks
        return [call for call in ui.backend.calls if call[0] != "status"]

    ui = connected(*history)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    send = ("send", (PEER, "Kept draft"))
    # No route. The notice is under the recipient, and the line for errors is left empty.
    refuse(ui, 100, path_peer=PEER, path_state="missing_path")
    assert ui.guide["text"] == app.NO_ROUTE and ui.guide["fg"] == app.ERROR and not ui.hint["text"]
    # A route alone makes nothing available and asks for nothing while the interface is not online.
    for link in (False, None):
        status(ui, link, path_peer=PEER, path_state="known")
        assert ui.guide["text"] == app.ROUTE_NOTICES["unknown"] and ui.send_button["state"] == "disabled"
    # Restored path with the interface online: review, then Send again. Only the user sends.
    status(ui, path_peer=PEER, path_state="known")
    assert ui.guide["text"] == app.ROUTE_KNOWN and ui.guide["fg"] == app.ACCENT and not ui.hint["text"]
    assert ui.send_button["state"] == "normal" and asked(ui) == [send] and draft(ui) == "Kept draft"
    for state, text in (("missing_identity", app.NO_ROUTE), ("offline", app.ROUTE_NOTICES["offline"]),
                        ("invalid", app.ROUTE_NOTICES["invalid"]), ("unknown", app.ROUTE_NOTICES["unknown"]),
                        ("a later state", app.ROUTE_NOTICES["unknown"])):
        status(ui, path_peer=PEER, path_state=state)
        assert ui.guide["text"] == text and ui.guide["fg"] == app.ERROR, state
    # A status that no longer names exactly this route is no proof of it: about another address, without the
    # fields or malformed. The notice ends there, and a later status does not bring it back.
    stale = (dict(path_peer=OTHER, path_state="missing_path"), {}, dict(path_peer=PEER, path_state=7),
             dict(path_peer=PEER.upper(), path_state="offline"), dict(path_state="offline"))
    for at, more in zip(range(110, 160, 10), stale):
        refuse(ui, at, path_peer=PEER, path_state="missing_path")
        status(ui, path_peer=PEER, path_state="known")
        assert ui.guide["text"] == app.ROUTE_KNOWN
        status(ui, **more)
        assert ui.guide["text"] not in notices and ui.send_button["state"] == "normal" and not ui.hint["text"], more
        status(ui, path_peer=PEER, path_state="known")
        assert ui.guide["text"] not in notices and draft(ui) == "Kept draft"
    # Other notices keep their own places.
    refuse(ui, 160, path_peer=PEER, path_state="missing_path")
    ui.note("Announcement requested. Ask the other person to announce too.")
    status(ui, path_peer=PEER, path_state="missing_path", pending_verification=2)
    assert ui.hint["text"].startswith("Announcement requested") and ui.verify["text"].startswith("2 incoming")
    assert ui.guide["text"] == app.NO_ROUTE
    ui.note()
    # Another recipient: the notice goes and status cannot bring it back, there or on return.
    ui.to_address.set(OTHER)
    assert ui.guide["text"] not in notices and draft(ui) == "Kept draft"
    for peer in (PEER, OTHER):
        status(ui, path_peer=peer, path_state="known")
        assert ui.guide["text"] not in notices
    ui.to_address.set(PEER)
    status(ui, path_peer=PEER, path_state="known")
    assert ui.guide["text"] not in notices and asked(ui) == [send] * 7
    # The deadline, by the window's own timer. It asks the engine for nothing.
    refuse(ui, 200, path_peer=PEER, path_state="missing_identity")
    ui.polling = True  # a status check is already out, so the timer has none to make
    calls = list(ui.backend.calls)
    tick(ui, 229.9)
    assert ui.guide["text"] == app.NO_ROUTE
    status(ui, path_peer=PEER, path_state="known")
    ui.polling = True
    tick(ui, 229.95)
    assert ui.guide["text"] == app.ROUTE_KNOWN
    tick(ui, 230)
    assert ui.guide["text"] not in notices and ui.backend.calls == calls and not ui.hint["text"]
    status(ui, path_peer=PEER, path_state="known")  # a status that still names it after the deadline
    assert ui.guide["text"] not in notices and ui.send_button["state"] == "normal"
    # Status checks keep their pace with a notice showing: one, then none until it is answered and due again.
    refuse(ui, 300, path_peer=PEER, path_state="missing_path")
    ui.next_status = 0
    for now in (300.1, 300.2, 300.3):
        tick(ui, now)
    assert ui.backend.calls[len(calls):] == [send, ("status", ())] and ui.guide["text"] == app.NO_ROUTE
    # A failed status check has the line at the bottom, and the notice keeps its own. A route that was known is
    # not vouched for meanwhile. The next good check ends the warning and says what the route is then.
    for state, meanwhile in (("missing_path", app.NO_ROUTE), ("known", app.ROUTE_NOTICES["unknown"])):
        status(ui, path_peer=PEER, path_state=state)
        ui.receive("status", dict(ok=False, error="Cannot save history. Check free space and profile permissions."))
        assert ui.hint["text"].startswith("Cannot save history") and ui.hint["fg"] == app.ERROR
        assert ui.guide["text"] == meanwhile and ui.guide["fg"] == app.ERROR
        assert ui.send_button["state"] == "disabled"
        status(ui, path_peer=PEER, path_state="known")
        assert ui.guide["text"] == app.ROUTE_KNOWN and not ui.hint["text"] and ui.send_button["state"] == "normal"
    # An older engine, or an answer that does not name exactly the address that was tried: an ordinary error.
    for at, more in ((400, {}), (410, dict(path_peer=OTHER, path_state="missing_path")),
                     (420, dict(path_peer=PEER.upper(), path_state="missing_path")),
                     (430, dict(path_peer=PEER, path_state="a later state")), (440, dict(path_state="missing_path")),
                     (450, dict(path_peer=PEER))):
        refuse(ui, at, **more)
        assert ui.hint["text"] == refusal and ui.hint["fg"] == app.ERROR and ui.guide["text"] not in notices, more
        status(ui, path_peer=PEER, path_state="known")
        assert ui.guide["text"] not in notices and ui.hint["text"] == refusal
    assert asked(ui) == [send] * 15
    # A status answered while Send is out begins nothing, whatever it says of that address.
    status(ui)
    ui.send_button.invoke()
    status(ui, path_peer=PEER, path_state="known")
    assert ui.pending == "send" and ui.guide["text"] not in notices and ui.body["state"] == "disabled"
    ui.receive("send", dict(ok=False, error=refusal, path_peer=PEER, path_state="missing_path"))
    assert ui.guide["text"] == app.NO_ROUTE
    # Another session: the notice ends with the engine that gave it, and Reconnect does not restore it.
    lost(ui)
    assert ui.guide["text"] not in notices and draft(ui) == "Kept draft" and ui.recipient.get() == PEER
    engine = reconnect(ui)
    ui.receive("start", snapshot(*history, path_peer=PEER, path_state="known"))
    assert ui.guide["text"] not in notices and asked(ui) == [("start", SUBMITTED[1])] and engine is ui.backend
    # A close that was asked for ends it too.
    refuse(ui, 500, path_peer=PEER, path_state="missing_path")
    assert ui.guide["text"] == app.NO_ROUTE
    ui.shut_down()
    assert ui.stopping and ui.guide["text"] not in notices
    # A local mistake is another error as well.
    ui = connected(*history)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    refuse(ui, 100, path_peer=PEER, path_state="missing_path")
    status(ui, path_peer=PEER, path_state="known")
    assert ui.guide["text"] == app.ROUTE_KNOWN
    # Send again, as the notice asks: the old notice goes at once, and the new answer speaks for itself.
    refuse(ui, 110, path_peer=PEER, path_state="missing_identity")
    assert ui.guide["text"] == app.NO_ROUTE and asked(ui) == [send] * 2
    status(ui, path_peer=PEER, path_state="known")
    ui.body.delete("1.0", "end")
    ui.send_button.invoke()
    assert "2,048" in ui.hint["text"] and ui.guide["text"] not in notices and asked(ui) == [send] * 2
    # Another address refused a second later is another refusal: its 30 seconds are its own, as in the engine.
    ui = connected(*history)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    refuse(ui, 100, path_peer=PEER, path_state="missing_path")
    ui.to_address.set(OTHER)
    status(ui)
    with patch.object(app.time, "monotonic", return_value=101), \
            patch.object(app.messagebox, "askyesno", return_value=True) as ask:
        ui.send_button.invoke()  # the draft was begun for the first address, so the window asks before it goes
        ask.assert_called_once()
        ui.receive("send", dict(ok=False, error=refusal, path_peer=OTHER, path_state="missing_path"))
    assert ui.guide["text"] == app.NO_ROUTE and asked(ui) == [send, ("send", (OTHER, "Kept draft"))]
    tick(ui, 130.9)
    assert ui.guide["text"] == app.NO_ROUTE and draft(ui) == "Kept draft"
    tick(ui, 131)
    assert ui.guide["text"] not in notices and asked(ui) == [send, ("send", (OTHER, "Kept draft"))]


class Message:
    """LXMF's message as far as the engine's send() uses it. Its ID depends on the text alone. The engine
    registers its own callbacks, and the check calls them as LXMF would."""
    DIRECT, DELIVERED, REJECTED, FAILED = 2, 8, 253, 255

    def __init__(self, destination, source, content, desired_method=None):
        self.content, self.include_ticket, self.timestamp, self.state = content, False, 1767225600.5, 0

    def pack(self):
        self.hash = hashlib.sha256(self.content.encode()).digest()

    def register_delivery_callback(self, callback):
        self.delivered = lambda: (setattr(self, "state", self.DELIVERED), callback(self))

    def register_failed_callback(self, callback):
        self.failed = lambda: (setattr(self, "state", self.FAILED), callback(self))

    @staticmethod
    def send(message):  # what the engine's transmit() hands on: nothing leaves this process
        pass


class Recipient:  # an LXMF delivery destination of the recipient
    OUT, SINGLE = 1, 2
    hash = staticmethod(lambda *args: bytes.fromhex(PEER))

    def __init__(self, *args):
        self.hash = bytes.fromhex(PEER)


@contextmanager
def real_engine(*history, lxmf=False):
    """A connected window whose requests the checked-out engine answers, in the order they were made. Reticulum
    and LXMF are doubles: one interface that says it is online, an identity cache that knows the recipient, a
    path table the check sets and a router that must never be handed a message. Writes go to a temporary
    profile and fail while `full` is set. `clock` is the one clock of the engine and the window. With `lxmf` the
    path is known, LXMF's message is a double and the router keeps each message it is handed in `handed`."""
    import messenger  # app.py has put the engine's folder on the path
    with tempfile.TemporaryDirectory() as folder:
        inbox = messenger._Inbox(Path(folder), "Synthetic")
        inbox.dest = types.SimpleNamespace(hash=bytes.fromhex(ME))
        link = types.SimpleNamespace(online=True, detached=False)
        transport = types.SimpleNamespace(interfaces=[link], STAMP_DESTINATIONS=False,
                                          has_path=Mock(return_value=False), request_path=Mock())
        inbox.R = types.SimpleNamespace(
            Transport=transport, Identity=types.SimpleNamespace(recall=Mock(return_value=object())),
            Destination=types.SimpleNamespace(hash=Mock(return_value=bytes.fromhex(PEER))))
        inbox.L = types.SimpleNamespace()
        inbox.router = types.SimpleNamespace(
            stamp_gen_lock=threading.Lock(), outbound_processing_lock=threading.Lock(), pending_outbound=[],
            pending_deferred_stamps={}, handle_outbound=Mock(), announce=Mock())
        live = types.SimpleNamespace(inbox=inbox, link=link, transport=transport, file=inbox.file, clock=100.0,
                                     full=False, answered=0, handed=[])
        if lxmf:
            transport.has_path.return_value = True
            inbox.R.Destination, inbox.L = Recipient, types.SimpleNamespace(LXMessage=Message)
            inbox.router.handle_outbound.side_effect = live.handed.append
        write = messenger._write

        def guarded(path, data):
            if live.full:
                raise OSError("synthetic storage failure")
            write(path, data)

        def answer(read=None):
            """The engine answers what the window has asked since, in that order. The window reads it then, or
            at a later time `read`."""
            ui = live.ui
            for op, args in ui.backend.calls[live.answered:]:
                ui.backend.events.put((op, json.loads(getattr(messenger, op)(*args))))
            live.answered = len(ui.backend.calls)
            live.clock = read or live.clock
            while not ui.backend.events.empty():
                ui.respond()

        def tick(at, answered=True):
            """The window's timer at that time: its status check if one is due, and the engine's answer."""
            live.clock = at
            live.ui.respond()
            if answered:
                answer()

        def arrive(text):  # a verified incoming message, as the engine's delivery callback stores it
            with messenger._lock:
                inbox.add(format(next(IDS), "064x"), bytes.fromhex(PEER), text, False)

        live.answer, live.tick, live.arrive = answer, tick, arrive
        with patch.object(messenger, "_session", inbox), patch.object(messenger, "_write", guarded), \
                patch.object(app.time, "monotonic", side_effect=lambda: live.clock):
            ui = live.ui = connected(*history)
            ui.to_address.set(PEER)
            ui.body.insert("1.0", "Kept draft")
            live.answered = len(ui.backend.calls)
            yield live
            # Whatever the check did: one Send per press, nothing handed to LXMF unless the check lets LXMF have
            # it and then no ID twice, nothing announced.
            assert all(call in (("status", ()), ("send", (PEER, "Kept draft"))) or lxmf and call[0] == "send"
                       for call in ui.backend.calls)
            assert not ui.pending and (lxmf or draft(ui) == "Kept draft")
            assert len({m.hash for m in live.handed}) == len(live.handed)  # no check here hands an ID over twice
            assert lxmf or not inbox.router.handle_outbound.called
            inbox.router.announce.assert_not_called()


INCOMPLETE = "Send status may be incomplete. Check the conversation before resending."
NOT_SENT = "The last message was not sent. Its text was kept in the message box."
CLEANUP = "Messenger could not confirm that its connection closed cleanly."


def on_disk(live):
    return [(m["text"], m["state"]) for m in json.loads(live.file.read_bytes())["rows"]] if live.file.exists() else []


LABELS = ("Not saved", "Status update not saved", "Save not confirmed")


@contextmanager
def readback(live, newer=True):
    """Use the real per-row evidence, or simulate an older engine by omitting just that optional field."""
    import messenger
    if newer:
        yield
        return
    given = {op: getattr(messenger, op) for op in ("send", "status")}

    def answer(op, *args):
        data = json.loads(given[op](*args))
        data.pop("history_rows", None)
        return json.dumps(data)
    with patch.object(messenger, "send", lambda *a: answer("send", *a)), \
            patch.object(messenger, "status", lambda *a: answer("status", *a)):
        yield


def an_accepted_send_never_shows_unsaved_rows_as_saved():
    """An earlier message's proof arrives while the next one is handed to LXMF, with the disk full: the engine's
    own callback can hold it in memory only. The send is accepted, so the draft goes, but its answer does not vouch
    for history. What history may not hold as shown is marked at once, Save not confirmed: the answer does not say
    which rows were saved, and the new message was, before the handoff. A close names them when the engine says
    history could not be saved, not when an older engine says nothing. With a newer engine's readback the proof is
    Status update not saved and the new message has no mark. Rows of history that cannot be verified are not shown, as a
    failed check does not show them. Nothing can be sent until a check succeeds, and then each message is one row,
    as saved."""
    import messenger
    queued = app.STATES["queued"]
    for history in ("unsaved", None, "unverified", "read back"):
        with real_engine(lxmf=True) as live, readback(live, history == "read back"):
            ui = live.ui
            live.tick(100)
            assert json.loads(messenger.send(PEER, "Earlier"))["ok"]  # sent before this window's Send
            earlier, = live.handed
            live.tick(101.5)

            def handoff(message):
                live.handed.append(message)
                live.full = True
                live.inbox.history_blocked = history == "unverified"  # a mailbox commit that could not be checked
                earlier.delivered()

            live.inbox.router.handle_outbound.side_effect = handoff
            given = messenger.send
            older = lambda *args: json.dumps({k: v for k, v in json.loads(given(*args)).items() if k != "history"})
            with patch.object(messenger, "send", older if history is None else given):
                ui.send_button.invoke()
                live.answer()
            text = shown(ui)
            assert draft(ui) == "" and ui.hint["text"] == INCOMPLETE and ui.send_button["state"] == "disabled"
            assert on_disk(live) == [("Earlier", "queued"), ("Kept draft", "queued")]
            if history == "unverified":
                assert f"{queued}\nEarlier" in text and "Kept draft" not in text, text  # the last saved view
                live.tick(103)
                assert shown(ui) == text and ui.hint["text"].startswith("History could not be verified.")
                continue
            proof, new = (" · Status update not saved", "") if history == "read back" else (" · Save not confirmed",) * 2
            assert f"{ACK}{proof}\nEarlier" in text and f"{queued}{new}\nKept draft" in text, (history, text)
            # A close now names them when the engine said they are unsaved. The next check names them in any case.
            named = app.OUTDATED_HELD if history == "read back" else app.UNSURE_HELD
            assert (named in ui.losses()) == (history is not None) and app.HELD_IN_MEMORY not in ui.losses()
            live.tick(103)
            assert f"{ACK}{proof}\nEarlier" in shown(ui) and f"{queued}{new}\nKept draft" in shown(ui), shown(ui)
            assert named in ui.losses() and ui.send_button["state"] == "disabled"
            live.full = False
            live.tick(104.5)
            text = shown(ui)
            assert f"{ACK}\nEarlier" in text and f"{queued}\nKept draft" in text, text
            assert not any(label in text for label in LABELS) and "Messages marked" not in "\n".join(ui.losses())
            assert text.count("Earlier") == text.count("Kept draft") == 1 and ui.send_button["state"] == "normal"
            assert on_disk(live) == [("Earlier", "delivered"), ("Kept draft", "queued")] and len(live.handed) == 2


def a_draft_refused_for_storage_is_called_unsent_while_saving_fails():
    """The disk is full when the user's own Send needs its first write. The engine refuses before LXMF has the
    message and keeps reporting the failed save. Its warning then takes the bottom line and says too that the
    draft in the box was not sent, until saving works or the draft ends. Draft and recipient stay, nothing can be
    sent meanwhile, and only a new press of Send makes one new message."""
    for ending in ("saving works", "the draft ends"):
        with real_engine(lxmf=True) as live:
            ui = live.ui
            live.arrive("Earlier arrival")
            live.tick(100)
            live.full = True
            ui.send_button.invoke()
            live.answer()
            assert ui.hint["text"] == "Message not sent. Could not save history. Check storage and retry."
            for at in (101.5, 103):
                live.tick(at)
                assert ui.hint["text"] == f"{UNSAVED} {NOT_SENT}" and ui.hint["fg"] == app.ERROR, ui.hint["text"]
                assert draft(ui) == "Kept draft" and app.address(ui.to_address.get()) == PEER
                assert ui.body["state"] == ui.recipient["state"] == "normal" and ui.send_button["state"] == "disabled"
                ui.send_button.invoke()
            assert ui.backend.calls.count(("send", (PEER, "Kept draft"))) == 1 and not live.handed
            if ending == "the draft ends":
                ui.body.delete("1.0", "end")
                with patch.object(ui.body, "edit_modified", return_value=True):
                    ui.draft_changed()
                live.tick(104.5)
                assert ui.hint["text"] == UNSAVED, ui.hint["text"]
                continue
            live.full = False
            for at in (104.5, 106):  # saving works: the warning ends, and nothing is sent by itself
                live.tick(at)
                assert not ui.hint["text"] and draft(ui) == "Kept draft" and ui.send_button["state"] == "normal"
            assert ui.backend.calls.count(("send", (PEER, "Kept draft"))) == 1 and not live.handed
            ui.send_button.invoke()
            live.answer()
            assert draft(ui) == "" and len(live.handed) == 1
            assert on_disk(live) == [("Earlier arrival", "received"), ("Kept draft", "queued")]


def clearing_a_refused_draft_preserves_only_current_warnings():
    """Storage can recover between clearing the refused draft and the very next poll. No intervening failed
    poll should be needed to retire the old warning. A newer notice still belongs to its own action."""
    for newer in ("", "Check the destination."):
        with real_engine(lxmf=True) as live:
            ui = live.ui
            live.tick(100)
            live.full = True
            ui.send_button.invoke()
            live.answer()
            live.tick(101.5)
            assert ui.hint["text"] == f"{UNSAVED} {NOT_SENT}"
            if newer:
                ui.note(newer, True)
            ui.body.delete("1.0", "end")
            with patch.object(ui.body, "edit_modified", return_value=True):
                ui.draft_changed()
            after_clear = ui.hint["text"]
            live.full = False
            live.tick(103)
            assert ui.hint["text"] == newer and not ui.history_error, ui.hint["text"]
            assert after_clear == (newer or UNSAVED), after_clear
            assert not draft(ui) and not live.handed


def a_refused_retry_and_a_late_proof_leave_one_acknowledged_row():
    """A message LXMF transmitted once without a proof is unconfirmed, and Retry offers it under its own ID. With
    the disk full the engine refuses that retry before LXMF has it: the row stays unconfirmed, and the warning names
    no draft. The original's proof arrives late, then a failure: one row, acknowledged and no longer offered for a
    retry, Save not confirmed until saving works, or Status update not saved as a newer engine's readback finds it. Saved,
    it stays acknowledged, and nothing was handed over again."""
    unconfirmed = app.STATES["unconfirmed"]
    for newer in (False, True):
        with real_engine(lxmf=True) as live, readback(live, newer):
            ui = live.ui
            mark = " · Status update not saved" if newer else " · Save not confirmed"
            live.tick(100)
            ui.send_button.invoke()
            live.answer()
            original, = live.handed
            original.send()  # LXMF transmitted it, through the engine's own count
            original.failed()
            live.tick(101.5)
            assert f"{unconfirmed}\nKept draft" in shown(ui) and ui.retry_candidate()
            live.full = True
            with patch.object(app, "review", return_value=True) as ask:
                ui.retry_button.invoke()
                ask.assert_called_once()
            live.answer()
            assert ui.hint["text"] == "Could not queue a retry. Check storage and the connection."
            live.tick(103)
            assert ui.hint["text"] == UNSAVED and f"{unconfirmed}\nKept draft" in shown(ui), ui.hint["text"]
            assert ui.retry_button["state"] == ui.send_button["state"] == "disabled"
            original.delivered()
            original.failed()  # a failure after the proof changes nothing
            live.tick(104.5)
            text = shown(ui)
            assert f"{ACK}{mark}\nKept draft" in text and text.count("Kept draft") == 1, text
            assert not ui.retry_candidate()
            live.full = False
            live.tick(106)
            text = shown(ui)
            assert f"{ACK}\nKept draft" in text and text.count("Kept draft") == 1 and not ui.retry_candidate(), text
            assert on_disk(live) == [("Kept draft", "delivered")] and len(live.handed) == 1


def history_rows_mark_each_row_as_reading_history_back_found_it():
    """A newer engine can add to a failed check what reading saved history back found for each row it names: saved
    as shown, saved with another status, missing, or not known. The rows are marked that way: no mark, Update not
    saved, Not saved, Save not confirmed. A row it does not name gets no new assurance: new or changed since saved
    history, it is Save not confirmed. The warning stays while saving fails, even when every row is saved, and it
    and the close question name each mark only while a message has it. Keep changes nothing. Nothing is sent or
    retried meanwhile, and the first check that succeeds clears every mark."""
    hello, sent = row(PEER, "Hello"), mine("queued", "Queued earlier")
    ui = connected(hello, sent)
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    proved = dict(sent, state="delivered")
    saved, missing, unknown, unnamed = (row(PEER, text) for text in ("Saved", "Missing", "Unknown", "Unnamed"))
    held = (hello, proved, saved, missing, unknown, unnamed)
    ui.receive("status", memory(*held, history_rows=read_back(
        (hello, "matched"), (proved, "different"), (saved, "matched"), (missing, "absent"), (unknown, "unknown"))))
    text = shown(ui)
    for line in (f"{ACK} · Status update not saved\nQueued earlier", "Received\nHello", "Received\nSaved",
                 "Received · Not saved\nMissing", "Received · Save not confirmed\nUnknown",
                 "Received · Save not confirmed\nUnnamed"):
        assert line in text, (line, text)
    assert ui.hint["text"] == UNSAVED + app.mark_note({"unsaved", "outdated", "unsure"}), ui.hint["text"]
    assert ui.hint["text"].count("Messages marked") == 3
    ui.close()
    question = ui.prompt_text["text"]
    for named in (app.HELD_IN_MEMORY, app.OUTDATED_HELD, app.UNSURE_HELD):
        assert "• " + named in question, question
    ui.prompt_keep.invoke()  # dismissed
    assert not ui.prompt and shown(ui) == text and draft(ui) == "Kept draft"
    ui.receive("status", memory(*held, history_rows=read_back(*((m, "matched") for m in held))))
    assert not any(label in shown(ui) for label in LABELS) and ui.hint["text"] == UNSAVED, ui.hint["text"]
    ui.close()
    assert "Messages marked" not in ui.prompt_text["text"] and UNSAVED in ui.prompt_text["text"]
    ui.prompt_keep.invoke()
    ui.receive("status", memory(*held, history_rows=read_back((missing, "absent"))))
    assert ui.hint["text"] == UNSAVED + app.mark_note({"unsaved", "unsure"}), ui.hint["text"]
    assert "Received · Not saved\nMissing" in shown(ui) and "Received\nHello" in shown(ui)
    assert "Received · Save not confirmed\nUnknown" in shown(ui)  # unnamed now, and new since saved history
    ui.send_button.invoke()
    ui.retry_button.invoke()
    assert not ui.backend.calls and ui.send_button["state"] == "disabled"
    ui.receive("status", snapshot(*held))  # saved
    assert not any(label in shown(ui) for label in LABELS) and not ui.hint["text"]
    assert ui.losses() == ["The draft in the message box will be discarded."]
    ui.send_button.invoke()
    assert sends(ui) == [("send", (PEER, "Kept draft"))]


def history_rows_that_are_not_exactly_version_one_give_no_new_assurance():
    """Evidence that is malformed, of another version, too large, naming a message the answer does not carry,
    naming one twice, or disagreeing with a row's status counts as none: rows new or changed since saved history
    are Save not confirmed, and none is called Not saved. Repeated names are caught as the window reads the
    answer. An answer that names one message twice in its rows keeps the last view, evidence or not."""
    hello, arrived, other = row(PEER, "Hello"), dict(row(PEER, "Arrived"), id="ab" * 32), row(PEER, "Elsewhere")
    good = read_back((hello, "matched"), (arrived, "absent"))
    entry, ids = good["by_id"][arrived["id"]], good["by_id"]
    cases = [None, [], "1", dict(good, extra=1), dict(version=2, by_id=ids), dict(good, version=True),
             dict(good, version=1.0), dict(good, version="1"), dict(good, by_id=list(ids.items())),
             dict(good, by_id={**ids, other["id"]: entry}), dict(good, by_id={arrived["id"].upper(): entry}),
             *(dict(good, by_id={arrived["id"]: dict(entry, **change)}) for change in (
                 dict(state="delivered"), dict(storage="lost"), dict(storage=None), dict(extra=1))),
             dict(good, by_id={arrived["id"]: "absent"}), dict(good, by_id={**{format(n, "064x"): entry
                                                                             for n in range(200)}, **ids})]
    raw = json.dumps(memory(hello, arrived, history_rows=good))
    twice = raw.replace('"by_id": {', '"by_id": {"%s": %s, ' % (arrived["id"], json.dumps(entry)), 1)
    tops = raw.replace('{"ok": false', '{"history_rows": null, "ok": false', 1)
    for case in cases + [twice, tops]:
        ui = connected(hello)
        ui.to_address.set(PEER)
        if isinstance(case, str) and case.startswith("{"):
            backend = app.Backend.__new__(app.Backend)
            backend.commands, backend.events, backend.pipe = Mock(), queue.Queue(), Channel(case.encode())
            backend.commands.get.side_effect = [("status", ())]
            backend.exchange()
            ui.receive(*backend.events.get_nowait())
        else:
            ui.receive("status", memory(hello, arrived, history_rows=case))
        text = shown(ui)
        assert "Received · Save not confirmed\nArrived" in text and "Received\nHello" in text, (case, text)
        assert "Not saved" not in text and ui.hint["text"] == UNSAVED + UNSURE, (case, ui.hint["text"])
    ui = connected(hello)
    ui.to_address.set(PEER)
    ui.receive("status", memory(hello, arrived, arrived, history_rows=good))
    assert "Arrived" not in shown(ui) and ui.hint["text"] == UNSAVED


def a_failed_poll_does_not_erase_a_previous_doubt_or_repeat_an_old_absence():
    """The previous trusted snapshot matches this row. One failed poll verified absence and the next did not."""
    hello = row(PEER, "Hello")
    for next_read in ({}, dict(history_rows=read_back()), dict(history_rows=read_back((hello, "unknown"))),
                      dict(history_rows=dict(version=True, by_id={})),
                      dict(history_rows=read_back((dict(hello, state="delivered"), "matched")))):
        ui = connected(hello)
        ui.to_address.set(PEER)
        ui.receive("status", memory(hello, history_rows=read_back((hello, "absent"))))
        assert "Received · Not saved\nHello" in shown(ui)
        ui.receive("status", memory(hello, **next_read))
        assert "Received · Save not confirmed\nHello" in shown(ui)
        assert ui.hint["text"] == UNSAVED + UNSURE and not ui.backend.calls
        ui.receive("status", memory(hello, history_rows=read_back((hello, "matched"))))
        assert "Received\nHello" in shown(ui) and ui.hint["text"] == UNSAVED
        assert ui.send_button["state"] == "disabled"
        ui.receive("status", snapshot(hello))
        assert not ui.hint["text"] and ui.send_button["state"] == "normal"


def a_write_error_after_replacement_does_not_mean_the_row_was_lost():
    import messenger
    with real_engine() as live:
        live.tick(100)
        real_write = messenger._write

        def fail_after_write(path, data):
            real_write(path, data)
            raise OSError("synthetic error after replacement")

        with patch.object(messenger, "_write", fail_after_write):
            live.arrive("On disk")
            live.tick(101.5)
            assert on_disk(live) == [("On disk", "received")]
            assert "Received\nOn disk" in shown(live.ui) and live.ui.hint["text"] == UNSAVED
            assert not live.ui.marked() and live.ui.send_button["state"] == "disabled"
        live.tick(103)
        assert not live.ui.hint["text"] and live.ui.send_button["state"] == "normal"
        assert shown(live.ui).count("On disk") == 1 and not sends(live.ui)


def history_rows_follow_the_newest_two_hundred_messages():
    """History keeps a profile's newest 200 messages. Two arrivals push the oldest two out, and only the first
    could be saved: the view shows the 200 the engine holds, and its readback of all of them marks only the
    second arrival."""
    old = [row(PEER, f"Row {n}") for n in range(200)]
    ui = connected(*old)
    ui.to_address.set(PEER)
    saved, arrived = row(PEER, "Saved before the disk filled"), row(PEER, "Arrived while full")
    held = old[2:] + [saved, arrived]
    ui.receive("status", memory(*held, history_rows=read_back(*((m, "matched") for m in held[:-1]),
                                                               (arrived, "absent"))))
    text = shown(ui)
    assert [m["id"] for m in ui.messages] == [m["id"] for m in held] and "Row 1\n" not in text
    assert text.count("Not saved") == 1 and "Received · Not saved\nArrived while full" in text, text
    assert "Received\nSaved before the disk filled" in text and ui.hint["text"] == UNSAVED + app.UNSAVED_NOTE
    ui.receive("status", snapshot(*held))
    assert "Not saved" not in shown(ui) and ui.messages == held


def marks_outlive_their_engine_until_the_next_one_answers():
    """The last save may have succeeded after the last poll. Closing warns about uncertain rows until the
    next session's own history arrives."""
    hello, sent = row(PEER, "Hello"), mine("queued", "Queued earlier")
    ui = connected(hello, sent)
    ui.to_address.set(PEER)
    proved, missing, unnamed = dict(sent, state="delivered"), row(PEER, "Missing"), row(PEER, "Unnamed")
    ui.receive("status", memory(hello, proved, missing, unnamed,
                                history_rows=read_back((proved, "different"), (missing, "absent"))))
    text = shown(ui)
    assert "Received · Not saved\nMissing" in text and "Received · Save not confirmed\nUnnamed" in text, text
    assert f"{ACK} · Status update not saved\nQueued earlier" in text
    lost(ui)
    assert shown(ui).count("Save not confirmed") == 3 and "Received\nHello" in shown(ui)
    assert "Status update not saved" not in shown(ui) and "Not saved" not in shown(ui)
    for engine in (None, "new"):
        ui.close()
        assert ui.prompt_text["text"] == "• " + app.UNSURE_LOST, ui.prompt_text["text"]
        ui.prompt_keep.invoke()
        if engine:
            break
        assert reconnect(ui)  # a new engine never held them
    ui.backend.events.put(("start", snapshot(hello, proved)))
    ui.respond()
    assert not any(label in shown(ui) for label in LABELS) and "Missing" not in shown(ui) and not ui.losses()


def arrivals_between_two_checks_are_never_called_lost_when_one_was_saved():
    """Two messages arrive between checks. The first is saved, then the disk fills and the second is not. The
    engine's failed check holds both and cannot say which one it saved: neither is called Not saved, both are Save
    not confirmed. A newer engine's readback leaves the saved one unmarked and the other Not saved. Either way the
    first check after saving works shows both saved and unmarked."""
    for newer in (False, True):
        with real_engine() as live, readback(live, newer):
            ui = live.ui
            live.tick(100)
            live.arrive("First arrival")
            live.full = True
            live.arrive("Second arrival")
            live.tick(101.5)
            text = shown(ui)
            assert on_disk(live) == [("First arrival", "received")]
            first, second = ("", " · Not saved") if newer else (" · Save not confirmed",) * 2
            assert f"Received{first}\nFirst arrival" in text and f"Received{second}\nSecond arrival" in text, text
            assert ui.hint["text"] == UNSAVED + (app.UNSAVED_NOTE if newer else UNSURE), ui.hint["text"]
            live.full = False
            live.tick(103)
            assert not any(label in shown(ui) for label in LABELS) and not ui.hint["text"]
            assert on_disk(live) == [("First arrival", "received"), ("Second arrival", "received")]


REFUSED = "Message not sent. Could not save history. Check storage and retry."


def changing_a_refused_draft_drops_only_what_was_said_of_its_text():
    """The engine refused the draft for storage. Changed, it is no longer the text the engine refused, so the
    warning stops saying that text was kept, while the refusal itself, which a newer error may have replaced, still
    reads true. Cleared, the refusal and its advice to retry go too, whether or not a check failed first, and the
    warning of a failed check stays until a check succeeds. A newer error of another action stays through either,
    and after saving works. Nothing is sent until the user presses Send again, and then once."""
    for change, before, newer in itertools.product(("edit", "clear"), (False, True), ("", "Check the destination.")):
        with real_engine(lxmf=True) as live:
            ui = live.ui
            live.tick(100)
            live.full = True
            ui.send_button.invoke()
            live.answer()
            expected = REFUSED
            if before:  # a failed check first
                live.tick(101.5)
                expected = f"{UNSAVED} {NOT_SENT}"
            assert ui.hint["text"] == expected, ui.hint["text"]
            if newer:
                ui.note(newer, True)
            if change == "edit":
                ui.body.insert("end", " and more")
            else:
                ui.body.delete("1.0", "end")
            with patch.object(ui.body, "edit_modified", return_value=True):
                ui.draft_changed()
            case = (change, before, newer, ui.hint["text"])
            assert ui.hint["text"] == (newer or (UNSAVED if before else REFUSED if change == "edit" else "")), case
            if not newer:  # a further failed check takes the line back, without the sentence about the draft
                live.tick(103)
                assert ui.hint["text"] == UNSAVED, (case, ui.hint["text"])
            live.full = False
            live.tick(104.5)
            assert ui.hint["text"] == newer and ui.send_button["state"] == "normal", (case, ui.hint["text"])
            assert draft(ui) == ("Kept draft and more" if change == "edit" else "") and not live.handed
            assert ui.backend.calls.count(("send", (PEER, "Kept draft"))) == 1
            if change == "edit":
                ui.send_button.invoke()
                live.answer()
                assert draft(ui) == "" and len(live.handed) == 1 and on_disk(live) == [("Kept draft and more",
                                                                                         "queued")]


def the_last_accepted_send_and_a_refused_one_stay_apart():
    """A Send the engine accepted, then one it refused for storage. The accepted message keeps its row and status,
    and no warning says it was not sent. The refused text stays in the box, and the words about it go once it is
    changed, even under a check asked before the change and answered after it. Whether the worker then ends or
    storage recovers, only the user's own presses made messages: one handed to LXMF, nothing retried."""
    import messenger
    queued = app.STATES["queued"]
    for then in ("ends", "recovers"):
        with real_engine(lxmf=True) as live:
            ui = live.ui
            live.tick(100)
            ui.send_button.invoke()
            live.answer()
            assert draft(ui) == "" and len(live.handed) == 1 and f"{queued}\nKept draft" in shown(ui)
            live.full = True
            ui.body.insert("1.0", "Second draft")
            ui.send_button.invoke()
            live.answer()
            assert ui.hint["text"] == REFUSED and draft(ui) == "Second draft"
            live.tick(101.5, answered=False)  # a check asked before the change
            ui.body.insert("end", ", changed")
            with patch.object(ui.body, "edit_modified", return_value=True):
                ui.draft_changed()
            live.answer()  # and answered after it
            text = shown(ui)
            assert ui.hint["text"] == UNSAVED and f"{queued}\nKept draft" in text and "Second" not in text, text
            assert not any(label in text for label in LABELS)
            pressed = [call for call in ui.backend.calls if call[0] == "send"]
            assert pressed == [("send", (PEER, "Kept draft")), ("send", (PEER, "Second draft"))], pressed
            if then == "ends":
                lost(ui, at=103)
                said = ui.hint["text"]
                assert f"The last status check failed: {UNSAVED}" in said, said
                assert "1 queued message now shows as Delivery unconfirmed." in said, said
                assert app.KEPT not in said and "The last message was not sent." in said, said
                live.full = False
                assert reconnect(ui)
                ui.backend.calls.clear()
                ui.backend.events.put(("start", json.loads(messenger.status())))
                ui.respond()
                assert ui.hint["text"].startswith("Messaging runs again")
            else:
                live.full = False
                live.tick(103)
                assert not ui.hint["text"]
            assert f"{queued}\nKept draft" in shown(ui) and not any(label in shown(ui) for label in LABELS)
            assert draft(ui) == "Second draft, changed" and ui.send_button["state"] == "normal"
            assert [call for call in ui.backend.calls if call[0] == "send"] == (pressed if then == "recovers" else [])
            assert len(live.handed) == 1 and on_disk(live) == [("Kept draft", "queued")]


def close_with_marks_and_a_failed_cleanup_says_each_once():
    """Close while saving fails and an arrival is held in memory, and the router's exit handler fails. The question
    names the failed check and the arrival. Closing anyway, the stop says history was not saved and the cleanup
    failed, each once, and the window stays. Closing it then says only what it takes with it. With a newer
    engine's readback the arrival is Not saved, otherwise Save not confirmed. The engine's answers are its own."""
    import messenger
    for newer in (False, True):
        with real_engine() as live, readback(live, newer):
            live.tick(100)
            live.full = True
            live.arrive("Held in memory")
            status = json.loads(messenger.status())
            live.inbox.router.exit_handler = Mock(side_effect=ValueError("private peer"))
            live.inbox.R.Reticulum = types.SimpleNamespace(exit_handler=Mock())
            stop = json.loads(messenger.shutdown())
        assert stop.get("cleanup") == "failed" and stop["history"] == "unsaved", stop
        ui = connected()
        ui.to_address.set(PEER)
        engine = ui.backend
        ui.receive("status", status)
        assert f"Received · {'Not saved' if newer else 'Save not confirmed'}\nHeld in memory" in shown(ui)
        held = app.HELD_IN_MEMORY if newer else app.UNSURE_HELD
        ui.close()
        assert ui.prompt_text["text"].split("\n") == [
            f"• The last status check failed: {UNSAVED} History from this session may not be saved.",
            "• " + held], ui.prompt_text["text"]
        ui.prompt_close.invoke()
        assert engine.calls[-1] == ("shutdown", ())
        engine.events.put(("shutdown", stop))
        engine.alive = False
        ui.respond()
        said = ui.hint["text"]
        assert not ui.closed and said.startswith("Stopped with unsaved history.") and "private" not in said, said
        assert said.count(CLEANUP) == 1 and said.count("Ask contacts to resend anything missing.") == 1, said
        ui.close()
        assert ui.prompt_text["text"] == "• " + app.UNSURE_LOST, ui.prompt_text["text"]
        assert "Received · Save not confirmed\nHeld in memory" in shown(ui)
        ui.prompt_close.invoke()
        assert ui.closed and len([call for call in engine.calls if call[0] == "shutdown"]) == 1


def stopped_with(ui, reply):
    """Close a window that loses nothing by closing, answer its stop, and return what it says then, or None."""
    engine = ui.backend
    ui.close()
    assert not ui.prompt and engine.calls[-1] == ("shutdown", ())
    engine.events.put(("shutdown", reply))
    engine.alive = False
    ui.respond()
    return None if ui.closed else ui.hint["text"]


def a_failed_cleanup_is_named_apart_from_history_and_the_radio():
    """Stop runs both exit handlers and the final save, whatever fails. A handler that failed is said in its own
    words, after what the engine says of history and before what is said of a radio in a profile of your own. A
    failed cleanup alone never says messages may be missing. An answer without the field, or with another value,
    says what it said before. A lost USB port keeps the field."""
    import messenger
    missing = "Ask contacts to resend anything missing."
    for raises, full, custom in itertools.product((True, False), repeat=3):
        with real_engine() as live:
            live.inbox.router.exit_handler = Mock(side_effect=ValueError("private peer") if raises else None)
            live.inbox.R.Reticulum = types.SimpleNamespace(exit_handler=Mock())
            if full:
                live.full = True
                live.arrive("Held in memory")
            reply = json.loads(messenger.shutdown())
            live.inbox.R.Reticulum.exit_handler.assert_called_once()
        ui = connected()
        ui.session_custom = custom
        said = stopped_with(ui, reply)
        case = (raises, full, custom, said)
        if not raises and not full:
            assert said is None, case
            continue
        assert (CLEANUP in said) == raises and (missing in said) == full and "private" not in said, case
        assert said.startswith("Stopped with unsaved history." if full else "Shutdown incomplete."), case
        assert (app.RADIO_UNKNOWN in said) == custom, case
        if raises and custom:
            assert said.index(CLEANUP) < said.index(app.RADIO_UNKNOWN), case
    incomplete = "Shutdown incomplete. Check message history after reopening."
    for reply, named in ((dict(ok=False, error=incomplete), False),
                         (dict(ok=False, history="unsaved", error="Stopped with unsaved history."), False),
                         *((dict(ok=False, cleanup=value, error=incomplete), False) for value in ("done", True, None)),
                         (dict(ok=True, cleanup="failed"), True)):
        said = stopped_with(connected(), reply)
        assert said and (CLEANUP in said) == named and (missing in said) == (not reply["ok"]), (reply, said)
    for stop in (dict(ok=False, cleanup="failed", error=incomplete), dict(ok=False, error=incomplete)):
        answer = json.loads(app.lost(json.dumps(stop)))
        assert answer.get("cleanup") == stop.get("cleanup") and answer["lost"], answer
        said = stopped_with(connected(), answer)
        assert said.startswith(app.USB_LOST) and (CLEANUP in said) == ("cleanup" in stop), said


def the_current_engine_reports_the_route_and_only_the_missing_arrival_in_either_order():
    """An unmodified modern response names one absence per outage. One route request serves both checks."""
    import messenger
    for status_first in (True, False):
        with real_engine() as live:
            ui = live.ui
            live.tick(100)
            if status_first:
                live.tick(101.5, answered=False)
            else:
                ui.send_button.invoke()
                live.answer()
            live.full = True
            live.arrive("First incoming text")
            if status_first:
                ui.send_button.invoke()
                live.answer()
            else:
                live.tick(101.5)

            def check(tokens):
                data = json.loads(messenger.status())
                assert data["history"] == "unsaved" and data["history_rows"]["version"] == 1
                by_id = data["history_rows"]["by_id"]
                assert [by_id[m["id"]]["storage"] for m in data["messages"]] == tokens
                assert ui.hint["text"] == UNSAVED + app.UNSAVED_NOTE and ui.hint["fg"] == app.ERROR
                assert ui.guide["text"] == app.NO_ROUTE and ui.guide["fg"] == app.ERROR
                assert ui.send_button["state"] == ui.share["state"] == "disabled"
                assert draft(ui) == "Kept draft"
                assert shown(ui).count("Not saved") == 1 and "Save not confirmed" not in shown(ui)

            check(["absent"])
            assert "Received · Not saved\nFirst incoming text" in shown(ui)
            live.full = False
            live.tick(103)
            assert ui.send_button["state"] == "normal" and not ui.hint["text"]
            assert ui.guide["text"] == app.NO_ROUTE and on_disk(live) == [("First incoming text", "received")]
            live.full = True
            live.arrive("Second incoming text")
            live.tick(104.5)
            check(["matched", "absent"])
            assert "Received\nFirst incoming text" in shown(ui)
            assert "Received · Not saved\nSecond incoming text" in shown(ui)
            live.full = False
            live.tick(106)
            assert ui.send_button["state"] == "normal" and not ui.hint["text"]
            assert ui.guide["text"] == app.NO_ROUTE and not ui.marked()
            assert on_disk(live) == [("First incoming text", "received"), ("Second incoming text", "received")]
            assert shown(ui).count("First incoming text") == shown(ui).count("Second incoming text") == 1
            assert sends(ui) == [("send", (PEER, "Kept draft"))]
            assert live.transport.request_path.call_count == 1


def unsaved_history_keeps_its_warning_beside_a_route_notice():
    """History that cannot be saved is reported by a failed status check, and a Send refused for a missing route
    by its own answer. Whichever answer the window reads first, the warning stays in the bottom line until a
    check succeeds, and the route notice stays under the recipient. What arrived meanwhile is shown from the
    engine's memory, marked Save not confirmed, so the warning says what that mark means."""
    warning = "Cannot save history. Check free space and profile permissions." + UNSURE
    notices = set(app.ROUTE_NOTICES.values()) | {app.ROUTE_KNOWN}

    def both(ui, notice=app.NO_ROUTE):
        assert ui.hint["text"] == warning and ui.hint["fg"] == app.ERROR, ui.hint["text"]
        if notice:
            assert ui.guide["text"] == notice and ui.guide["fg"] == app.ERROR, ui.guide["text"]
        else:
            assert ui.guide["text"] not in notices, ui.guide["text"]
        # A failed check says nothing of the interface, so nothing can be sent or announced meanwhile.
        assert ui.send_button["state"] == ui.share["state"] == "disabled"
        assert draft(ui) == "Kept draft" and ui.body["state"] == ui.recipient["state"] == "normal"

    for order in ("status answered first", "send answered first"):
        with real_engine() as live, readback(live, False):
            ui = live.ui
            live.tick(100)
            assert ui.send_button["state"] == "normal" and ui.hint["fg"] != app.ERROR
            if order == "status answered first":
                # The check is out, the incoming message cannot be saved, and Send is pressed before the window
                # has read that the check failed. The engine answers both in the order they were asked.
                live.tick(101.5, answered=False)
                live.full = True
                live.arrive("First incoming text")
                ui.send_button.invoke()
                assert ui.backend.calls[-2:] == [("status", ()), ("send", (PEER, "Kept draft"))]
                live.answer()
            else:
                ui.send_button.invoke()
                live.answer()
                assert ui.guide["text"] == app.NO_ROUTE and not ui.hint["text"]
                live.full = True
                live.arrive("First incoming text")
                live.tick(101.5)
            both(ui)
            assert "Received · Save not confirmed\nFirst incoming text" in shown(ui) and not live.file.exists()
            # Every further check fails the same way. A lesser note gives the line back at the next one.
            for at in (103, 104.5, 106):
                ui.copy.invoke()
                assert ui.hint["text"] == "LXMF address copied."
                live.tick(at)
                both(ui)
            # The same address in another accepted spelling is still the address that was refused.
            ui.to_address.set(f" <{PEER.upper()}> ")
            both(ui)
            ui.to_address.set(PEER)
            both(ui)
            # Saving works again: the warning ends with the first good check, the message shows and is on disk.
            # The engine still names the route, so its notice stays, and Send is available once more.
            live.full = False
            live.tick(107.5)
            assert not ui.hint["text"] and ui.guide["text"] == app.NO_ROUTE and ui.send_button["state"] == "normal"
            assert "First incoming text" in shown(ui)
            assert [m["text"] for m in json.loads(live.file.read_bytes())["rows"]] == ["First incoming text"]
            # A second outage. The notice then ends by an edit to another recipient, or at its own time.
            live.full = True
            live.arrive("Second incoming text")
            live.tick(109)
            both(ui)
            if order == "status answered first":
                ui.to_address.set(OTHER)
                both(ui, notice="")
                ui.to_address.set(PEER)
                live.tick(110.5)
                both(ui, notice="")
            else:
                live.tick(129.9)
                both(ui)
                live.tick(131.5)
                both(ui, notice="")
            live.full = False
            live.tick(133)
            assert not ui.hint["text"] and ui.guide["text"] not in notices and ui.send_button["state"] == "normal"
            assert "Second incoming text" in shown(ui) and len(json.loads(live.file.read_bytes())["rows"]) == 2
            assert ui.backend.calls.count(("send", (PEER, "Kept draft"))) == 1
            live.transport.request_path.assert_called_once_with(bytes.fromhex(PEER))


def a_route_notice_ends_when_the_engine_stops_naming_the_route():
    """The engine names a refused route in its status for 30 seconds. A Send refused again within two seconds
    starts no new 30 seconds there, and must not in the window either."""
    notices = set(app.ROUTE_NOTICES.values()) | {app.ROUTE_KNOWN}

    def press(live, at, read=None):
        live.clock = at
        assert live.ui.send_button["state"] == "normal"
        live.ui.send_button.invoke()
        live.answer(read)
        assert live.ui.guide["text"] == app.NO_ROUTE and not live.ui.hint["text"]

    # Refused twice, 1.6 seconds apart: one path request, and one 30 seconds from the first refusal.
    for last in ("the window's timer", "a status that no longer names the route"):
        with real_engine() as live:
            ui = live.ui
            # A delayed read must not move the engine's deadline.
            press(live, 100, read=100.6 if last != "the window's timer" else None)
            assert ui.send_button["state"] == "disabled"
            live.tick(101.5)  # the ordinary status check that makes Send available again
            press(live, 101.6)
            assert live.transport.request_path.call_count == 1
            live.tick(103.1)
            assert ui.guide["text"] == app.NO_ROUTE
            live.transport.has_path.return_value = True  # the route appears late
            live.tick(128.6)
            assert ui.guide["text"] == app.ROUTE_KNOWN and ui.guide["fg"] == app.ACCENT
            assert ui.send_button["state"] == "normal" and not ui.hint["text"]
            live.tick(129.9)
            assert ui.guide["text"] == app.ROUTE_KNOWN
            checks = ui.backend.calls.count(("status", ()))
            if last == "the window's timer":
                live.tick(130)  # 30 seconds after the first refusal. No status check is due yet.
                assert ui.backend.calls.count(("status", ())) == checks
            else:
                live.tick(130.2)  # the engine has stopped naming the route
                assert ui.backend.calls.count(("status", ())) == checks + 1
            assert ui.guide["text"] not in notices and not ui.hint["text"]
            for at in (132.5, 134):  # status goes on without the route, and the notice stays away
                live.tick(at)
                assert ui.guide["text"] not in notices and ui.send_button["state"] == "normal"
            assert ui.backend.calls.count(("send", (PEER, "Kept draft"))) == 2
    # Refused again after more than two seconds: the engine asks for the path again and names the route for 30
    # seconds from then, and so does the window.
    with real_engine() as live:
        ui = live.ui
        press(live, 100)
        live.tick(101.5)
        press(live, 104)
        assert live.transport.request_path.call_count == 2
        live.transport.has_path.return_value = True
        live.tick(133.5)
        assert ui.guide["text"] == app.ROUTE_KNOWN
        live.tick(135)
        assert ui.guide["text"] not in notices
    # What the engine says of the interface and of its storage while it names the route.
    with real_engine() as live:
        ui = live.ui
        press(live, 100)
        live.link.online = False
        live.tick(101.5)
        assert ui.guide["text"] == app.ROUTE_NOTICES["offline"] and ui.send_button["state"] == "disabled"
        live.link.online = True
        live.transport.has_path.return_value = True
        live.tick(103)
        assert ui.guide["text"] == app.ROUTE_KNOWN and ui.send_button["state"] == "normal"
        live.full = True
        live.arrive("Incoming text")
        live.tick(104.5)  # this check fails, so it cannot vouch for the route
        assert ui.guide["text"] == app.ROUTE_NOTICES["unknown"] and ui.hint["text"].startswith("Cannot save history")
        live.full = False
        live.tick(106)
        assert ui.guide["text"] == app.ROUTE_KNOWN and not ui.hint["text"]
        live.transport.request_path.assert_called_once()


def legacy_route_watch_starts_fresh_after_reconnect():
    ui = connected()
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")

    def refused(at):
        with patch.object(app.time, "monotonic", return_value=at):
            ui.send_button.invoke()
            assert ui.pending == "send"
            ui.receive("send", dict(ok=False, error="Path requested", path_peer=PEER, path_state="missing_path"))

    refused(100)
    lost(ui, at=100.1)
    engine = reconnect(ui)
    ui.receive("start", snapshot())
    assert engine.calls == [SUBMITTED] and ui.route is None
    refused(101.5)  # same peer, different worker, less than two seconds since the old refusal
    ui.receive("status", snapshot(path_peer=PEER, path_state="known"))
    with patch.object(app.time, "monotonic", return_value=130):
        ui.respond()
    assert ui.guide["text"] == app.ROUTE_KNOWN
    with patch.object(app.time, "monotonic", return_value=131.5):
        ui.respond()
    assert ui.route is None and draft(ui) == "Kept draft"


def route_deadlines_follow_the_engine_despite_reply_jitter():
    """The two replies cross the repeat threshold in either direction by the time Tk reads them."""
    for first_read, second, second_read, requests, until in (
            (100.02, 101.99, 102.10, 1, 130),
            (100.11, 102.01, 102.03, 2, 132.01),
            (100.11, 102, 102.03, 2, 132)):
        with real_engine() as live:
            ui = live.ui
            live.tick(100)
            ui.send_button.invoke()
            live.answer(first_read)
            live.tick(101.56)
            live.clock = second
            ui.send_button.invoke()
            live.answer(second_read)
            assert live.transport.request_path.call_count == requests
            assert ui.route["until"] == until, ui.route
            live.transport.has_path.return_value = True
            live.tick(129.6)
            live.tick(until - 0.01)
            assert ui.guide["text"] == app.ROUTE_KNOWN
            checks = len(ui.backend.calls)
            live.tick(until)
            assert len(ui.backend.calls) == checks  # no new poll to clear it
            assert ui.route is None and ui.guide["text"] != app.ROUTE_KNOWN
            live.tick(until + 2)
            assert ui.route is None
    # A refusal held in the reply queue past expiry is still a refusal, with no fresh watch.
    with real_engine() as live:
        ui = live.ui
        live.tick(100)
        ui.send_button.invoke()
        live.answer(131)
        assert ui.route is None and ui.hint["text"].startswith("Not sent")
        assert ui.send_button["state"] == "disabled"
        live.answer()
        assert ui.route is None and ui.send_button["state"] == "normal"
    # A positive status already queued cannot revive a route at its deadline.
    with real_engine() as live:
        ui = live.ui
        live.tick(100)
        ui.send_button.invoke()
        live.answer(100.1)
        live.transport.has_path.return_value = True
        live.tick(129.9, answered=False)
        live.answer(130)
        assert ui.route is None and ui.guide["text"] != app.ROUTE_KNOWN
    # Malformed deadlines must not create or extend watches. Legacy replies omit the field entirely.
    with patch.object(app.time, "monotonic", return_value=100):
        ui = connected()
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Kept draft")
        for until in (None, "130", True, float("nan"), float("inf"), 100, 131):
            ui.send_button.invoke()
            ui.receive("send", dict(ok=False, error="Path requested", path_peer=PEER, path_state="missing_path",
                                    path_until_monotonic=until))
            assert ui.route is None and ui.hint["text"].startswith("Not sent")
            ui.receive("status", snapshot(path_peer=PEER, path_state="known", path_until_monotonic=130))
            assert ui.route is None and draft(ui) == "Kept draft"


SENDER, NODE = "5e" * 16, "0d" * 16


def page(**reply):
    return dict(dict(ok=True, status="verified", listed=1, requested=1, verified=1, cleanup_attempted=0,
                     more=False), **reply)


def reviewed(ui, sender=SENDER, node=NODE):
    """Open the mailbox window, fill in the form and go on to the review. None of this may request anything."""
    asked = list(ui.backend.calls)
    ui.mail_button.invoke()
    assert ui.mailbox and ui.mail_stage == "form" and Widget.focus is ui.mail_sender
    ui.mail_sender.insert(0, sender)
    ui.mail_node.insert(0, node)
    ui.mail_go.invoke()
    assert ui.mail_stage == "review" and ui.backend.calls == asked and ui.backend.grant.value == 0
    return ui.backend


def mail_calls(engine):
    return [args for op, args in engine.calls if op == "mailbox"]


def a_mailbox_page_is_requested_only_after_review_and_one_approval():
    ui = connected(row(PEER, "Hello"))
    engine = ui.backend
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    ui.note("Cannot save history: disk full", True)  # a storage warning stays where it is throughout
    assert ui.mail_button["state"] == "normal" and not ui.mailbox
    ui.mail_button.invoke()
    assert ui.mail_stage == "form" and ui.mail_button["state"] == "disabled" and engine.calls == []
    assert "Nothing is requested until you approve" in ui.mail_text["text"] and ui.mail_check["state"] == "disabled"
    # Two different addresses, neither of them this profile's. Nothing but spacing and brackets is removed.
    for sender, node, wrong in (("", NODE, "sender"), (ME, NODE, "sender"), (SENDER[:-1], NODE, "sender"),
                                (f"lxmf:{SENDER}", NODE, "sender"), (SENDER, "", "node"), (SENDER, SENDER, "node"),
                                (SENDER, ME, "node"), (SENDER, f"{NODE} {OTHER}", "node")):
        for field, value in ((ui.mail_sender, sender), (ui.mail_node, node)):
            field.delete(0, "end")
            field.insert(0, value)
        ui.mail_go.invoke()
        assert ui.mail_stage == "form" and engine.calls == [] and "32-digit" in ui.mail_effect["text"], (sender, node)
        assert Widget.focus is (ui.mail_sender if wrong == "sender" else ui.mail_node), (sender, node)
    ui.mail_end.invoke()
    assert not ui.mailbox and ui.mail_button["state"] == "normal" and Widget.focus is ui.mail_button
    reviewed(ui, f" <{SENDER.upper()[:16]} {SENDER.upper()[16:]}>\n", NODE.upper())
    # The review names the exact three addresses, cannot be edited, keeps the copies and waits on the way out.
    assert (ui.own.get(), ui.mail_sender.get(), ui.mail_node.get()) == (ME, SENDER, NODE)
    assert ui.mail_sender["state"] == ui.mail_node["state"] == "readonly" and Widget.focus is ui.mail_end
    assert ui.mail_remove.get() is False and ui.mail_go["text"] == "Check this page, no removal"
    assert ui.mail_effect["text"] == app.MAIL_KEEP and "60 seconds" in ui.mail_text["text"]
    with patch.object(app, "mail_clock", return_value=500):
        ui.mail_go.invoke()
        ui.mail_go.invoke()  # one approval is one request
        ui.mail_approve()
    assert engine.calls == [("mailbox", (ME, SENDER, NODE, False, False, 1, 500 + app.MAIL_GRANT))]
    assert engine.grant.value == 1 and ui.pending == "mailbox" and ui.mail_stage == "checking"
    assert ui.mail_go.manager == "" and ui.mail_end["text"] == "Cancel" and Widget.focus is ui.mail_end
    assert ui.send_button["state"] == ui.share["state"] == "disabled"
    ui.receive("status", snapshot(row(PEER, "Hello")))  # asked before the approval: the page stands
    assert engine.grant.value == 1 and ui.mail_stage == "checking"
    with patch.object(app, "mail_clock", return_value=501):
        ui.receive("mailbox", page())
    assert engine.grant.value == 0 and ui.grant is None and not ui.pending and ui.next_status == 0
    text = ui.mail_text["text"]
    assert ui.mail_stage == "result" and text.startswith("Verified and saved 1 of 1 requested."), text
    assert "No removal was requested." in text and "unconfirmed" not in text
    assert ui.mail_go.manager == "" and ui.mail_end["text"] == "Close" and ui.send_button["state"] == "normal"
    ui.mail_end.invoke()
    assert not ui.mailbox and len(engine.calls) == 1
    assert draft(ui) == "Kept draft" and ui.recipient.get() == PEER
    assert ui.hint["text"] == "Cannot save history: disk full" and ui.hint["fg"] == app.ERROR
    # A second check is a new approval with a new number.
    reviewed(ui)
    ui.mail_go.invoke()
    assert mail_calls(engine)[1][:6] == (ME, SENDER, NODE, False, False, 2) and engine.grant.value == 2


def removal_is_chosen_for_each_page_and_never_reported_as_done():
    ui = connected()
    engine = reviewed(ui)
    assert ui.mail_check["state"] == "normal"
    ui.mail_remove.set(True)
    ui.mail_check.invoke()
    assert ui.mail_go["text"] == "Check this page, request removal" and ui.mail_effect["text"] == app.MAIL_REMOVE
    assert "does not confirm deletion" in app.MAIL_REMOVE and "cannot be recalled" in app.MAIL_REMOVE
    ui.mail_back.invoke()  # going back drops the tick with the page it was for
    ui.mail_go.invoke()
    assert ui.mail_stage == "review" and ui.mail_remove.get() is False and engine.calls == []
    ui.mail_remove.set(True)
    ui.mail_check.invoke()
    ui.mail_go.invoke()
    assert mail_calls(engine) == [(ME, SENDER, NODE, True, False, 1, mail_calls(engine)[0][6])]
    assert "already sent cannot be recalled" in ui.mail_text["text"]
    ui.receive("mailbox", page(status="partial", listed=5, requested=3, verified=3, cleanup_attempted=3, more=True))
    text = ui.mail_text["text"]
    assert "Removal attempted for 3. Deletion is unconfirmed" in text, text
    assert not re.search(r"\b(removed|deleted|erased)\b", text), text
    # More is listed: an offer, and nothing is requested by it or by taking it up.
    assert ui.mail_go.manager == "pack" and ui.mail_go["text"] == "Review next page" and len(engine.calls) == 1
    assert ui.mail_effect["text"] == app.MAIL_MORE
    ui.mail_go.invoke()
    assert ui.mail_stage == "review" and ui.mail_title["text"] == "Approve the next page" and len(engine.calls) == 1
    assert (ui.own.get(), ui.mail_sender.get(), ui.mail_node.get()) == (ME, SENDER, NODE)
    # The page before it was approved with removal. This one starts without, and cannot go on until it is ticked.
    assert ui.mail_remove.get() is False and ui.mail_go["state"] == "disabled" and "Tick the box" in ui.mail_effect["text"]
    ui.mail_go.invoke()
    ui.mail_approve()
    assert len(engine.calls) == 1 and engine.grant.value == 0
    ui.mail_remove.set(True)
    ui.mail_check.invoke()
    assert ui.mail_go["state"] == "normal"
    ui.mail_go.invoke()
    assert mail_calls(engine)[1][:6] == (ME, SENDER, NODE, True, True, 2)
    # Only the engine's own true on a partial page offers another. The offer is for the same scope or nothing.
    for reply in (page(status="partial", more=1), page(status="verified", more=True), page(status="partial"),
                  page(ok=False, status="link_lost", more=True), page(ok="yes", status="partial", more=True)):
        ui.receive("mailbox", reply)
        assert ui.mail_go.manager == "" and ui.mail_chain is None, reply
        ui.grant, ui.pending = dict(token=9, backend=engine, until=app.mail_clock() + 60, cleanup=True), "mailbox"
    ui.receive("mailbox", page(status="partial", listed=4, requested=3, verified=1, cleanup_attempted=1, more=True))
    assert ui.mail_go.manager == "pack"
    ui.mail_go.invoke()
    ui.mail_back.invoke()  # other addresses can be entered now, so the list that was offered is given up
    assert ui.mail_stage == "form" and ui.mail_chain is None and ui.mail_sender["state"] == "normal"
    ui.mail_go.invoke()
    ui.mail_go.invoke()
    assert mail_calls(engine)[2][:5] == (ME, SENDER, NODE, False, False)
    # A list that began with the copies kept continues that way. Removal is not offered for its next page.
    ui.receive("mailbox", page(status="partial", listed=4, requested=3, verified=2, more=True))
    text = ui.mail_text["text"]
    assert "Verified and saved 2 of 3" in text and "No removal was requested." in text
    assert "stay on the node" not in text and "not verified text" not in text
    ui.mail_go.invoke()
    assert ui.mail_check["state"] == "disabled" and "cannot be added" in ui.mail_effect["text"]
    ui.mail_remove.set(True)  # a tick that got past the disabled box
    ui.mail_approve()
    assert len(mail_calls(engine)) == 3
    ui.mail_remove.set(False)
    ui.mail_go.invoke()
    assert mail_calls(engine)[3][:5] == (ME, SENDER, NODE, False, True)
    # A removal attempt is never reported as confirmed deletion, even in a malformed result.
    for status in ("verified", "partial", "empty", "end_of_list", "invalid_grant", "invalid_page", "busy",
                   "cancelled", "expired", "profile_unavailable", "unsupported_version", "unavailable", "link_lost",
                   "request_failed", "invalid_list", "invalid_response", "readback_failed", "save_unconfirmed",
                   "close_failed", "stopped", "error", None, 7):
        for asked in (0, 2):
            result = page(status=status, ok=status in ("verified", "partial", "empty", "end_of_list"),
                          listed=2, requested=2, verified=2, cleanup_attempted=asked)
            text = app.mail_summary(result, bool(asked))
            assert ("deletion is unconfirmed" in text.lower()) == bool(asked), (status, text)
            assert not re.search(r"\b(removed|deleted|erased)\b|[0-9a-f]{32}", text), (status, text)
    empty = page(status="empty", listed=0, requested=0, verified=0)
    assert app.mail_summary(empty, True).endswith("No removal was requested.")


def approval_names_the_recipient_wide_request_and_local_sender_filter():
    ui = connected()
    reviewed(ui)
    review = ui.mail_text["text"]
    assert "any sender" in review and "decrypt" in review and "approved sender" in review
    assert "60 seconds" in review and app.MAIL_GRANT == 60 and ui.mail_remove.get() is False


def an_answer_cannot_outlive_focus_or_the_approval_deadline():
    for reason in ("expired", "elsewhere", "returned"):
        ui = connected()
        engine = reviewed(ui)
        ui.mail_remove.set(True)
        with patch.object(app.time, "monotonic", return_value=100), \
                patch.object(app.time, "CLOCK_BOOTTIME", 7, create=True), \
                patch.object(app.time, "clock_gettime", return_value=100, create=True) as clock:
            ui.mail_go.invoke()
            assert engine.grant.value == 1
            engine.events.put(("mailbox", page(status="partial", listed=5, requested=3, verified=3,
                                               cleanup_attempted=3, more=True)))
            if reason == "expired":
                clock.return_value = 160  # suspended, so monotonic() has not advanced
                assert not app.Grant(engine.grant, os.getppid(), 1, 160).allowed()
            else:
                ui.body.focus_set()
                if reason == "returned":
                    ui.mail_focus_out(types.SimpleNamespace(widget=ui.mailbox))
                    ui.mail_end.focus_set()  # back before the next idle check
                    assert engine.grant.value == 0
            ui.respond()  # one tick, with a successful reply already waiting
        assert engine.grant.value == 0 and not ui.grant and not ui.pending
        assert app.MAIL_UNKNOWN in ui.mail_text["text"] and ui.mail_text["fg"] == app.ERROR
        assert not ui.mail_more and ui.mail_chain is None and not ui.mail_go.manager


def a_bad_mailbox_reply_never_offers_more_or_denies_possible_removal():
    answer = page(status="partial", listed=4, requested=3, verified=2, cleanup_attempted=2, more=True)
    for data in (None, [], {}, dict(ok=False, status="error"), dict(answer, status=[]),
                 dict(answer, listed=65), dict(answer, requested=4), dict(answer, verified=True),
                 dict(answer, verified=-1), dict(answer, verified=4), dict(answer, cleanup_attempted=3),
                 dict(answer, cleanup_attempted=0), dict(answer, cleanup_attempted="2"),
                 {k: v for k, v in answer.items() if k != "cleanup_attempted"}):
        ui = connected()
        engine = reviewed(ui)
        ui.mail_remove.set(True)
        ui.mail_go.invoke()
        ui.receive("mailbox", data)
        assert not ui.grant and not ui.pending and engine.grant.value == 0
        assert not ui.mail_more and ui.mail_chain is None and not ui.mail_go.manager
        assert ui.mail_text["fg"] == app.ERROR and app.MAIL_UNKNOWN in ui.mail_text["text"], data
        assert "No removal" not in ui.mail_text["text"] and "Verified and saved" not in ui.mail_text["text"]
    # Failures before the removal stage cannot have a handoff count.
    for status in ("save_unconfirmed", "readback_failed", "stopped"):
        bad = page(ok=False, status=status, cleanup_attempted=1)
        assert not app.valid_mail_result(bad, True), status
        assert app.MAIL_UNKNOWN in app.mail_summary(bad, True)
    # A request or response failure after saving means it was the removal call.
    for status in ("request_failed", "invalid_response"):
        bad = page(ok=False, status=status, verified=1, cleanup_attempted=0)
        assert not app.valid_mail_result(bad, True), status
        assert app.MAIL_UNKNOWN in app.mail_summary(bad, True)
    unknown = app.mail_summary(page(ok=False, status="error", listed=0, requested=0, verified=0), True)
    assert app.MAIL_UNKNOWN in unknown and "No removal" not in unknown
    failed = app.mail_summary(page(ok=False, status="request_failed", cleanup_attempted=1), True)
    assert "Removal attempted for 1" in failed and "Deletion is unconfirmed" in failed


def a_withdrawn_page_stays_withdrawn_and_a_late_answer_changes_nothing():
    def offline(ui):
        ui.receive("status", dict(snapshot(), connected=False))

    ways = {"Cancel": lambda ui: ui.mail_end.invoke(),
            "Escape or the window's close button": lambda ui: ui.close_mailbox(),
            "the keyboard leaving the mailbox window": lambda ui: (ui.body.focus_set(), ui.respond()),
            "the keyboard leaving, seen when Tk is idle": lambda ui: (ui.recipient.focus_set(), ui.mail_watch()),
            "the time limit": lambda ui: ui.respond(),
            "the interface going offline": offline,
            "a failed status check": lambda ui: ui.receive("status", dict(ok=False, error="Cannot save history")),
            "closing Messenger": lambda ui: ui.close()}
    for way, act in ways.items():
        for removal in (False, True):
            ui = connected()
            ui.body.insert("1.0", "Kept draft")
            engine = reviewed(ui)
            ui.mail_remove.set(removal)
            with patch.object(app, "mail_clock", return_value=100):
                ui.mail_go.invoke()
                assert engine.grant.value == 1 and ui.mail_stage == "checking", way
            with patch.object(app, "mail_clock", return_value=160 if way == "the time limit" else 101):
                act(ui)
            # Withdrawn without the worker, which is still busy: nothing else can be asked of it yet.
            assert engine.grant.value == 0 and ui.grant is None and ui.pending == "mailbox", way
            text = ui.mail_text["text"]
            assert ui.mailbox and ui.mail_stage == "result" and app.MAIL_ENDED in text, (way, text)
            assert (app.MAIL_UNKNOWN in text) == removal and ui.mail_text["fg"] == app.ERROR, (way, text)
            assert ui.mail_go.manager == "" and ui.send_button["state"] == "disabled", way
            assert ui.backend is engine and not ui.stopping and draft(ui) == "Kept draft", way
            for _ in range(2):  # no way back to the page, from the window or from its code
                ui.mail_next()
                ui.mail_approve()
            assert len(mail_calls(engine)) == 1 and engine.grant.value == 0, way
            ui.receive("mailbox", page(status="partial", listed=9, requested=3, verified=3, cleanup_attempted=3,
                                       more=True))
            assert ui.mail_text["text"] == text and ui.mail_go.manager == "" and ui.mail_chain is None, way
            assert engine.grant.value == 0 and not ui.pending and ui.mail_stage == "result", way
            if way not in ("the interface going offline", "a failed status check"):
                assert ui.send_button["state"] == "normal", way
            ui.mail_end.invoke()
            assert not ui.mailbox and len(mail_calls(engine)) == 1, way
    # The answer to a page whose window was closed re-opens nothing and only frees the worker.
    ui = connected()
    engine = reviewed(ui)
    ui.mail_go.invoke()
    ui.mail_end.invoke()
    ui.mail_end.invoke()
    assert not ui.mailbox and engine.grant.value == 0 and ui.mail_button["state"] == "disabled"
    ui.mail_button.invoke()
    assert not ui.mailbox  # the worker has not answered yet
    ui.receive("mailbox", page(status="partial", more=True))
    assert not ui.mailbox and not ui.pending and ui.mail_button["state"] == "normal" and not ui.mail_more
    # A reply to anything else never moves the mailbox window, and a mailbox reply never frees a pending Send.
    reviewed(ui)
    ui.receive("announce", snapshot())
    assert ui.mail_stage == "review" and engine.grant.value == 0
    ui.mail_end.invoke()
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Text")
    ui.send_button.invoke()
    ui.receive("mailbox", page(status="partial", more=True))
    assert ui.pending == "send" and ui.body["state"] == "disabled" and not ui.mailbox


def a_page_ends_with_its_session_and_never_reaches_the_next_one():
    for removal in (False, True):
        ui = connected()
        ui.body.insert("1.0", "Kept draft")
        engine = reviewed(ui)
        ui.mail_remove.set(removal)
        ui.mail_go.invoke()
        assert engine.grant.value == 1
        lost(ui)  # the engine ends unasked while the page is with it
        assert engine.grant.value == 0 and not ui.mailbox and ui.grant is None and not ui.pending
        text = ui.hint["text"]  # said once, with what else the stop leaves unknown
        assert "A mailbox check was interrupted. Messages it had saved stay in your inbox." in text, text
        assert text == ui.stopped and ui.hint["fg"] == app.ERROR and not ui.mail_lost
        assert (app.MAIL_UNKNOWN in text) == removal and draft(ui) == "Kept draft", text
        assert ui.mail_button["state"] == "disabled"
        ui.mail_button.invoke()
        assert not ui.mailbox
        fresh = reconnect(ui)
        ui.receive("start", snapshot())
        assert fresh is not engine and fresh.grant.value == 0 and engine.grant.value == 0
        ui.receive("mailbox", page(status="partial", more=True))  # nothing of the old session carries over
        assert not ui.mailbox and not ui.mail_more and fresh.calls == [SUBMITTED] and fresh.grant.value == 0
        reviewed(ui)
        ui.mail_go.invoke()
        assert mail_calls(fresh)[0][:6] == (ME, SENDER, NODE, False, False, 2) and engine.grant.value == 0
        assert fresh.grant.value == 2
    # Closing Messenger: the first request ends the check and says so, the second closes.
    ui = connected()
    engine = reviewed(ui)
    ui.mail_go.invoke()
    ui.close()
    assert engine.grant.value == 0 and "Close again to exit" in ui.mail_text["text"] and not ui.stopping
    ui.close()
    assert not ui.mailbox and ui.stopping and engine.calls[-1] == ("shutdown", ())
    ui.receive("mailbox", page(status="partial", more=True))  # while closing, an answer only frees the worker
    assert not ui.mailbox and not ui.pending and engine.grant.value == 0
    # A stop under an open form or review closes the window with the session.
    for stop in (lambda ui: ui.receive("exit", LOST), lambda ui: ui.shut_down()):
        ui = connected()
        engine = reviewed(ui)
        stop(ui)
        assert not ui.mailbox and ui.stopping and engine.grant.value == 0 and not mail_calls(engine)
        ui.open_mailbox()
        assert not ui.mailbox


def the_mailbox_is_never_offered_by_a_failed_send_and_needs_an_idle_session():
    ui = connected()
    engine = ui.backend
    ui.to_address.set(PEER)
    ui.body.insert("1.0", "Kept draft")
    for reply in (dict(ok=False, error="Path requested. Ask the recipient to announce, then retry."),
                  dict(ok=False, error="Not sent", path_peer=PEER, path_state="missing_path"),
                  dict(ok=False, error="Delivery timed out.")):
        ui.send_button.invoke()
        assert ui.mail_button["state"] == "disabled"  # nothing else while a Send is with the worker
        ui.mail_button.invoke()
        assert not ui.mailbox
        ui.receive("send", reply)
        said = " ".join((ui.hint["text"], ui.guide["text"], banner(ui), ui.verify["text"])).lower()
        assert not ui.mailbox and "mailbox" not in said and "propagation" not in said and "node" not in said, said
        assert not mail_calls(engine) and engine.grant.value == 0 and draft(ui) == "Kept draft"
        ui.receive("status", snapshot())
        assert not ui.mailbox and Widget.focus is not ui.mail_button
    assert ui.mail_button["state"] == "normal"
    # No session, no saved history, an engine that could not see a page withdrawn: no window and no page.
    for name, broken, mended in (
            ("offline", lambda: ui.receive("status", dict(snapshot(), connected=False)),
             lambda: ui.receive("status", snapshot())),
            ("unsaved history", lambda: ui.receive("status", dict(ok=False, error="Cannot save history")),
             lambda: ui.receive("status", snapshot())),
            ("no shared memory", lambda: setattr(engine, "grant", None),
             lambda: setattr(engine, "grant", types.SimpleNamespace(value=0))),
            ("another profile address", lambda: setattr(ui, "address", OTHER), lambda: setattr(ui, "address", ME)),
            ("the keyboard elsewhere", lambda: ui.body.focus_set(), lambda: ui.mail_end.focus_set())):
        reviewed(ui)
        broken()
        ui.update_actions()
        if name not in ("another profile address", "the keyboard elsewhere"):  # those two are checked at approval
            assert ui.mail_go["state"] == "disabled" and ui.mail_effect["text"] == app.MAIL_WAIT, name
        ui.mail_go.invoke()
        ui.mail_approve()
        assert not mail_calls(engine) and ui.grant is None and not ui.pending and ui.mail_stage == "review", name
        if name == "the keyboard elsewhere":  # the one refusal the review cannot show beforehand
            assert ui.mail_effect["text"] == app.MAIL_FRONT and ui.mail_effect["fg"] == app.ERROR
        ui.mail_end.invoke()
        if name not in ("another profile address", "the keyboard elsewhere"):
            assert ui.mail_button["state"] == "disabled", name
            ui.mail_button.invoke()
            assert not ui.mailbox, name
        mended()
        ui.update_actions()
        assert ui.mail_button["state"] == "normal", name
    # A full request queue: the page is withdrawn at once and nothing stays pending.
    reviewed(ui)
    with patch.object(engine, "call", side_effect=queue.Full):
        ui.mail_go.invoke()
    assert engine.grant.value == 0 and ui.grant is None and not ui.pending and ui.mail_stage == "result"
    assert "could not be started" in ui.mail_text["text"] and draft(ui) == "Kept draft"


def the_worker_drops_a_page_the_moment_the_window_withdraws_it():
    here = os.getppid()
    shared = types.SimpleNamespace(value=5)
    with patch.object(app, "mail_clock", return_value=100):
        grant = app.Grant(shared, here, 5, 160)
        assert grant.allowed() is True and grant.allowed() is True
        shared.value = 0
        assert grant.allowed() is False
        shared.value = 5  # the same number again is not the same approval
        assert grant.allowed() is False
        assert app.Grant(shared, here, 6, 160).allowed() is False  # a number the window does not stand behind
        assert app.Grant(shared, here + 1, 5, 160).allowed() is False  # the window's process is gone
        late = app.Grant(shared, here, 5, 160)
    with patch.object(app, "mail_clock", return_value=160):
        assert late.allowed() is False
    with patch.object(app, "mail_clock", return_value=100):
        assert late.allowed() is False
    # The engine's entry point gets the reviewed values and a live grant, or is never reached.
    api = types.SimpleNamespace(check=Mock(return_value='{"ok": true, "status": "empty"}'))
    with patch.dict(sys.modules, mailbox_api=api), patch.object(app, "mail_clock", return_value=100):
        assert app.check_mailbox(shared, here, ME, SENDER, NODE, True, False, 5, 160) == api.check.return_value
        (recipient, sender, node, cleanup, grant, more), = (call.args for call in api.check.call_args_list)
        assert (recipient, sender, node, cleanup, more) == (ME, SENDER, NODE, True, False)
        assert isinstance(grant, app.Grant) and grant.allowed() is True
        shared.value = 0
        assert grant.allowed() is False
        shared.value = 5
        for token, until in ((0, 160), (True, 160), ("5", 160), (5.0, 160), (5, 100), (5, 99), (5, 166), (5, "160"),
                             (5, None), (5, True)):
            reply = json.loads(app.check_mailbox(shared, here, ME, SENDER, NODE, False, False, token, until))
            assert reply == dict(ok=False, status="error"), (token, until)
        assert json.loads(app.check_mailbox(None, here, ME, SENDER, NODE, False, False, 5, 160))["status"] == "error"
        assert api.check.call_count == 1
        api.check.side_effect = OSError(f"profile of {ME}")
        assert app.check_mailbox(shared, here, ME, SENDER, NODE, False, False, 5, 160) == (
            '{"ok": false, "status": "error"}')



class Channel:
    """The worker's end of its pipe, in this process: the requests it will read and the answers it gave."""

    def __init__(self, *requests):
        self.requests = [r if isinstance(r, bytes) else json.dumps(r).encode() for r in requests]
        self.answers, self.closed = [], False

    def recv_bytes(self, limit):
        if not self.requests:
            raise EOFError
        return self.requests.pop(0)

    def send_bytes(self, data):
        self.answers.append(json.loads(data))

    def close(self):
        self.closed = True


def engine_double(usb=True):
    """Stands in for the engine module on the worker's side. With usb it has the agreed start_linux_usb, which the
    engine in this tree may not have yet."""
    fine = json.dumps(dict(ok=True, connected=False, address=ME, messages=[]))
    double = types.SimpleNamespace(**{name: Mock(return_value=fine)
                                      for name in ("start", "send", "status", "announce", "shutdown")})
    if usb:  # a USB start counts only once its radio is online. A TCP server may still be waiting.
        double.start_linux_usb = Mock(return_value=fine.replace("false", "true"))
    return double


class Driver:
    """Stands in for the pinned driver on the worker's side: its class, whose comparison and retry loop a USB start
    replaces, and a radio the engine lists. `sound` is what the driver's own comparison says, `off` what the radio
    reports when it is asked to switch off: one state, several a moment apart, none, or the error the port raises.
    No port and no Reticulum."""
    loops = 0  # how often the driver's own retry loop was entered, on any radio

    def __init__(self, sound=True, off=0, **heard):
        asked = dict(frequency=868000000, bandwidth=125000, txpower=14, sf=8, state=1)
        vars(self).update(asked, **{"r_" + key: heard.get(key, value) for key, value in asked.items()})
        self.sound, self.reports, self.sent = sound, off, []
        self.detached, self.online, self.detected, self.open_port, self.display = False, sound, True, Mock(), None

    def validateRadioState(self):
        self.compared_online = self.online  # what the driver's read thread goes by while this waits and compares
        return self.sound

    def reconnect_port(self):
        Driver.loops += 1

    def process_incoming(self, data):
        """As the driver's read thread hands on each packet the radio heard: to Transport, its owner."""
        if data:
            self.owner.inbound(data, self)

    def detach(self):
        """As the driver's close: the display first, then the off request, and no word about a port that fails."""
        self.detached = True
        try:
            if self.display:
                raise self.display
            self.setRadioState(0)
        except OSError:
            pass

    def setRadioState(self, state):
        self.sent.append(state)
        if isinstance(self.reports, Exception):
            raise self.reports
        self.state = state
        reports = self.reports if type(self.reports) is tuple else (self.reports,)
        for n, report in enumerate(reports):  # the first at once, each further one a moment later, () none at all
            if n:
                threading.Timer(0.05 * n, setattr, (self, "r_state", report)).start()
            else:
                self.r_state = report


@contextmanager
def driver(*radios):
    """What the worker imports of Reticulum for a USB start, as stand-ins: the driver's class and the radios."""
    listed = list(radios)
    spec = importlib.util.find_spec("RNS")  # the USB review finds its pinned parser through this, without importing
    with patch.dict(sys.modules, {"RNS": types.SimpleNamespace(Transport=types.SimpleNamespace(interfaces=listed),
                                                               __spec__=spec),
                                  "RNS.Interfaces": types.SimpleNamespace(),
                                  "RNS.Interfaces.RNodeInterface": types.SimpleNamespace(RNodeInterface=Driver)}):
        try:
            yield listed
        finally:
            app.LOST.clear()
            Driver.loops = 0


def cannot_open(radio):
    try:
        radio.open_port()
    except OSError:
        return True


def engine_calls(engine):
    return [(name, call.args) for name, entry in vars(engine).items() for call in entry.call_args_list]


def refusal(call, *args):
    try:
        call(*args)
    except usb_profile.Refused as reason:
        return str(reason)
    raise AssertionError(f"accepted {args!r:.300}")


def a_worker_refuses_another_build_and_what_its_own_does_not_serve():
    start = ["start", [str(PROFILE), "127.0.0.1", 4242, "Local"]]
    page = ["mailbox", [ME, SENDER, NODE, False, False, 1, 160]]
    other = "private" if app.MODE == "direct" else "direct"
    api = types.SimpleNamespace(check=Mock())  # a mailbox module that could be imported
    shared = types.SimpleNamespace(value=1)
    # The window of another build, as after an upgrade under an open window: refused, and no engine is imported.
    # sys.modules holds None for it here, so an import would raise.
    for build in (None, (other, app.VERSION), (app.MODE, "0.1.0~alpha25-1"), list(app.BUILD), app.MODE):
        channel = Channel(start, ["status", []])
        with patch.dict(sys.modules, messenger=None, mailbox_api=api):
            app.serve(channel, None, shared, build, os.getpid())
        assert channel.answers == [dict(ok=False, error=app.STALE, untouched=True)] and channel.closed, build
    # What no build serves, what is malformed, and in Direct a mailbox page: refused before any import.
    unserved = [["purge", []], ["start_linux_usb", [str(PROFILE), "Local", "x"]], ["mailbox_submit", []], [7, []],
                [None, []], ["status", {}], ["status", [1]], ["start", [str(PROFILE)]], ["send", [PEER]],
                ["send", [PEER, "Same", "ab" * 32, 1]], ["announce", [PEER]],
                ["mailbox", [ME]], b"not json", b"[1]", b'{"op": "start"}', b'"ab"', b"\xff"]
    for request in unserved + ([page] if app.MODE == "direct" else []):
        channel = Channel(request, start)
        with patch.dict(sys.modules, messenger=None, mailbox_api=api):
            app.serve(channel, None, shared, app.BUILD, os.getpid())
        assert channel.answers == [dict(ok=False, error=app.NOT_SERVED)] and channel.closed, request
    # In a running session a refused request changes nothing, and the session goes on.
    engine = engine_double()
    channel = Channel(start, ["purge", []], page if app.MODE == "direct" else ["purge", [1]], ["status", []],
                      ["shutdown", []], ["status", []])
    with patch.dict(sys.modules, messenger=engine, mailbox_api=api):
        app.serve(channel, None, shared, app.BUILD, os.getpid())
    assert [answer["ok"] for answer in channel.answers] == [True, False, False, True, True]
    assert engine_calls(engine) == [("start", tuple(start[1])), ("status", ()), ("shutdown", ())]
    api.check.assert_not_called()
    assert app.served("mailbox") == (app.MODE == "private") and not app.served("Mailbox")
    if app.MODE == "private":  # the same request reaches the mailbox entry point with the worker's own grant
        channel = Channel(start, page, ["shutdown", []])
        with patch.dict(sys.modules, messenger=engine), patch.object(
                app, "check_mailbox", return_value='{"ok": true, "status": "empty"}') as check:
            app.serve(channel, None, shared, app.BUILD, 4141)
        check.assert_called_once_with(shared, 4141, *page[1])
        assert channel.answers[1] == dict(ok=True, status="empty")


def a_worker_retries_only_through_an_engine_that_takes_the_id():
    """A retry is send() with the saved message's ID as a third argument. An engine without it is never asked,
    because it could make a new message of it or fail. Verify the integrated engine receives the retry."""
    import messenger  # app.py has put the engine's folder on the path
    ident = "ab" * 32
    fine = json.dumps(dict(ok=True, connected=True, address=ME, messages=[]))
    made = []

    def contract(destinationHex, body, retry_id=None, *, radio_attempt=None):
        made.append((destinationHex, body, retry_id))
        return fine

    def older(destinationHex, body, *, radio_attempt=None):  # the base engine's signature
        made.append((destinationHex, body))
        return fine

    requests = (SUBMITTED, ["send", [PEER, "Same", ident]], ["send", [PEER, "New"]], ["status", []],
                ["shutdown", []])
    for send, answers, calls in (
            (contract, [True] * 5, [(PEER, "Same", ident), (PEER, "New", None)]),
            (older, [True, app.NO_RETRY, True, True, True], [(PEER, "New")])):
        engine, made[:] = engine_double(), []
        engine.send = send
        channel = Channel(*requests)
        with patch.dict(sys.modules, messenger=engine, mailbox_api=None):
            app.serve(channel, None, None, app.BUILD, os.getpid())
        assert [a["ok"] or a["error"] for a in channel.answers] == answers and made == calls, channel.answers
        assert [(name, call.args) for name in ("start", "status", "shutdown")
                for call in getattr(engine, name).call_args_list] == [SUBMITTED, ("status", ()), ("shutdown", ())]
    assert not app.retries(older, [PEER, "Same", ident]) and app.retries(messenger.send, [PEER, "Same", ident])
    assert "Nothing was sent." in app.NO_RETRY
    engine = engine_double()
    engine.send = messenger.send  # real engine, no session, no radio
    channel = Channel(SUBMITTED, ["send", [PEER, "Same", ident]], ["shutdown", []])
    with patch.dict(sys.modules, messenger=engine, mailbox_api=None), patch.object(messenger, "_session", None):
        app.serve(channel, None, None, app.BUILD, os.getpid())
    assert channel.answers[1] == dict(ok=False, error="Start a profile first.") and channel.answers[2]["ok"]


def the_worker_and_its_pipe_pass_the_history_contract_through_unchanged():
    """An unsaved status with its rows, a start that never began and a failed stop reach the window as the engine
    gave them: neither the worker nor the window's end of the pipe drops a field."""
    unsaved, never = memory(row(PEER, "Held")), dict(ok=False, started=False, error="Nothing was started.")
    stop = dict(ok=False, history="unsaved", error="Stopped with unsaved history. Check storage before restarting.")
    fine = dict(ok=True, connected=True, address=ME, messages=[])
    for answers in ([fine, unsaved, stop], [never]):
        engine = engine_double()
        engine.start.return_value, engine.status.return_value, engine.shutdown.return_value = map(json.dumps, (
            answers[0], unsaved, stop))
        channel = Channel(SUBMITTED, ["status", []], ["shutdown", []])
        with patch.dict(sys.modules, messenger=engine, mailbox_api=None):
            app.serve(channel, None, None, app.BUILD, os.getpid())
        assert channel.answers == answers
        backend = app.Backend.__new__(app.Backend)
        backend.commands, backend.events, backend.pipe = Mock(), queue.Queue(), Channel(*answers)
        backend.commands.get.side_effect = [SUBMITTED, ("status", ()), ("shutdown", ())]
        backend.exchange()
        assert [answer for _, answer in backend.events.queue] == answers


def a_refused_start_or_stop_keeps_the_session():
    """The pipe and the window must agree on which requests can end a running session."""
    requests = [SUBMITTED, ("start", ()), ("shutdown", (1,)), ("shutdown", None)]
    refused = dict(ok=False, error=app.NOT_SERVED)
    fine = dict(ok=True)
    failed = dict(ok=False, error="Could not save history.")
    # Requests already on the wire, including a valid-looking second start, never reach an adapter.
    for tail in ([], [("status", ()), ("shutdown", ())]):
        engine = engine_double()
        engine.shutdown.return_value = json.dumps(failed)
        channel = Channel(SUBMITTED, *requests, *tail)
        with patch.dict(sys.modules, messenger=engine, mailbox_api=None):
            app.serve(channel, None, None, app.BUILD, os.getpid())
        assert channel.closed and channel.answers[1:1 + len(requests)] == [refused] * len(requests)
        assert engine_calls(engine) == [SUBMITTED] + tail[:1] + [("shutdown", ())]
        if tail:
            assert channel.answers[-2]["ok"] and channel.answers[-1] == failed
        else:  # EOF after the refusal must still stop the live engine exactly once.
            assert len(channel.answers) == 1 + len(requests)

    # A duplicate can queue before the first reply. The exchange thread serializes the decision.
    # Never tell the window that a rejected command was a failed launch or a completed stop.
    backend = app.Backend.__new__(app.Backend)
    backend.commands, backend.events, backend.pipe = Mock(), queue.Queue(), Channel(fine, fine, failed)
    backend.commands.get.side_effect = [SUBMITTED, *requests, ("status", ()), ("shutdown", ())]
    backend.exchange()
    assert backend.pipe.closed and backend.pipe.answers == [["start", list(SUBMITTED[1])],
                                                            ["status", []], ["shutdown", []]]
    assert list(backend.events.queue) == ([("start", fine)] + [("refused", refused)] * len(requests)
                                           + [("status", fine), ("shutdown", failed)])
    # A real failure on the first start ends the exchange before any queued recovery attempt.
    backend.commands, backend.events, backend.pipe = Mock(), queue.Queue(), Channel(failed)
    backend.commands.get.side_effect = [SUBMITTED, SUBMITTED]
    backend.exchange()
    assert backend.pipe.closed and len(backend.pipe.answers) == 1
    assert list(backend.events.queue) == [("start", failed)]


def a_local_profile_starts_only_as_it_was_reviewed():
    with driver():
        local_profile_start()


def local_profile_start():
    """The worker's side of Connect and Reconnect. The engine is a double, so nothing is opened or started."""
    local, tcp = (str(PROFILE), "", 0, "Local"), (str(PROFILE), "127.0.0.1", 4242, "Local")
    config = profile_file()
    if app.MODE == "private":
        seen, engine = app.config_digest(PROFILE), engine_double()
        assert json.loads(app.begin(engine, seen, *local))["ok"] and engine_calls(engine) == [("start", local)]
        # Any profile is the user's own business here, also one with several interfaces.
        config.write_bytes(b"[reticulum]\n[interfaces]\n[[One]]\ntype = AutoInterface\n[[Two]]\ntype = AutoInterface\n")
        many, engine = app.config_digest(PROFILE), engine_double()
        for approved in (None, seen, many.hex(), (many, ""), b"", True):  # nothing approved starts nothing
            assert json.loads(app.begin(engine, approved, *local)) == dict(ok=False, error=app.CONFIG_CHANGED, untouched=True)
        assert not engine_calls(engine)
        assert json.loads(app.begin(engine, many, *local))["ok"]
        config.unlink()
        assert json.loads(app.begin(engine, many, *local)) == dict(ok=False, error=app.CONFIG_CHANGED, untouched=True)
        assert json.loads(app.begin(engine, None, *tcp))["ok"]
        assert engine_calls(engine) == [("start", local), ("start", tcp)]
        return
    # Written as a person would, with a comment, an indent and another spelling of yes. The engine gets none of it.
    original = ("# my radio\n" + USB.format(port=PORT).replace("enabled = yes", "  enabled = True")).encode()
    config.write_bytes(original)
    found = usb_profile.inspect(PROFILE)
    digest = app.config_digest(PROFILE)
    assert found["source_digest"] == digest
    approved, engine = (found["config"], found["node"], digest), engine_double()
    assert json.loads(app.begin(engine, approved, *local))["ok"]
    assert engine_calls(engine) == [("start_linux_usb", (str(PROFILE), "Local", found["config"]))]
    handed = engine.start_linux_usb.call_args.args[2]  # exactly the reviewed bytes, bounded, in canonical form
    assert type(handed) is bytes and 0 < len(handed) <= 16 * 1024 and usb_profile.review(handed)["config"] == handed
    assert handed == USB.format(port=PORT).encode()
    # The driver has made its one attempt when the engine answers. A radio that is not online then is a failed
    # start: the driver's retries are ended, it can open no port again, and the answer says what the radio was told.
    def radio(**heard):
        asked = dict(frequency=868000000, bandwidth=125000, txpower=14, sf=8, state=1)
        noted = {key: heard.pop(key) for key in ("unconfirmed", "off", "detected") if key in heard}
        return types.SimpleNamespace(detached=False, online=False, open_port=Mock(), **asked, **noted,
                                     **{"r_" + key: heard.get(key, value) for key, value in asked.items()})

    silent = radio(frequency=None, bandwidth=None, txpower=None, sf=None, state=None, detected=False)
    silent.state = 0  # never told to switch on
    answered = radio(detected=True)
    answered.state = 0  # it answered as an RNode, and the port failed before it was told to switch on
    told, lost_on = app.USB_UNCONFIRMED.format, app.USB_START_LOST + app.USB_ASKED + app.USB_MAYBE_ON
    for device, said in ((silent, app.USB_SILENT), (answered, app.USB_START_LOST + app.USB_NOT_ASKED),
                         # Told to switch on, and the driver never came to compare: only a failed port does that,
                         # whatever had come back by then. Nothing is said about settings nobody compared.
                         (radio(detected=True), lost_on), (radio(bandwidth=250000, state=None), lost_on),
                         (radio(frequency=None, txpower=17, detected=True), lost_on),
                         # What the start's own off request found, below, decides the rest of the line.
                         (radio(unconfirmed="bandwidth", off=True), told("bandwidth") + app.USB_OFF),
                         (radio(unconfirmed="your settings in time", off=True),
                          told("your settings in time") + app.USB_OFF),
                         (radio(unconfirmed="power", off=False),
                          told("power") + app.USB_NOT_OFF + app.USB_MAYBE_ON)):
        with patch.dict(sys.modules, RNS=types.SimpleNamespace(Transport=types.SimpleNamespace(interfaces=[device]))):
            assert app.stand_down() == said, said
        assert device.detached and cannot_open(device), "the stopped driver could open its port again"
    late = radio(frequency=868000040)  # within the driver's tolerance by the time the worker looks
    assert app.unconfirmed(late) == "your settings in time" and app.unconfirmed(radio(txpower=17, state=None)) == \
        "power, that it is on"
    said = (app.USB_SILENT, app.USB_UNCONFIRMED, app.USB_OFF, app.USB_NOT_OFF, app.USB_MAYBE_ON, app.USB_LOST,
            app.USB_STALLED, app.USB_START_LOST, app.USB_ASKED, app.USB_NOT_ASKED)
    assert "by itself" in app.USB_SILENT and "may still be on" in app.USB_MAYBE_ON and "Studio" in app.USB_MAYBE_ON
    # No line says standby, which nobody checked, or advises unplugging, which leaves a board with a battery on.
    assert not any("standby" in text or "unplug" in text.lower() for text in said)
    assert "may" not in app.USB_OFF and "reported that it is off" in app.USB_OFF
    assert "by itself" in app.USB_NOT_ASKED and "not asked to switch off" in app.USB_ASKED
    for reply in (dict(ok=True, connected=False, address=ME, messages=[]), dict(ok=True, address=ME)):
        waiting = engine_double()
        waiting.start_linux_usb.return_value = json.dumps(reply)
        with patch.object(app, "stand_down", return_value="Stopped.") as stood:
            assert json.loads(app.begin(waiting, approved, *local)) == dict(ok=False, error="Stopped."), reply
        stood.assert_called_once_with()
        assert len(engine_calls(waiting)) == 1
    with patch.object(app, "stand_down") as stood:
        assert json.loads(app.begin(engine_double(), approved, *local))["ok"]  # online: left alone
    stood.assert_not_called()
    # Nothing approved, or anything but exactly what was reviewed, starts nothing.
    engine, text = engine_double(), found["config"]
    for wrong in (None, text, (text,), (text, PORT), (text.decode(), PORT, digest), (b"", PORT, digest),
                  (text + b"\n", PORT, digest), (bytearray(text), PORT, digest), [text, PORT, digest],
                  (text, PORT, bytearray(digest)), (text, PORT, b""), digest, True):
        assert json.loads(app.begin(engine, wrong, *local)) == dict(ok=False, error=app.CONFIG_CHANGED, untouched=True), wrong
    # The port leads elsewhere than at the review. A stand-in for a link under by-id that now names another device.
    assert json.loads(app.begin(engine, (text, "/dev/ttyACM9", digest), *local)) == dict(ok=False, error=app.PORT_CHANGED, untouched=True)
    # Removing a comment or normalizing whitespace leaves the same canonical bytes.
    for data, reason in ((USB.format(port=PORT), app.CONFIG_CHANGED),
                         (USB.format(port=PORT).replace("txpower = 14", "txpower = 13"), app.CONFIG_CHANGED),
                         (USB.format(port=PORT) + "[[Second]]\ntype = AutoInterface\nenabled = yes\n", "exactly one"),
                         (USB.format(port="/dev/serial/by-id/usb-unplugged-if00"), "no device at")):
        config.write_bytes(data.encode())
        answer = json.loads(app.begin(engine, approved, *local))
        assert not answer["ok"] and reason in answer["error"], answer
    # A virtual port that is unplugged after the review.
    master, slave = os.openpty()
    profile_file(USB.format(port=os.ttyname(slave)).encode())
    was = usb_profile.inspect(PROFILE)
    os.close(slave)
    os.close(master)
    old_review = (was["config"], was["node"], was["source_digest"])
    assert "no device at" in json.loads(app.begin(engine, old_review, *local))["error"]
    config.unlink()
    assert "Cannot read reticulum/config" in json.loads(app.begin(engine, approved, *local))["error"]
    assert not engine_calls(engine)
    # An engine without the agreed entry point: a clear mismatch, and never the raw profile through start().
    profile_file(original)
    old = engine_double(usb=False)
    assert json.loads(app.begin(old, approved, *local)) == dict(ok=False, error=app.NO_USB_START, untouched=True)
    assert not engine_calls(old) and "start_linux_usb" in app.NO_USB_START
    assert json.loads(app.begin(engine, None, *tcp))["ok"] and engine_calls(engine) == [("start", tcp)]  # TCP as ever


def a_usb_radio_is_asked_off_once_and_never_opened_again():
    """The worker's side of the three things the pinned driver does not do by itself: ask a radio off again whose
    readback differed, stop for good when an online port is lost, and say so to the window."""
    local = (str(PROFILE), "", 0, "Local")
    profile_file()
    found = usb_profile.inspect(PROFILE)
    approved = (found["config"], found["node"], found["source_digest"])
    compare, loop = Driver.validateRadioState, Driver.reconnect_port

    def start(radio, engine=None, attempt=None):
        """One USB start whose engine constructs this radio, as the pinned driver would: its comparison, and the
        end of its read thread, happen inside the engine's call. `attempt` is what the driver's attempt does."""
        engine = engine or engine_double()
        with driver(radio) as listed:
            def construct(*args):
                # Both are replaced on the class, and only while the engine starts.
                assert Driver.validateRadioState is not compare and Driver.reconnect_port is not loop
                assert "reconnect_port" not in vars(radio)
                if attempt:
                    attempt(radio)
                else:
                    # The driver's read thread acts on a board's restart frame only for a radio that is online, and
                    # the driver sets that half a second after its request to switch on. A restart in between
                    # would end at an online radio that is off. So it holds from the comparison on, which follows
                    # the request at once, and no longer than the comparison holds.
                    radio.online = False
                    sound = radio.validateRadioState()
                    assert radio.compared_online, "a restart frame during the comparison is ignored"
                    assert radio.online == sound, "a radio whose report differed is left as online"
                    if not sound:
                        radio.reconnect_port()  # the driver closed the port itself, and its read thread ended
                return json.dumps(dict(ok=True, connected=radio.online and not radio.detached, address=ME, messages=[]))
            engine.start_linux_usb = Mock(side_effect=construct)
            answer = json.loads(app.begin(engine, approved, *local))
            assert Driver.validateRadioState is compare and Driver.reconnect_port is loop and listed == [radio]
            assert "reconnect_port" in vars(radio) and Driver.loops == 0, "the driver's own retry loop can run"
            assert "detach" in vars(radio) and "setRadioState" not in vars(radio)
        return answer

    # A radio that confirms its settings is asked nothing more, and from then on only its own port loss stops it.
    fine = Driver()
    assert start(fine)["ok"] and fine.sent == [] and not hasattr(fine, "unconfirmed") and not fine.detached
    assert not app.LOST.is_set()
    fine.reconnect_port()  # what the driver's read thread calls when the port fails
    assert fine.detached and cannot_open(fine) and app.LOST.is_set() and Driver.loops == 0 and fine.sent == []
    app.LOST.clear()
    # A differing readback: one off request on the same port, and the line says what the radio answered to it.
    # A report of off that is followed by a report of on is not a radio that is off.
    with patch.object(app, "OFF_WAIT", 0.2):
        for radio, tail in ((Driver(False, 0, bandwidth=250000), app.USB_OFF),
                            (Driver(False, 1, bandwidth=250000), app.USB_NOT_OFF + app.USB_MAYBE_ON),
                            (Driver(False, None, bandwidth=250000), app.USB_NOT_OFF + app.USB_MAYBE_ON),
                            (Driver(False, (0, 1), bandwidth=250000), app.USB_NOT_OFF + app.USB_MAYBE_ON),
                            (Driver(False, (1, 0), bandwidth=250000), app.USB_OFF),
                            (Driver(False, OSError("gone"), bandwidth=250000), app.USB_NO_OFF + app.USB_MAYBE_ON)):
            answer = start(radio)
            assert answer == dict(ok=False, error=app.USB_UNCONFIRMED.format("bandwidth") + tail), answer
            assert radio.sent == [0] and radio.detached and cannot_open(radio)
            app.LOST.clear()
        # A report of off from before the request, such as the radio's answer to the request to switch on, is no
        # answer to it. This radio says nothing more.
        stale = Driver(False, (), state=0)
        assert start(stale) == dict(ok=False, error=app.USB_UNCONFIRMED.format("that it is on") + app.USB_NOT_OFF
                                    + app.USB_MAYBE_ON) and stale.sent == [0] and stale.r_state is None
        app.LOST.clear()
        failing = engine_double()
        try:  # the driver's class is as it was even when the engine's start raises
            with driver():
                failing.start_linux_usb = Mock(side_effect=RuntimeError("synthetic"))
                app.begin(failing, approved, *local)
            raise AssertionError("the engine's error was swallowed")
        except RuntimeError:
            assert Driver.validateRadioState is compare and Driver.reconnect_port is loop
    # The port fails while the driver makes its attempt, so its read thread ends before the engine has answered.
    # The driver's own loop, which would open the path again five seconds later, never runs, also when the driver
    # goes on to call the radio online. The line says how far the attempt had come, and nothing about settings.
    def lost_after_on(radio):
        assert radio.validateRadioState()
        radio.reconnect_port()
        radio.online = True  # as the driver's constructor does, 0.3 s after its comparison

    def lost_before_on(radio):
        radio.state, radio.online = 0, False
        radio.reconnect_port()

    def never_answered(radio):
        radio.state, radio.detected, radio.online = 0, False, False
        radio.reconnect_port()

    for attempt, said in ((lost_after_on, app.USB_START_LOST + app.USB_ASKED + app.USB_MAYBE_ON),
                          (lost_before_on, app.USB_START_LOST + app.USB_NOT_ASKED), (never_answered, app.USB_SILENT)):
        radio = Driver()
        assert start(radio, attempt=attempt) == dict(ok=False, error=said), attempt.__name__
        assert radio.detached and cannot_open(radio) and radio.sent == []
        app.LOST.clear()
    # The worker. Once the port is lost nothing more reaches the engine but the stop that saves history, every
    # request gets the same answer, and the process ends. TCP and requests before the loss are as ever.
    request = ["start", list(local)]
    for stop, said in ((dict(ok=True), app.USB_LOST), (dict(ok=False, error="Stopped with unsaved history."),
                                                       app.USB_LOST + " Stopped with unsaved history.")):
        for after in (["send", [PEER, "Words"]], ["status", []], ["announce", []], ["shutdown", []]):
            radio, engine = Driver(), engine_double()
            with driver(radio):
                def construct(*args):
                    return json.dumps(dict(ok=True, connected=True, address=ME, messages=[]))

                def checked():
                    radio.reconnect_port()  # the port fails while the engine answers this request
                    return json.dumps(dict(ok=True, connected=False, address=ME, messages=[]))
                engine.start_linux_usb, engine.status = Mock(side_effect=construct), Mock(side_effect=checked)
                engine.shutdown.return_value = json.dumps(stop)
                channel = Channel(request, ["status", []], after, ["status", []], ["send", [PEER, "Again"]])
                with patch.dict(sys.modules, messenger=engine, mailbox_api=None):
                    app.serve(channel, approved, None, app.BUILD, os.getpid())
            assert channel.closed and [answer["ok"] for answer in channel.answers] == [True, True, False], after
            assert channel.answers[2] == dict(ok=False, lost=True, error=said) and len(channel.requests) == 2
            assert [name for name, _ in engine_calls(engine)] == ["status", "shutdown", "start_linux_usb"], after
    # Lost after the engine sampled the radio as online and before its answer came back: the start stands, and
    # the first request after it ends the session. Lost while the engine stops, which then asks the radio
    # nothing: the stop is not answered as a clean one. Nor is a stop in which the port refused the driver's off
    # request, or its write to the display before that, which the driver's close keeps to itself. A stop that
    # wrote the off request is a clean one.
    for moment in ("start_linux_usb", "shutdown", "off", "display", "clean"):
        radio, engine = Driver(), engine_double()
        with driver(radio):
            def construct(*args):
                if moment == "start_linux_usb":
                    radio.reconnect_port()
                return json.dumps(dict(ok=True, connected=True, address=ME, messages=[]))

            def stop():
                if moment == "shutdown":
                    radio.reconnect_port()
                if moment == "off":
                    radio.reports = OSError("gone")
                if moment == "display":
                    radio.display = OSError("gone")
                if moment in ("off", "display", "clean"):
                    radio.detach()  # as Reticulum does when it stops
                    assert radio.sent == ([] if moment == "display" else [0]) and radio.detached
                    assert "setRadioState" not in vars(radio), "the driver's own request is not put back"
                return json.dumps(dict(ok=True))
            engine.start_linux_usb, engine.shutdown = Mock(side_effect=construct), Mock(side_effect=stop)
            channel = Channel(request, ["status" if moment == "start_linux_usb" else "shutdown", []], ["status", []])
            with patch.dict(sys.modules, messenger=engine, mailbox_api=None):
                app.serve(channel, approved, None, app.BUILD, os.getpid())
            assert channel.closed and channel.answers[1] == (
                dict(ok=True) if moment == "clean" else dict(ok=False, lost=True, error=app.USB_LOST)), moment
            assert len(channel.answers) == 2 and channel.answers[0]["ok"] and Driver.loops == 0
            assert [name for name, _ in engine_calls(engine)] == ["shutdown", "start_linux_usb"], moment
            assert engine.shutdown.call_count == 1, moment
    engine = engine_double()
    channel = Channel(SUBMITTED, ["status", []], ["shutdown", []])
    app.LOST.set()  # never set in a TCP session. Even so, a start is not mistaken for a lost port.
    try:
        with patch.dict(sys.modules, messenger=engine, mailbox_api=None):
            app.serve(channel, None, None, app.BUILD, os.getpid())
    finally:
        app.LOST.clear()
    assert channel.answers[0]["ok"] and channel.answers[1] == dict(ok=False, lost=True, error=app.USB_LOST)
    # The window's end of the pipe stops reading after that answer, so no second ending follows it.
    gone = dict(ok=False, lost=True, error=app.USB_LOST)
    backend = app.Backend.__new__(app.Backend)
    backend.commands, backend.events = Mock(), queue.Queue()
    backend.pipe = Channel(dict(ok=True), gone, dict(ok=True))
    backend.commands.get.side_effect = [SUBMITTED, ("status", ()), ("send", (PEER, "Words")), ("shutdown", ())]
    backend.exchange()
    assert backend.pipe.closed and backend.pipe.answers == [["start", list(SUBMITTED[1])], ["status", []]]
    assert list(backend.events.queue) == [("start", dict(ok=True)), ("status", gone)]


def a_lost_port_stops_the_session_and_reconnect_asks_again():
    gone = dict(ok=False, lost=True, error=app.USB_LOST)
    for op in ("status", "send"):
        queued = row(PEER, "Queued reply", outgoing=True, state="queued")
        ui = connected(row(PEER, "Hello"), queued, custom=True)
        engine = ui.backend
        ui.to_address.set(PEER)
        ui.body.insert("1.0", "Unsent words")
        ui.send()
        assert ui.pending == "send" and engine.calls == [("send", (PEER, "Unsent words"))]
        with patch.object(app.time, "monotonic", return_value=100):
            ui.receive(op, gone)  # the worker's answer to the first request after the loss, whichever it is
        assert ui.stopping and ui.pending is None and ui.hint["text"].startswith(app.USB_LOST)
        assert ui.send_button["state"] == ui.share["state"] == "disabled"
        ui.receive("exit", LOST)  # were the pipe's end reported as well, it would change nothing
        engine.alive = False
        with patch.object(app.time, "monotonic", return_value=100.2):
            ui.respond()
        text = ui.hint["text"]
        assert ui.backend is None and ui.status["text"] == "Stopped" and not engine.signals
        assert text.startswith(app.USB_LOST) and banner(ui) == app.RADIO_UNKNOWN and ui.again["state"] == "normal"
        # History was saved by the engine's own stop. The draft is kept and is known not to have been handed over.
        assert "without confirming a clean stop" not in text and "may be missing" not in text
        assert "The last message was not sent. Its text was kept in the message box." in text
        assert app.SEND_UNKNOWN not in text + banner(ui) and not ui.uncertain
        assert "1 queued message now shows as Delivery unconfirmed. Delivery attempts stopped. Check with the " \
               "recipient before resending." in text
        assert "    Delivery unconfirmed\nQueued reply" in shown(ui) and draft(ui) == "Unsent words"
        assert ui.recipient.get() == PEER and ui.body["state"] == "normal" and "standby" not in text + banner(ui)
        assert engine.calls == [("send", (PEER, "Unsent words"))]  # nothing was asked of the ended worker again
        # Reconnect is the only way on, and it shows the settings and asks, as Connect did.
        with asked(False) as ask:
            assert reconnect(ui) is None
        ask.assert_called_once()
        question = ask.call_args.args[1]
        assert "Reconnect starts Reticulum again" in question and f"Serial port: {PORT}" in question
        with asked() as ask:
            again = reconnect(ui)
        ask.assert_called_once()
        assert again.calls == [("start", (str(PROFILE), "", 0, "Local"))] and draft(ui) == "Unsent words"
        again.events.put(("start", snapshot(row(PEER, "Hello"), dict(queued, state="unconfirmed"))))
        ui.respond()
        assert ui.status["text"] == "Interface online" and not banner(ui) and draft(ui) == "Unsent words"
        assert not any(op in ("send", "announce") for op, _ in again.calls)  # and it resent nothing
    # A close that meets a lost port does not end in silence: the window stays and says what it cannot know.
    for op in ("shutdown", "status"):
        ui = connected(row(PEER, "Hello"), custom=True)
        engine = ui.backend
        with patch.object(app.time, "monotonic", return_value=100):
            ui.close()
            assert ui.stopping and engine.calls == [("shutdown", ())]
            ui.receive(op, gone)
        engine.alive = False
        with patch.object(app.time, "monotonic", return_value=100.2):
            ui.respond()
        text = ui.hint["text"]
        assert not ui.closed and ui.backend is None and ui.status["text"] == "Stopped" and not engine.signals
        assert text.startswith(app.USB_LOST) and app.RADIO_UNKNOWN in text and ui.again.manager == ""
        ui.close()
        assert ui.closed


def a_packet_heard_while_reticulum_starts_never_holds_the_usb_drivers_read_thread():
    """A radio a killed session left on hears a packet while the driver waits a fraction of a second for its answers
    to detect and to the settings. Transport would hold the driver's read thread with that packet until Reticulum
    has started, after those waits, and the start would end as if the radio had said nothing. During a USB start a
    packet heard before Transport is ready is dropped, as one heard while offline. Then packets go on as before."""
    radio, handed = Driver(), []
    radio.owner = types.SimpleNamespace(inbound=lambda data, interface: handed.append((data, interface)))
    incoming = Driver.process_incoming
    with driver(radio):
        transport = sys.modules["RNS"].Transport
        transport.ready = False
        with app.one_attempt():
            radio.process_incoming(b"heard while Reticulum starts")
            transport.ready = True
            radio.process_incoming(b"heard once it is ready")
    assert handed == [(b"heard once it is ready", radio)], handed
    assert Driver.process_incoming is incoming  # the class is as it was
    radio.process_incoming(b"heard after the start")
    assert handed[-1] == (b"heard after the start", radio) and len(handed) == 2


def a_usb_start_that_never_answers_is_ended_once():
    profile_file()
    for custom in (True, False):
        ui = app.Desktop(Widget())
        ui.name.insert(0, "Local")
        ui.host.insert(0, "127.0.0.1")
        ui.custom.set(custom)
        engine = Engine()
        with patch.object(app, "Backend", return_value=engine), asked() as ask, \
                patch.object(app.time, "monotonic", return_value=500):
            ui.connect.invoke()
        bounded = custom and app.MODE == "direct"  # a TCP server and a Private profile wait as they always did
        assert ui.start_by == (500 + app.START_WAIT if bounded else 0) and len(engine.calls) == 1
        with patch.object(app.time, "monotonic", return_value=500 + app.START_WAIT - 0.1):
            ui.respond()
        assert not ui.stopping and not engine.signals
        for now, signals in ((0, []), (0.1, [0]), (2.1, [0, 1])):  # then the two signals, and no request at all
            with patch.object(app.time, "monotonic", return_value=500 + app.START_WAIT + now):
                ui.respond()
            assert engine.signals == (signals if bounded else []) and ui.stopping == bounded, now
        if not bounded:
            ui.receive("start", snapshot())
            assert ui.status["text"] == "Interface online" and len(engine.calls) == 1
            continue
        assert ui.status["text"] == "Stopping…" and ui.hint["text"] == app.USB_STALLED
        assert ui.connect["state"] == "disabled" and len(engine.calls) == 1
        engine.alive = False
        engine.events.put(("exit", LOST))  # the pipe of the ended process
        with patch.object(app.time, "monotonic", return_value=500 + app.START_WAIT + 2.2):
            ui.respond()
            ui.respond()
        assert ui.backend is None and ui.status["text"] == "Setup" and ui.connect["state"] == "normal"
        assert ui.hint["text"] == app.USB_STALLED + " " + app.RADIO_UNKNOWN and ui.start_by == 0
        assert str(app.START_WAIT) in app.USB_STALLED and "Studio" in app.USB_STALLED
        with patch.object(app, "Backend", side_effect=Engine) as made, asked(False) as ask:
            ui.connect.invoke()  # nothing starts again without the question
        ask.assert_called_once()
        assert not made.called and ui.backend is None
    if app.MODE == "direct":  # the same limit on Reconnect, which ends at Stopped with the draft and another try
        ui = connected(custom=True)
        ui.body.insert("1.0", "Kept")
        lost(ui)
        with asked(), patch.object(app.time, "monotonic", return_value=500):
            engine = reconnect(ui)
        assert ui.start_by == 500 + app.START_WAIT and engine.calls == [("start", (str(PROFILE), "", 0, "Local"))]
        for now in (0, 0.1, 2.1):
            with patch.object(app.time, "monotonic", return_value=500 + app.START_WAIT + now):
                ui.respond()
        assert engine.signals == [0, 1] and len(engine.calls) == 1
        engine.alive = False
        with patch.object(app.time, "monotonic", return_value=500 + app.START_WAIT + 2.2):
            ui.respond()
        assert ui.backend is None and ui.status["text"] == "Stopped" and ui.again["state"] == "normal"
        assert ui.hint["text"].startswith(app.USB_STALLED) and draft(ui) == "Kept" and not ui.closed
    # An answer in time, of either kind, ends the watch.
    for answer in (snapshot(), dict(ok=False, error="This profile is already open or cannot be locked.")):
        ui = app.Desktop(Widget())
        ui.name.insert(0, "Local")
        ui.custom.set(True)
        engine = Engine()
        with patch.object(app, "Backend", return_value=engine), asked(), \
                patch.object(app.time, "monotonic", return_value=500):
            ui.connect.invoke()
            ui.receive("start", answer)
        assert ui.start_by == 0
        engine.alive = answer["ok"]  # the worker of a failed start ends by itself
        with patch.object(app.time, "monotonic", return_value=500 + app.START_WAIT + 1):
            ui.respond()
        assert not engine.signals and app.USB_STALLED not in ui.hint["text"]


def the_usb_profile_is_one_reviewed_radio_and_nothing_else():
    secret = "hunter2" + "-s3cret"
    good = USB.format(port=PORT)
    # As Studio exports the interface, below the two sections it does not export: comments, indentation, quotes
    # and other spellings of yes and no.
    studio = ("# RNode Studio export\n[reticulum]\n  share_instance = No\n  enable_transport = false  # off\n\n"
              "[interfaces]\n  [[Bench RNode]]\n    type = RNodeInterface\n    enabled = True\n"
              f'    port = "{PORT}"\n    frequency = 868000000\n    bandwidth = 125000\n    txpower = 14\n'
              "    spreadingfactor = 8\n    codingrate = 5\n")
    found = usb_profile.review(studio.encode())
    assert found["config"] == good.encode() == usb_profile.review(found["config"])["config"]
    assert (found["name"], found["port"], found["frequency"], found["bandwidth"], found["txpower"],
            found["spreadingfactor"], found["codingrate"]) == ("Bench RNode", PORT, 868000000, 125000, 14, 8, 5)
    # The example cannot be used by changing just the port. Fill all radio fields explicitly.
    template = Path(__file__).with_name("README.md").read_text(encoding="utf-8").split("```ini\n")[1].split("```")[0]
    assert "frequency" in refusal(usb_profile.review, template.encode())
    for field, value in (("FREQUENCY_HZ", "868000000"), ("BANDWIDTH_HZ", "125000"), ("POWER_DBM", "14"),
                         ("SPREADING_FACTOR", "8"), ("CODING_RATE_DENOMINATOR", "5")):
        assert template.count(field) == 1
        template = template.replace(field, value)
    shown = usb_profile.review(template.encode())
    assert (shown["name"], shown["port"]) == ("RNode USB", "/dev/serial/by-id/REPLACE-WITH-YOUR-ADAPTER")
    assert "no device at" in refusal(usb_profile.device, shown["port"])
    air = usb_profile.review((good + "airtime_limit_short = 10\nairtime_limit_long = 1.5\n").encode())
    assert air["config"] == (good + "airtime_limit_short = 10\nairtime_limit_long = 1.5\n").encode()
    assert "Airtime limit, long: 1.5 %" in usb_profile.summary(dict(air, node=PORT))
    for bad in ("0.001", "0.29", "99.999"):
        assert "cannot send" in refusal(usb_profile.review, (good + f"airtime_limit_short = {bad}\n").encode())
    for split in ("\r", "\u0085", "\u2028", "\u2029"):
        # Keep the displayed profile in sync with Reticulum's on-disk line parsing.
        hidden = good.replace("share_instance", "# comment" + split + "share_instance")
        assert "share_instance" in refusal(usb_profile.review, hidden.encode())
    assert usb_profile.review(good.replace("\n", "\r\n").encode())["config"] == good.encode()
    for edge in (("868000000", "863000000"), ("868000000", "870000000"), ("868000000", "902000000"),
                 ("868000000", "928000000"), ("125000", "500000"), ("txpower = 14", "txpower = 13"),
                 ("spreadingfactor = 8", "spreadingfactor = 12"), ("codingrate = 5", "codingrate = 8")):
        usb_profile.review(good.replace(*edge).encode())

    def swap(old, new):
        return good.replace(old, new)
    cases = {
        "appears twice": [good + "codingrate = 5\n", good + "[reticulum]\n", swap("[[Bench RNode]]", "[[Bench RNode]]\n"
                          "type = RNodeInterface\n[[Bench RNode]]")],
        "second name for the same switch": [good + "interface_enabled = yes\n",
                                            swap("enabled = yes", "interface_enabled = yes")],
        "say enabled = yes": [swap("enabled = yes", "enabled = no"), swap("enabled = yes", "enabled = maybe")],
        "needs a enabled line": [swap("enabled = yes\n", "")],
        "exactly one interface": [good + "[[Second]]\ntype = AutoInterface\nenabled = yes\n",
                                  good.split("[[")[0], swap("[[Bench RNode]]", "stray = 1\n[[Bench RNode]]")],
        "must say share_instance = no": [swap("share_instance = no\n", ""), swap("share_instance = no",
                                         "share_instance = yes"), swap("share_instance = no", "share_instance = no, no")],
        "must say enable_transport = no": [swap("enable_transport = no\n", ""), swap("transport = no", "transport = on")],
        "[reticulum] may hold only": [swap("[interfaces]", extra + "\n[interfaces]") for extra in (
            "discover_interfaces = yes", "instance_name = shared", "shared_instance_type = tcp",
            "enable_remote_management = yes", "autoconnect_discovered_interfaces = 3", f"rpc_key = {secret}")],
        "only [reticulum] and [interfaces]": [good + "[logging]\nloglevel = 7\n", "loglevel = 4\n" + good,
                                              swap("[reticulum]", "[Reticulum]"), good.split("[interfaces]")[0]],
        "Network and Bluetooth addresses are not accepted": [swap(PORT, port) for port in (
            "tcp://10.0.0.1", f"tcp://user:{secret}@10.0.0.1", "ble://RNode 1A2B", "ble://", "COM3", "ttyACM0",
            "/dev/../etc/shadow", "/srv/port", "/dev/ttyACM0, /dev/ttyACM1", "/dev/tty ACM0", "/dev//ttyACM0",
            "/dev/./ttyACM0", "/dev/ttyACM0/", "/dev/.")],
        "type must be RNodeInterface": [swap("type = RNodeInterface", "type = " + kind) for kind in (
            "RNodeMultiInterface", "TCPClientInterface", "AutoInterface", "rnodeinterface")],
        "Nothing is assumed for a radio": [swap(line + "\n", "") for line in (
            "frequency = 868000000", "bandwidth = 125000", "txpower = 14", "spreadingfactor = 8", "codingrate = 5",
            f"port = {PORT}", "type = RNodeInterface")],
        "frequency must be": [swap("868000000", value) for value in (
            "862999999", "870000001", "901999999", "928000001", "433000000", "868.0", "868e6", "0x33BCA100", "-1", "")],
        "bandwidth must be": [swap("125000", value) for value in ("62500", "125001", "1000000", "250000.0")],
        "txpower must be": [swap("txpower = 14", "txpower = " + value) for value in ("12", "15", "17", "22", "14.0")],
        "spreadingfactor must be": [swap("factor = 8", "factor = " + value) for value in ("6", "13", "sf8")],
        "codingrate must be": [swap("rate = 5", "rate = " + value) for value in ("4", "9", "4/5")],
        "must be a percentage": [good + "airtime_limit_long = 101\n", good + "airtime_limit_short = -1\n"],
        "section of its own": [good + "[[[Primary Subinterface]]]\nenabled = yes\nvport = 0\n"],
        "Direct uses the default mode": [good + "mode = access_point\n", good + "interface_mode = gateway\n"],
        "has no such setting": [good + f"passphrase = {secret}\n", good + f"network_name = {secret}\n",
                                good + f"pass_phrase = {secret}\n", good + f"networkname = {secret}\n"],
        "only when you choose Announce": [good + "discoverable = yes\n"],
        "transmit by themselves": [good + f"id_callsign = {secret}\n", good + "id_interval = 600\n"],
        "outside the Direct USB template": [good + f"{key} = {secret}\n" for key in (
            "announce_interval", "discovery_name", "bitrate", "ifac_size", "ignore_config_warnings", "Enabled",
            "bootstrap_only", "selected_interface_mode", secret)],
        "not valid Reticulum configuration": [secret + "\n" + good, good + "[[[unclosed\n", swap("[interfaces]", "[]")],
        "% references": [swap("868000000", "%(nowhere)s"), swap("868000000", "%(bandwidth)s"),
                         swap("share_instance = no", "share_instance = %(enable_transport)s")],
        "letters, digits, spaces": [swap("Bench RNode", name) for name in ("RNode/1", "x" * 49, "-RNode", '"A "')],
        "plain text without control characters": [good + "\x00", good + "# \x1b[2J\n", "\ufeff" + good],
    }
    for reason, files in cases.items():
        for data in files:
            said = refusal(usb_profile.review, data.encode())
            assert reason in said and secret not in said and "s3cret" not in said, (reason, said, data[-80:])
    for data, reason in ((b"", "1 to 16384 bytes"), (good.encode() + b"#" * 16384, "1 to 16384 bytes"),
                         (good.encode() + b"# \xff\n", "plain UTF-8"), (good, "1 to 16384 bytes"),
                         (bytearray(good.encode()), "1 to 16384 bytes"), (None, "1 to 16384 bytes")):
        assert reason in refusal(usb_profile.review, data)
    assert len(usb_profile.review(good.encode() + b"#" * (16384 - len(good)))["config"]) == len(good)
    # Reading: an ordinary file of the user's own, in a profile nobody else can open. Nothing is written.
    config = profile_file()
    assert usb_profile.read(PROFILE) == good.encode()
    linked = PROFILE.parent / "linked"
    linked.symlink_to(PROFILE.parent)  # the engine refuses such a path after the question: refuse before it
    for above in (linked / PROFILE.name, PROFILE / ".." / PROFILE.name):
        assert "passes through a link" in refusal(usb_profile.read, above)
    linked.unlink()
    with patch.object(Path, "is_symlink", autospec=True, side_effect=PermissionError()) as probe:
        assert "Cannot read reticulum/config" in refusal(usb_profile.read, PROFILE)
        probe.assert_called_once_with(PROFILE.parent)
    PROFILE.chmod(0o750)
    assert "mode 0700" in refusal(usb_profile.read, PROFILE)
    PROFILE.chmod(0o700)
    config.unlink()
    assert "Cannot read reticulum/config" in refusal(usb_profile.read, PROFILE)
    # The guide is named as a file that is on this computer, or in words where no copy is.
    guide = usb_profile.GUIDE
    assert guide == "the Linux README" or Path(guide).is_file() and Path(guide).name == "README.md", guide
    assert f"as {guide} describes" in refusal(usb_profile.read, PROFILE)
    assert f"in {guide}." in refusal(usb_profile.review, (good + "[logging]\nloglevel = 4\n").encode())
    elsewhere = PROFILE.parent / "elsewhere"
    elsewhere.write_bytes(good.encode())
    config.symlink_to(elsewhere)  # a link could be pointed at another file after the review
    assert "Cannot read reticulum/config" in refusal(usb_profile.read, PROFILE)
    config.unlink()
    os.mkfifo(config)  # must not hang the window either
    assert "Cannot read reticulum/config" in refusal(usb_profile.read, PROFILE)
    config.unlink()
    config.write_bytes(good.encode() + b"#" * 16384)
    assert "1 to 16384 bytes" in refusal(usb_profile.inspect, PROFILE)
    config.unlink()
    config.parent.rmdir()
    config.parent.symlink_to(elsewhere.parent)
    assert "real folders" in refusal(usb_profile.read, PROFILE)
    config.parent.unlink()
    assert "Cannot read" in refusal(usb_profile.read, PROFILE.parent / "absent")
    # The device: a character device this user may open and nobody else has open. Never opened here.
    assert usb_profile.device(PORT) == PORT and stat.S_ISCHR(os.stat(PORT).st_mode)
    assert "is not a serial device" in refusal(usb_profile.device, "/dev/shm")
    assert "is not a serial device" in refusal(usb_profile.device, "/dev/null")
    assert "no device at" in refusal(usb_profile.device, "/dev/serial/by-id/usb-unplugged-if00")
    with patch.object(usb_profile.os, "access", return_value=False):
        said = refusal(usb_profile.device, PORT)
    assert "dialout" in said and "log out and in" in said and "root" in said
    holder = subprocess.Popen([sys.executable, "-c", "import os, sys, time; os.open(sys.argv[1], os.O_RDWR | "
                               "os.O_NOCTTY); print('open', flush=True); time.sleep(60)", PORT], stdout=subprocess.PIPE)
    try:  # as Studio's browser or a serial terminal would hold it
        assert holder.stdout.readline().strip() == b"open"
        said = refusal(usb_profile.device, PORT)
        assert f" {holder.pid})" in said and "Studio" in said and usb_profile.holders(PORT)[0][0] == holder.pid
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()
    assert usb_profile.device(PORT) == PORT and not usb_profile.holders(PORT)
    assert usb_profile.inspect(profile_file().parent.parent)["node"] == PORT


def direct_connect_shows_every_setting_and_asks_first():
    config = profile_file()
    start = [("start", (str(PROFILE), "", 0, "Local"))]
    second = (USB.format(port=PORT) + "[[Second]]\ntype = AutoInterface\nenabled = yes\n").encode()

    def press(ui, answer):
        with patch.object(app, "Backend", side_effect=Engine) as made, asked(
                answer, side_effect=answer if callable(answer) else None) as ask:
            ui.connect.invoke()
        return made, ask

    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.custom.set(True)
    ui.toggle_mode()
    assert ui.explain["text"] == f"Set up one RNode on USB in\n{PROFILE / 'reticulum/config'}"
    assert ui.host["state"] == "disabled"
    made, ask = press(ui, False)  # declined: nothing starts
    question = ask.call_args.args[1]
    for line in (f"Connect starts Reticulum as Local with these settings from\n{PROFILE / 'reticulum/config'}\n",
                 "Interface: Bench RNode (RNode on USB)", f"Serial port: {PORT}", "Frequency: 868000000 Hz",
                 "Bandwidth: 125000 Hz", "Spreading factor: 8", "Coding rate: 4/5", "Transmit power: 14 dBm",
                 "Shared instance: no", "Transport: no", "can cause radio traffic", "Disconnect Studio",
                 "does not prove which radio", "sends and announces nothing", "Bring this radio online?"):
        assert line in question, line
    assert ask.call_args.args[0] == "Connect to this RNode" and ask.call_args.kwargs == dict(parent=ui.root)
    assert not made.called and ui.backend is None and ui.connect["state"] != "disabled"
    assert ui.hint["text"] == "Not connected. Nothing was started." and ui.landing.manager == "pack"
    # A profile Direct does not accept is never offered for approval. The file stays as it is.
    for data, reason in ((second, "exactly one interface"), (b"[reticulum]\n", "only [reticulum] and [interfaces]"),
                         (USB.format(port="tcp://192.0.2.1").encode(), "Network and Bluetooth"),
                         (USB.format(port="/dev/serial/by-id/usb-unplugged-if00").encode(), "no device at"), (b"", "")):
        config.write_bytes(data)
        made, ask = press(ui, True)
        assert not ask.called and not made.called and ui.backend is None and config.read_bytes() == data
        assert ui.hint["text"].startswith("Nothing was started. ") and reason in ui.hint["text"], ui.hint["text"]
    config.unlink()
    made, ask = press(ui, True)
    assert not ask.called and not made.called and "Cannot read reticulum/config" in ui.hint["text"]
    profile_file()

    def edited(*args, **kwargs):  # the file changes while the question is open
        config.write_bytes(USB.format(port=PORT).replace("codingrate = 5", "codingrate = 8").encode())
        return True

    def comment(*args, **kwargs):
        config.write_bytes(config.read_bytes() + b"# changed during review\n")
        return True

    made, ask = press(ui, comment)
    assert ask.called and not made.called and ui.hint["text"] == app.CONFIG_CHANGED
    made, ask = press(ui, edited)
    assert "Coding rate: 4/5" in ask.call_args.args[1] and not made.called and ui.hint["text"] == app.CONFIG_CHANGED
    made, ask = press(ui, True)  # reviewed again as it is now, and approved
    assert "Coding rate: 4/8" in ask.call_args.args[1] and made.call_count == 1
    found, engine = usb_profile.inspect(PROFILE), ui.backend
    assert engine.approved_config == (found["config"], found["node"], found["source_digest"]) and engine.calls == start
    assert ui.session_custom and ui.status["text"] == "Connecting…"
    engine.events.put(("start", snapshot()))
    ui.respond()
    lost(ui)
    assert app.RADIO_UNKNOWN in banner(ui)
    # Reconnect shows the settings again and says whether they are the ones connected with.
    for state, edit in (("These settings are unchanged since you connected.", ""),
                        ("These settings have changed since you connected.", "txpower = 13")):
        if edit:
            config.write_bytes(found["config"].replace(b"txpower = 14", edit.encode()))
        with asked(bool(edit)) as ask:
            again = reconnect(ui)
        question = ask.call_args.args[1]
        assert state in question and "Coding rate: 4/8" in question and ask.call_args.kwargs == dict(parent=ui.root)
        assert ("Transmit power: 13 dBm" in question) == bool(edit) and "Bring this radio online?" in question
        assert f"Reconnect starts Reticulum again as Local with\n{PROFILE / 'reticulum/config'}\n" in question
        if not edit:
            assert again is None and ui.backend is None and ui.again["state"] == "normal"
    found = usb_profile.inspect(PROFILE)
    assert again.approved_config == (found["config"], found["node"], found["source_digest"]) and again.calls == start
    again.events.put(("start", snapshot()))
    ui.respond()
    lost(ui)
    with asked(side_effect=comment):
        assert reconnect(ui) is None and ui.hint["text"] == app.CONFIG_CHANGED
    config.write_bytes(second)
    with asked() as ask:
        assert reconnect(ui) is None
        ask.assert_not_called()
    assert "exactly one interface" in ui.hint["text"] and ui.again["state"] == "normal"
    # A TCP server needs no profile and no question, as before.
    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.host.insert(0, "127.0.0.1")
    made, ask = press(ui, True)
    assert not ask.called and ui.backend.calls == [SUBMITTED] and ui.backend.approved_config is None


def a_radio_that_goes_or_moves_during_the_question_starts_nothing_and_is_named():
    # Yes reads the profile and its port again. Only the reviewed file and device start, and a refusal says which.
    profile_file()
    gone = usb_profile.Refused(f"There is no device at {PORT} now. Plug in the RNode and check the name with "
                               "ls -l /dev/serial/by-id.")
    for after, said in ((dict(side_effect=gone), "Nothing was started. There is no device at "),
                        (dict(return_value="/dev/ttyACM9"), app.PORT_CHANGED)):
        moved = patch.object(usb_profile, "device", **after)

        def unplugged(*args, **kwargs):
            moved.start()
            return True

        ui = app.Desktop(Widget())
        ui.name.insert(0, "Local")
        ui.custom.set(True)
        ui.toggle_mode()
        try:
            with patch.object(app, "Backend", side_effect=Engine) as made, asked(side_effect=unplugged):
                ui.connect.invoke()
        finally:
            moved.stop()
        assert not made.called and ui.backend is None and ui.landing.manager == "pack"
        assert ui.hint["text"].startswith(said), ui.hint["text"]
        ui = connected(custom=True)
        lost(ui)
        try:
            with asked(side_effect=unplugged):
                assert reconnect(ui) is None
        finally:
            moved.stop()
        assert ui.hint["text"].startswith(said) and ui.again["state"] == "normal", ui.hint["text"]


def direct_offers_no_mailbox_and_ignores_its_answers():
    ui = connected(row(PEER, "Hello"))
    ui.receive("status", snapshot(row(PEER, "Hello")))
    engine = ui.backend
    assert ui.can_submit() and not ui.can_mail() and ui.mail_button.manager == ""

    def state():
        return (ui.pending, ui.tokens, ui.grant, ui.mailbox, ui.mail_stage, ui.mail_lost, engine.grant.value,
                ui.hint["text"], ui.status["text"], shown(ui), list(engine.calls), ui.send_button["state"])
    before = state()
    page = (ME, SENDER, NODE, False, False, 1, app.mail_clock() + 30)
    backend = app.Backend.__new__(app.Backend)
    backend.commands = queue.Queue()
    for op, args in (("mailbox", page), ("purge", ()), ("send", (PEER,))):
        ui.submit(op, *args)
        assert state() == before
        assert backend.call(op, *args) is False and backend.commands.empty()
    api = types.SimpleNamespace(check=Mock())
    with patch.dict(sys.modules, mailbox_api=api):
        answer = app.check_mailbox(types.SimpleNamespace(value=1), os.getpid(), *page)
        assert json.loads(answer) == dict(ok=False, error=app.NOT_SERVED)
        api.check.assert_not_called()
    ui.mail_button.invoke()  # a button that is not there, pressed anyway
    ui.open_mailbox()
    ui.mail_scope = (ME, SENDER, NODE)
    ui.mail_approve()  # an approval that skips the window
    ui.mail_next()
    for answer in (dict(ok=True, status="saved", saved=3, more=True), dict(ok=False, status="error"), {}):
        ui.receive("mailbox", answer)  # an answer nobody asked for
    ui.receive("purge", dict(ok=True))
    ui.close_mailbox()
    assert state() == before and not engine.calls
    lost(ui)  # the stop notice has no mailbox words either
    assert "mailbox" not in (banner(ui) + ui.hint["text"]).lower()


def a_private_profile_that_cannot_be_read_never_starts():
    config = profile_file()
    config.unlink()
    ui = app.Desktop(Widget())
    ui.name.insert(0, "Local")
    ui.custom.set(True)
    ui.toggle_mode()
    assert ui.explain["text"].startswith("Configure your RNode interface in")
    with patch.object(app, "Backend", side_effect=Engine) as made, patch.object(app.messagebox, "askyesno") as ask:
        ui.connect.invoke()
        assert not made.called and ui.backend is None and "Cannot read reticulum/config" in ui.hint["text"]
        # Any readable profile connects as before, without a question, under its fingerprint.
        config.write_bytes(b"[reticulum]\n[interfaces]\n[[One]]\ntype = AutoInterface\n[[Two]]\ntype = AutoInterface\n")
        ui.connect.invoke()
    assert not ask.called and ui.backend.calls == [("start", (str(PROFILE), "", 0, "Local"))]
    assert ui.backend.approved_config == app.config_digest(PROFILE) is not None
    assert ui.mail_button.manager == "pack"  # and the mailbox check stays where it was


def version_one_history_reads_the_same_whatever_fetched_it():
    """The engine's own reader on a temporary profile. A message an earlier build fetched from a mailbox is an
    ordinary received row of history version 1, and both modes show it. Nothing is migrated, purged or written."""
    ids = [format(n, "064x") for n in range(1, 8)]
    rows = [dict(id=ids[0], peer=PEER, text="Sent directly", outgoing=True, state="delivered", timestamp=1767225600),
            dict(id=ids[1], peer=PEER, text="Fetched from a mailbox earlier", outgoing=False, state="received",
                 timestamp=1767225601),
            dict(id=ids[2], peer=PEER, text="Still queued then", outgoing=True, state="queued", timestamp=1767225602),
            dict(id=ids[3], peer=PEER, text="Refused", outgoing=True, state="failed", timestamp=1767225603),
            dict(id=ids[4], peer=OTHER, text="Never confirmed", outgoing=True, state="unconfirmed",
                 timestamp=1767225604),
            dict(id=ids[5], peer=OTHER, text="Received directly", outgoing=False, state="received",
                 timestamp=1767225605)]
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder) / "profile"
        folder.mkdir(mode=0o700)
        (folder / "identity").write_bytes(bytes(64))
        raw = json.dumps(dict(version=1, rows=rows, seen=ids)).encode()  # the last id is seen without a row
        (folder / "history.json").write_bytes(raw)
        before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in folder.iterdir()}
        got, error = app.read_saved(str(folder))
        assert not error and [m["text"] for m in got] == [r["text"] for r in rows]
        ui = app.Desktop(Widget())
        ui.show_history(got, "")
        text = ui.history.get("1.0", "end")
        for label, said in ((ACK, "Sent directly"), ("Received", "Fetched from a mailbox earlier"),
                            ("Delivery unconfirmed", "Still queued then"), ("Delivery failed", "Refused"),
                            ("Delivery unconfirmed", "Never confirmed"), ("Received", "Received directly")):
            assert f"    {label}\n{said}\n" in text, said
        assert "6 messages" in ui.snapshot_line["text"] and "mailbox" not in ui.snapshot_line["text"].lower()
        assert {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in folder.iterdir()} == before
        for other in (raw.replace(b'"version": 1', b'"version": 2'), raw.replace(b'"received"', b'"fetched"', 1)):
            (folder / "history.json").write_bytes(other)  # not version 1 as this engine knows it: refused, kept
            got, error = app.read_saved(str(folder))
            assert got is None and error.startswith("Cannot read history. Preserve the profile")
            assert (folder / "history.json").read_bytes() == other


if __name__ == "__main__":
    failed = passed = skipped = 0
    print(f"mode {app.MODE}" + ("" if app.MODE == SHIPPED else f", set for this run: the tree ships {SHIPPED}"),
          "version", app.VERSION)
    only = dict(  # what exists in one mode alone: the mailbox check and any profile at all, or the reviewed USB radio
        private=(custom_profile_reconnect_asks_first, custom_profile_changed_during_confirmation,
                 a_mailbox_page_is_requested_only_after_review_and_one_approval,
                 approval_names_the_recipient_wide_request_and_local_sender_filter,
                 an_answer_cannot_outlive_focus_or_the_approval_deadline,
                 a_bad_mailbox_reply_never_offers_more_or_denies_possible_removal,
                 removal_is_chosen_for_each_page_and_never_reported_as_done,
                 a_withdrawn_page_stays_withdrawn_and_a_late_answer_changes_nothing,
                 a_page_ends_with_its_session_and_never_reaches_the_next_one,
                 the_mailbox_is_never_offered_by_a_failed_send_and_needs_an_idle_session,
                 the_worker_drops_a_page_the_moment_the_window_withdraws_it,
                 a_private_profile_that_cannot_be_read_never_starts),
        direct=(the_usb_profile_is_one_reviewed_radio_and_nothing_else,
                a_usb_radio_is_asked_off_once_and_never_opened_again,
                a_lost_port_stops_the_session_and_reconnect_asks_again,
                direct_connect_shows_every_setting_and_asks_first,
                a_radio_that_goes_or_moves_during_the_question_starts_nothing_and_is_named,
                direct_offers_no_mailbox_and_ignores_its_answers,
                a_packet_heard_while_reticulum_starts_never_holds_the_usb_drivers_read_thread))
    for check in (pasted_addresses_follow_the_android_rule, absent_or_invalid_counts_are_zero,
                  verification_banner_tracks_each_snapshot, polling_keeps_errors_and_drafts,
                  sending_uses_one_checked_address, conversations_match_any_accepted_form,
                  replacing_recipient_requires_draft_confirmation, offline_actions_wait_for_positive_status,
                  connection_change_during_confirmation_cancels_dispatch,
                  first_contact_guidance_on_compose, unverified_rows_never_show,
                  acknowledgement_wording_is_kept, polling_requests_status_only,
                  local_stamp_tracks_announcement_only, closing_without_losses_asks_nothing,
                  failed_start_is_reaped_without_blocking_tk,
                  cancel_keeps_draft_recipient_polling_and_session, queued_and_in_flight_sends_are_named,
                  send_answered_during_close_stays_visible, stalled_shutdown_is_bounded_and_reported,
                  failed_shutdown_is_reported,
                  a_session_lost_while_history_is_not_saved_says_what_may_be_missing,
                  a_message_held_only_in_memory_can_be_read_until_history_is_saved,
                  a_close_question_says_what_only_memory_holds_and_is_withdrawn_when_that_changes,
                  a_send_answered_with_a_warning_is_not_taken_for_saved_history,
                  rows_that_cannot_be_trusted_never_replace_the_last_view,
                  a_question_answered_while_history_is_not_saved_sends_nothing, engine_exit_during_question,
                  unexpected_exit_while_connecting_returns_to_setup, unexpected_exit_reaps_jobs_and_marks_queued_rows,
                  queued_outcome_after_failed_stop, reaped_worker_id_is_never_retargeted,
                  close_waits_for_an_open_confirmation, reconnect_reuses_only_what_connect_submitted,
                  uncertain_send_survives_failed_reconnects, a_repeat_without_a_receipt_waits_retries_or_asks,
                  an_answer_given_after_messaging_stopped_sends_nothing_and_says_so,
                  a_saved_message_is_retried_from_the_conversation_as_itself,
                  a_late_proof_never_makes_the_next_send_a_new_message_unasked,
                  a_recipient_detour_keeps_the_duplicate_warning_for_the_original_draft,
                  a_single_arrival_cannot_erase_the_warning_during_a_recipient_detour,
                  overflow_keeps_a_warning_until_the_draft_ends,
                  the_duplicate_warning_belongs_to_the_draft_and_ends_with_it,
                  a_kept_draft_keeps_its_warning_through_reconnect_but_never_under_another_identity,
                  each_recipient_of_the_same_text_is_retried_only_as_its_own_message,
                  a_retry_route_notice_ends_with_its_message,
                  a_start_refused_before_any_port_opened_says_nothing_of_a_radio,
                  a_start_the_engine_never_began_claims_no_radio_and_connects_nothing,
                  a_reconnect_refused_before_any_port_opened_keeps_what_the_lost_session_left_unknown,
                  the_window_and_the_engine_agree_on_every_retained_copy,
                  a_stop_under_an_open_question_still_offers_reconnect,
                  reconnect_waits_until_every_old_process_has_ended,
                  custom_profile_reconnect_asks_first, custom_profile_changed_during_confirmation,
                  changed_identity_never_inherits_the_draft, edited_draft_never_returns_to_the_old_identity,
                  closing_never_offers_or_becomes_a_reconnect,
                  what_ended_the_session_stays_readable_after_a_later_note,
                  stop_notice_describes_the_draft_at_shutdown_after_edits,
                  saved_messages_are_a_snapshot_that_never_meets_a_worker,
                  saved_rows_are_checked_before_they_are_shown,
                  a_refused_route_is_noticed_for_one_address_and_thirty_seconds,
                  the_current_engine_reports_the_route_and_only_the_missing_arrival_in_either_order,
                  unsaved_history_keeps_its_warning_beside_a_route_notice,
                  an_accepted_send_never_shows_unsaved_rows_as_saved,
                  a_draft_refused_for_storage_is_called_unsent_while_saving_fails,
                  clearing_a_refused_draft_preserves_only_current_warnings,
                  a_refused_retry_and_a_late_proof_leave_one_acknowledged_row,
                  a_failed_cleanup_is_named_apart_from_history_and_the_radio,
                  history_rows_mark_each_row_as_reading_history_back_found_it,
                  history_rows_that_are_not_exactly_version_one_give_no_new_assurance,
                  a_failed_poll_does_not_erase_a_previous_doubt_or_repeat_an_old_absence,
                  a_write_error_after_replacement_does_not_mean_the_row_was_lost,
                  history_rows_follow_the_newest_two_hundred_messages,
                  marks_outlive_their_engine_until_the_next_one_answers,
                  arrivals_between_two_checks_are_never_called_lost_when_one_was_saved,
                  changing_a_refused_draft_drops_only_what_was_said_of_its_text,
                  the_last_accepted_send_and_a_refused_one_stay_apart,
                  close_with_marks_and_a_failed_cleanup_says_each_once,
                  a_route_notice_ends_when_the_engine_stops_naming_the_route,
                  legacy_route_watch_starts_fresh_after_reconnect,
                  route_deadlines_follow_the_engine_despite_reply_jitter,
                  a_mailbox_page_is_requested_only_after_review_and_one_approval,
                  approval_names_the_recipient_wide_request_and_local_sender_filter,
                  an_answer_cannot_outlive_focus_or_the_approval_deadline,
                  a_bad_mailbox_reply_never_offers_more_or_denies_possible_removal,
                  removal_is_chosen_for_each_page_and_never_reported_as_done,
                  a_withdrawn_page_stays_withdrawn_and_a_late_answer_changes_nothing,
                  a_page_ends_with_its_session_and_never_reaches_the_next_one,
                  the_mailbox_is_never_offered_by_a_failed_send_and_needs_an_idle_session,
                  the_worker_drops_a_page_the_moment_the_window_withdraws_it,
                  a_worker_refuses_another_build_and_what_its_own_does_not_serve,
                  a_worker_retries_only_through_an_engine_that_takes_the_id,
                  the_worker_and_its_pipe_pass_the_history_contract_through_unchanged,
                  a_refused_start_or_stop_keeps_the_session,
                  a_local_profile_starts_only_as_it_was_reviewed,
                  a_usb_radio_is_asked_off_once_and_never_opened_again,
                  a_lost_port_stops_the_session_and_reconnect_asks_again,
                  a_usb_start_that_never_answers_is_ended_once,
                  a_packet_heard_while_reticulum_starts_never_holds_the_usb_drivers_read_thread,
                  the_usb_profile_is_one_reviewed_radio_and_nothing_else,
                  direct_connect_shows_every_setting_and_asks_first,
                  a_radio_that_goes_or_moves_during_the_question_starts_nothing_and_is_named,
                  direct_offers_no_mailbox_and_ignores_its_answers,
                  a_private_profile_that_cannot_be_read_never_starts,
                  version_one_history_reads_the_same_whatever_fetched_it):
        if check in only["private" if app.MODE == "direct" else "direct"]:
            skipped += 1
            print("SKIP", check.__name__, f"({'Private' if app.MODE == 'direct' else 'Direct'} build only)")
            continue
        try:
            check()
            passed += 1
            print("PASS", check.__name__)
        except Exception:  # report every check, then fail
            failed += 1
            print("FAIL", check.__name__)
            traceback.print_exc(limit=-1)
    print(f"{passed} passed, {failed} failed, {skipped} skipped as belonging to the other mode")
    sys.exit(1 if failed else 0)
