"""Desktop state checks without a display. Recording widgets stand in for Tk and a recording engine for the
worker, so nothing connects, announces, sends, opens a window or touches the clipboard."""

import itertools
from pathlib import Path
import queue
import re
import sys
import traceback
import types
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SOURCE = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else HERE
sys.path.insert(0, str(SOURCE))
import app

ME, PEER, OTHER = "0123456789abcdef" * 2, "de" * 16, "ab" * 16
ACK = "LXMF acknowledged · inbox unconfirmed"
IDS = itertools.count(1)


class Widget:
    """Just enough of a Tk widget for Desktop. Like Tk, a disabled widget ignores edits and selection changes."""
    focus = None

    def __init__(self, master=None, **options):
        self.options, self.content, self.chosen, self.manager = dict(options), [], (), ""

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
    """Stands in for Backend: records requests and never starts the worker."""

    def __init__(self):
        self.calls, self.events = [], queue.Queue()

    def call(self, op, *args):
        self.calls.append((op, args))

    def stop(self):
        pass


app.tk = types.SimpleNamespace(StringVar=Var, BooleanVar=Var, **{name: Widget for name in (
    "Frame", "Label", "Button", "Entry", "Text", "Listbox", "Canvas", "Scrollbar", "Checkbutton")})


def row(peer, text, outgoing=False, state="received"):
    return dict(id=format(next(IDS), "064x"), peer=peer, text=text, outgoing=outgoing, state=state,
                timestamp=1767225600)


def snapshot(*messages, **counts):
    return dict(ok=True, connected=True, address=ME, messages=list(messages), **counts)


def connected(*messages, **counts):
    ui = app.Desktop(Widget())
    ui.backend = Engine()
    ui.receive("start", snapshot(*messages, **counts))
    assert ui.inbox.manager == "pack" and Widget.focus is ui.recipient
    return ui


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
    assert ui.verify.manager == "" and ui.backend is None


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
    ui = connected(row(PEER, "Their reply"),
                   row(PEER, "Mine", outgoing=True, state="delivered"),
                   row(PEER, "Later", outgoing=True, state="queued"))
    ui.to_address.set(PEER)
    assert ACK in shown(ui) and "delivered" not in shown(ui) and "queued" in shown(ui)
    assert "Peer    " in shown(ui) and "Recipient    " not in shown(ui)


def polling_requests_status_only():
    ui = connected(pending_verification=3, expired_unverified=1)
    for _ in range(3):
        ui.next_status = 0
        ui.respond()
        ui.receive("status", snapshot(pending_verification=3, expired_unverified=1))
    assert ui.backend.calls == [("status", ())] * 3


if __name__ == "__main__":
    failed = 0
    for check in (pasted_addresses_follow_the_android_rule, absent_or_invalid_counts_are_zero,
                  verification_banner_tracks_each_snapshot, polling_keeps_errors_and_drafts,
                  sending_uses_one_checked_address, conversations_match_any_accepted_form,
                  first_contact_guidance_on_compose, unverified_rows_never_show,
                  acknowledgement_wording_is_kept, polling_requests_status_only,
                  local_stamp_tracks_announcement_only):
        try:
            check()
            print("PASS", check.__name__)
        except Exception:  # report every check, then fail
            failed += 1
            print("FAIL", check.__name__)
            traceback.print_exc(limit=-1)
    sys.exit(1 if failed else 0)
