"""Private desktop deposit workflow, synthetic inputs only.

python3 -IB linux/test_deposit.py runs state and worker checks.
python3 -IB linux/test_deposit.py --tk exercises the real controls on an isolated display.
"""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app

OWN, RECIPIENT, NODE = "01" * 16, "ab" * 16, "cd" * 16
TEXT = "First line\n second line  "
MARKER = "4d" * 32


def fill(ui, text=TEXT):
    ui.body.insert("1.0", "Separate direct draft")
    ui.leave_button.invoke()
    assert ui.deposit_body.get("1.0", "end-1c") == ""
    ui.mail_sender.insert(0, RECIPIENT.upper())
    ui.mail_node.insert(0, NODE)
    ui.deposit_body.insert("1.0", text)


def states():
    import test_states as fake
    with patch.object(app, "MODE", "direct"):
        ui = fake.connected()
        assert not hasattr(ui, "leave_button") and not app.served("deposit")
        ui.open_mailbox(leaving=True)
        assert not ui.mailbox
        assert not app.Backend.call(SimpleNamespace(), "deposit", *([1] * 8))
    with patch.object(app, "MODE", "private"):
        def reviewed(marker=None, text=TEXT):
            ui = fake.connected()
            fill(ui, text)
            ui.mail_go.invoke()
            assert ui.pending == "deposit" and ui.backend.calls[0][1][:6] == (
                "inspect", fake.ME, RECIPIENT, NODE, "", "")
            ui.receive("deposit", dict(status="review", marker=marker))
            assert ui.mail_stage == "review" and ui.mail_go["state"] == "disabled"
            assert ui.mail_sender.get() == RECIPIENT and ui.mail_node.get() == NODE
            ui.mail_go.invoke()
            assert len(ui.backend.calls) == 1 and not ui.grant
            ui.mail_remove.set(True)
            ui.mail_actions()
            ui.mail_go.invoke()
            ui.mail_go.invoke()
            assert len(ui.backend.calls) == 2 and ui.backend.grant.value == 2
            return ui

        ui = reviewed()
        assert ui.backend.calls[-1][1][:6] == ("leave", fake.ME, RECIPIENT, NODE, TEXT, "")
        ui.receive("deposit", dict(status="accepted", handed_over=True))
        assert "unconfirmed" in ui.mail_text["text"] and not ui.grant
        ui.close_mailbox()
        assert ui.body.get("1.0", "end-1c") == "Separate direct draft" and not ui.deposit_body
        ui = reviewed(MARKER, "")
        assert ui.backend.calls[-1][1][:6] == ("resolve", fake.ME, RECIPIENT, NODE, "", MARKER)
        ui.receive("deposit", dict(status="resolved"))
        ui.mail_go.invoke()
        assert len(ui.backend.calls) == 2 and "Nothing submitted" in ui.mail_text["text"]
        for how in ("cancel", "focus", "close", "expiry"):
            ui = reviewed()
            if how == "cancel":
                ui.mail_end.invoke()
            elif how == "focus":
                ui.mail_focus_out(SimpleNamespace(widget=ui.mailbox))
            elif how == "expiry":
                with patch.object(app, "mail_clock", return_value=ui.grant["until"]):
                    ui.mail_watch()
            else:
                ui.close()
            assert not ui.grant and ui.backend.grant.value == 0 and app.DEPOSIT_UNKNOWN in ui.mail_text["text"]
            ui.receive("deposit", dict(status="accepted", handed_over=True))
            assert app.DEPOSIT_UNKNOWN in ui.mail_text["text"] and not ui.pending
        ui = fake.connected()
        fill(ui)
        ui.mail_go.invoke()
        ui.receive("deposit", dict(status="review", marker=False))
        assert ui.mail_stage == "result" and len(ui.backend.calls) == 1
        ui = fake.connected()
        fill(ui)
        ui.mail_go.invoke()
        ui.receive("deposit", dict(status="review", marker=None))
        ui.mail_remove.set(True)
        ui.mail_back.invoke()
        ui.mail_go.invoke()
        ui.receive("deposit", dict(status="review", marker=None))
        assert not ui.mail_remove.get()
        ui.mail_remove.set(True)
        ui.mail_node.content = ["aa" * 16]  # a changed field cannot redirect an existing approval
        ui.mail_go.invoke()
        assert all(args[0] == "inspect" for _, args in ui.backend.calls)
        ui = reviewed()
        ui.receive("exit", fake.LOST)
        assert not ui.grant and not ui.mailbox and app.DEPOSIT_UNKNOWN in ui.mail_lost
    print("PASS Direct exclusion, separate draft, review, local resolution, cancellation and worker death")


def worker():
    import test_states as fake
    uncertain, warning = app.deposit_summary(dict(status="no_receipt", handed_over=True))
    assert warning and "No acknowledgment" in uncertain and app.DEPOSIT_UNKNOWN in uncertain
    withheld, warning = app.deposit_summary(dict(status="insufficient_time", handed_over=False))
    assert warning and "Nothing submitted" in withheld and "fresh review" in withheld
    scope = tuple(bytes.fromhex(x) for x in (OWN, RECIPIENT, NODE))
    module = SimpleNamespace(approve=Mock(return_value=object()), pending=Mock(return_value=MARKER),
                             resolve=Mock(return_value=True),
                             submit=Mock(return_value=SimpleNamespace(status="transferred", handed_over=True)))
    shared, parent = SimpleNamespace(value=3), os.getppid()
    request = ["deposit", ["leave", OWN, RECIPIENT, NODE, TEXT, "", 3, 267]]
    channel = fake.Channel(fake.SUBMITTED, request, request)
    with patch.dict(sys.modules, messenger=fake.engine_double(), mailbox_submit=module), \
            patch.object(app, "MODE", "private"), patch.object(app, "mail_clock", return_value=100):
        app.serve(channel, None, shared, app.BUILD, parent)
        assert channel.answers[1] == dict(status="transferred", handed_over=True)
        assert "unconfirmed" in app.deposit_summary(channel.answers[1])[0]
        assert not channel.answers[2]["ok"] and module.approve.call_count == 1
        assert module.approve.call_args.args[:4] == (*scope, TEXT)
        assert module.approve.call_args.kwargs["seconds"] == 167
        module.submit.assert_called_once_with(module.approve.return_value, sender=scope[0], recipient=scope[1],
                                              node=scope[2], text=TEXT)
        inspect = ("inspect", OWN, RECIPIENT, NODE, "", "", 3, 280)
        resolve = ("resolve", OWN, RECIPIENT, NODE, "", MARKER, 3, 280)
        app.deposit(shared, parent, *inspect)
        app.deposit(shared, parent, *resolve)
        module.pending.assert_called_once_with(*scope)
        module.resolve.assert_called_once_with(*scope, MARKER)
        shared.value = 0
        app.deposit(shared, parent, *request[1])
        app.deposit(shared, parent, *resolve)
        assert module.submit.call_count == module.resolve.call_count == 1
        assert not module.approve.call_args.args[4].allowed()
    print("PASS worker scope, single use, token withdrawal and transfer wording")


def shown():
    import test_desktop as desk
    import tkinter as tk
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp, XDG_DATA_HOME=tmp), \
            patch.object(app, "Backend", desk.StandIn), patch.object(app, "MODE", "private"):
        for factor in (1.0, 1.5):
            root = tk.Tk()
            try:
                root.tk.call("tk", "scaling", factor * 96 / 72)
                ui = app.Desktop(root)
                root.geometry("900x540")
                ui.name.insert(0, "Synthetic")
                ui.host.insert(0, "127.0.0.1")
                ui.connect.invoke()
                ui.receive("start", dict(ok=True, connected=True, address=OWN, messages=[]))
                root.update()
                assert ui.leave_button.winfo_viewable()
                fill(ui)
                root.update()
                ui.mail_go.invoke()
                ui.receive("deposit", dict(status="review", marker=None))
                root.update()
                assert ui.mail_stage == "review" and ui.deposit_body.get("1.0", "end-1c") == TEXT
                assert str(ui.mail_go["state"]) == "disabled" and ui.mail_scope == (OWN, RECIPIENT, NODE, TEXT)
                assert ui.mailbox.winfo_rooty() + ui.mailbox.winfo_height() <= root.winfo_screenheight()
                assert all(w.winfo_viewable() and w.winfo_height() >= w.winfo_reqheight()
                           for w in (ui.mail_go, ui.mail_check, ui.mail_end))
                ui.mail_check.invoke()
                ui.mail_go.invoke()
                root.update()
                assert ui.pending == "deposit" and ui.backend.grant.value == 2
                ui.mail_end.invoke()
                assert ui.backend.grant.value == 0
                ui.receive("deposit", dict(status="accepted", handed_over=True))
                assert app.DEPOSIT_UNKNOWN in ui.mail_text["text"]
                assert ui.body.get("1.0", "end-1c") == "Separate direct draft"
            finally:
                root.after_cancel(ui.timer)
                root.destroy()
    print("PASS shown Tk deposit controls at 100% and 150% text with a recording worker")


if __name__ == "__main__":
    if sys.argv[1:] == ["--tk"]:
        shown()
    else:
        assert not sys.argv[1:]
        states()
        worker()
