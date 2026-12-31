"""The Recently heard list and the one explicit route request of the desktop. Synthetic inputs only.

python3 -IB linux/test_discovery.py [direct|private] runs the state and worker checks without a display. Recording
widgets stand in for Tk, as in test_states.py. Two of them let the engine of this tree answer: its set_discovery,
request_peer_path, status and shutdown run over doubles for Reticulum and LXMF, on a clock the check sets. No
interface, identity, announcement or network exists there, and the addresses and the one name are fixed fixtures.
python3 -IB linux/test_discovery.py --tk draws the real controls on an isolated display with a recording worker.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
import types
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app

A, B, C = "a1" * 16, "b2" * 16, "c3" * 16  # synthetic addresses of nobody
NAME = "Synthetic Ann"
OFF = "Listening is off, as at every start. Nothing is listed."


def peer(address, age=45, name=None, state="known", hops=1, response=False):
    return dict(address=address, display_name=name, age_seconds=age, path_state=state, hops=hops,
                is_path_response=response)


def lookup(address, status="waiting", left=30, sent=True, refreshed=False):
    return dict(address=address, status=status, remaining_seconds=left, request_sent=sent, refreshed=refreshed)


def full(*rows, on=True, seen=None, own=None, messages=(), connected=True, **more):
    """A complete snapshot as the engine writes one, with its four fields about peers."""
    return dict(ok=True, connected=connected, address=own, messages=list(messages), discovery_enabled=on,
                discovery_ttl_seconds=600, nearby_peers=list(rows), peer_lookup=seen, **more)


def peer_calls(ui):
    return [call for call in ui.backend.calls if call[0] in app.PEER_OPS]


def listed(ui):
    return [text[:32] for text in ui.peer_list.get(0, "end")]


def engine_doubles(live):
    """What the engine's list and route request use of Reticulum, as doubles: a handler registry, a route table
    this check sets, and a recall that knows every address. Returns the set of addresses with a route."""
    known, transport = set(), live.transport
    transport.register_announce_handler = Mock(
        side_effect=lambda handler: setattr(handler, "_rns_transport_cb_signature_len", 5))
    transport.deregister_announce_handler = Mock()
    transport.has_path = Mock(side_effect=lambda dest: dest in known)
    transport.hops_to, transport.PATHFINDER_M = Mock(return_value=2), 128
    live.inbox.R.Identity.recall = Mock(side_effect=lambda dest, **how: dest)
    live.inbox.R.Destination.hash = Mock(side_effect=lambda key, *aspects: key)
    live.inbox.R.Reticulum = types.SimpleNamespace(exit_handler=Mock())
    live.inbox.router.exit_handler = Mock()
    live.inbox.rns = types.SimpleNamespace(drop_path=Mock())
    return known


def an_ordinary_flow_lists_two_peers_keeps_the_draft_and_requests_one_route(fake):
    """The engine of this tree answers the window, over doubles for Reticulum. Listening is off until it is
    chosen. Opening and refreshing the list ask the engine for nothing. Two heard addresses are listed in full
    with age, stored route and the unverified name. Choosing one asks before a draft changes hands, keeps the
    draft on No and on Yes, and sends nothing. One approved route request makes one request: a second press, a
    status check and a route that arrives make no other, and nothing is announced or handed to LXMF."""
    import messenger
    with fake.real_engine() as live:
        ui, known = live.ui, engine_doubles(live)
        request = live.transport.request_path
        ui.uncertain = True  # an earlier warning about this draft, which nothing here may take away
        before = list(ui.backend.calls)
        assert ui.peers is None and str(ui.peers_button["state"]) == "normal"
        ui.peers_button.invoke()
        ui.relist_button.invoke()
        assert ui.peers and ui.backend.calls == before and not ui.listening and listed(ui) == []
        assert ui.listen_button["text"] == "Start listening" and ui.peer_summary["text"] == OFF
        live.tick(101)  # a status check reads and never switches listening on
        assert not ui.listening and not peer_calls(ui)
        live.transport.register_announce_handler.assert_not_called()
        # Opt in: one request, also when the button is pressed again before the answer.
        ui.listen_button.invoke()
        ui.listen_button.invoke()
        assert peer_calls(ui) == [("set_discovery", (True,))] and ui.pending == "set_discovery"
        assert ui.send_button["state"] == "disabled" and "Waiting" in ui.peer_said["text"]
        live.answer()
        assert ui.listening and not ui.pending and ui.listen_button["text"] == "Stop listening"
        assert "Heard up to now: 0 of at most 32, each dropped 10 min" in ui.peer_summary["text"]
        live.transport.register_announce_handler.assert_called_once()
        # Two announcements, as the engine's callback stores them: B older and in a route answer, A newer with a name.
        with messenger._peers:
            live.inbox.peers[bytes.fromhex(B)] = (live.clock - 200, None, True)
            live.inbox.peers[bytes.fromhex(A)] = (live.clock - 45, NAME, False)
        known.add(bytes.fromhex(B))
        live.tick(103)
        assert listed(ui) == [] and "The list below is older: choose Refresh list." in ui.peer_summary["text"]
        calls = len(ui.backend.calls)
        ui.relist_button.invoke()
        first, second = ui.peer_list.get(0, "end")
        assert listed(ui) == [A, B] and len(ui.backend.calls) == calls  # complete addresses, and nothing asked
        assert f"heard 47 s ago · no route stored · unverified name: {NAME}" in first, first
        assert "in a route answer 3 min ago · route stored, 2 hops · no name shown" in second, second
        assert "older" not in ui.peer_summary["text"] and "Heard up to now: 2" in ui.peer_summary["text"]
        # Choosing a row with a draft for another address: asked first. No keeps everything.
        ui.peer_list.selection_set(0)
        with patch.object(app.messagebox, "askyesno", return_value=False) as question:
            ui.pick_button.invoke()
        text = question.call_args.args[1]
        assert question.call_count == 1 and fake.PEER in text and A in text and "Nothing is sent now." in text
        assert ui.to_address.get() == fake.PEER and fake.draft(ui) == "Kept draft" and ui.uncertain
        assert ui.peer_note == "The recipient and the draft are unchanged."
        # Yes changes the recipient only. The draft still belongs to the address it was written for.
        with patch.object(app.messagebox, "askyesno", return_value=True):
            ui.pick_button.invoke()
        assert ui.to_address.get() == A and fake.draft(ui) == "Kept draft" and ui.draft_peer == fake.PEER
        assert ui.uncertain and not ui.pending and len(ui.backend.calls) == calls and ui.route_to["text"] == A
        request.assert_not_called()
        # One explicit route request for the address shown: Cancel asks nothing, Request route asks once.
        with patch.object(app, "review", return_value=False) as question:
            ui.route_button.invoke()
        assert question.call_args.args[0] == "Request route" and A in question.call_args.args[1]
        assert len(ui.backend.calls) == calls and ui.peer_note == "Nothing was requested."
        with patch.object(app, "review", return_value=True) as question:
            ui.route_button.invoke()
            ui.route_button.invoke()  # pressed again before the answer
            ui.refresh_button.invoke()
        assert question.call_count == 1 and peer_calls(ui)[1:] == [("request_peer_path", (A, False))]
        live.answer()
        request.assert_called_once_with(bytes.fromhex(A))
        said = ui.route_said["text"]
        assert said == "One route request was sent. Waiting up to 30 s for an answer. No message was sent.", said
        assert not ui.guide["text"].startswith("Not sent") and ui.route is None  # apart from a Send notice
        # Within the engine's two seconds the same request is not made again, and another one is refused.
        with patch.object(app, "review", return_value=True):
            live.tick(104)
            ui.route_button.invoke()
            live.answer()
            assert request.call_count == 1 and "Waiting up to" in ui.route_said["text"] and not ui.peer_note
            ui.refresh_button.invoke()
            live.answer()
        assert request.call_count == 1 and ui.connected and ui.status["text"] == "Interface online"
        assert ui.peer_note == "No route result. Wait a moment before another route request. Nothing sent."
        live.inbox.rns.drop_path.assert_not_called()
        # Status checks only read. A route that arrives is reported for the rest of the 30 seconds, then no more.
        for at in (106, 108):
            live.tick(at)
        assert request.call_count == 1 and "Waiting up to" in ui.route_said["text"]
        known.add(bytes.fromhex(A))
        live.tick(110)
        said = ui.route_said["text"]
        assert said == ("A route arrived and is stored here. That is not delivery and does not show that the "
                        "recipient can receive now. No message was sent."), said
        live.tick(134)
        assert ui.route_said["text"] == "" and ui.lookup is None and request.call_count == 1
        # Off again: the rows go, and so does a selection.
        ui.listen_button.invoke()
        live.answer()
        assert not ui.listening and listed(ui) == [] and ui.peer_list.curselection() == ()
        assert ui.peer_summary["text"] == OFF and str(ui.pick_button["state"]) == "disabled"
        live.transport.deregister_announce_handler.assert_called_once()
        assert [call[0] for call in peer_calls(ui)] == ["set_discovery", "request_peer_path", "request_peer_path",
                                                        "request_peer_path", "set_discovery"]
        ui.close_peers()
        ui.to_address.set(fake.PEER)
        ui.backend.calls[:] = [call for call in ui.backend.calls if call[0] not in app.PEER_OPS]  # counted above


def stale_rows_sessions_questions_and_stop_change_nothing(fake):
    """Rows are bound to the address they were drawn with and to the worker that listed them. A later arrival
    never moves another address under a selection, an address that left the list cannot be chosen, and an answer
    that comes after the list, the address, the connection or the session changed asks and changes nothing. A
    stop closes the window, tells the worker to end a waiting route request and shows no late answer."""
    ui = fake.connected()
    engine = ui.backend
    ui.to_address.set(fake.PEER)
    ui.body.insert("1.0", "Kept draft")
    ui.uncertain = True
    ui.peers_button.invoke()
    ui.receive("status", full(peer(A), peer(B, 90), own=fake.ME))
    ui.relist_button.invoke()
    ui.peer_list.selection_set(1)
    ui.show_peers()
    assert listed(ui) == [A, B] and ui.chosen_peer() == B and str(ui.pick_button["state"]) == "normal"
    # C arrives on top: the rows stay as drawn, and row 1 is still B, not the A that is second in the engine's list now.
    ui.receive("status", full(peer(C, 1), peer(A, 46), peer(B, 91), own=fake.ME))
    assert listed(ui) == [A, B] and ui.chosen_peer() == B and "older" in ui.peer_summary["text"]
    # B leaves the engine's list: its row cannot be chosen, and says so.
    ui.receive("status", full(peer(C, 2), peer(A, 47), own=fake.ME))
    assert listed(ui) == [A, B] and ui.chosen_peer() is None and str(ui.pick_button["state"]) == "disabled"
    with patch.object(app.messagebox, "askyesno") as question:
        ui.pick_button.invoke()
    assert not question.called and ui.peer_note == app.PEER_GONE and ui.to_address.get() == fake.PEER
    # The answer to the draft question comes after the list was refreshed, or the window closed: nothing changes.
    ui.relist_button.invoke()
    ui.peer_list.selection_set(1)
    assert listed(ui) == [C, A] and ui.chosen_peer() == A
    with patch.object(app.messagebox, "askyesno", side_effect=lambda *a, **k: ui.relist_button.invoke() or True):
        ui.pick_button.invoke()
    assert ui.to_address.get() == fake.PEER and ui.peer_note == app.PEER_CHANGED and ui.chosen_peer() is None
    ui.peer_list.selection_set(1)
    with patch.object(app.messagebox, "askyesno", side_effect=lambda *a, **k: ui.close_peers() or True):
        ui.pick_button.invoke()
    assert ui.to_address.get() == fake.PEER and ui.peers is None and fake.draft(ui) == "Kept draft"
    # A route question answered after the recipient or the connection changed asks the engine for nothing.
    ui.peers_button.invoke()
    for change in (lambda: ui.to_address.set(B), lambda: ui.receive("status", full(own=fake.ME, connected=False)),
                   lambda: ui.close_peers()):
        ui.to_address.set(A)
        ui.receive("status", full(own=fake.ME))
        if not ui.peers:
            ui.peers_button.invoke()
        with patch.object(app, "review", side_effect=lambda *a, **k: change() or True):
            ui.refresh_button.invoke()
        assert not peer_calls(ui) and not ui.pending
        assert ui.peers is None or ui.peer_note == app.PEER_CHANGED
    # No address, this profile's own address and a session that is not connected and idle: no question at all.
    ui.peers_button.invoke()
    ui.receive("status", full(own=fake.ME))
    with patch.object(app, "review") as question:
        for recipient, why in (("", ""), (fake.ME[:-1], ""), (fake.ME, "This is your own address.")):
            ui.to_address.set(recipient)
            ui.route_button.invoke()
            assert str(ui.route_button["state"]) == "disabled" and ui.route_said["text"] == why
        ui.to_address.set(A)
        ui.receive("status", full(own=fake.ME, connected=False))
        ui.route_button.invoke()
        ui.listen_button.invoke()
        assert ui.route_said["text"] == app.PEER_BUSY and str(ui.listen_button["state"]) == "disabled"
    assert not question.called and not peer_calls(ui)
    # A listening switch is with the worker when the session is lost. Its window closes, and an answer that
    # comes afterwards, as if from the old worker, is not taken over by the next session.
    ui.receive("status", full(peer(A), own=fake.ME))
    ui.relist_button.invoke()
    ui.listen_button.invoke()
    assert peer_calls(ui) == [("set_discovery", (False,))] and ui.listening and listed(ui) == [A]
    fake.lost(ui)
    assert ui.peers is None and not ui.listening and ui.heard is None and not ui.peer_rows and not ui.pending
    assert fake.draft(ui) == "Kept draft" and ui.uncertain and str(ui.peers_button["state"]) == "disabled"
    ui.peers_button.invoke()
    assert ui.peers is None  # no session: nothing to list
    fresh = fake.reconnect(ui)
    ui.receive("start", full(own=fake.ME, on=False))
    ui.receive("set_discovery", full(peer(B), own=fake.ME))
    assert not ui.listening and ui.heard is None and fresh.calls == [fake.SUBMITTED] and not ui.pending
    ui.peers_button.invoke()
    assert listed(ui) == [] and ui.peer_summary["text"] == OFF
    # Stop under a route request: the window closes, the worker is told to end the wait, and the late answer
    # is shown nowhere. The draft and the warning about it stay.
    ui.to_address.set(A)
    ui.receive("status", full(own=fake.ME))
    with patch.object(app, "review", return_value=True):
        ui.refresh_button.invoke()
    assert fresh.calls[-1] == ("request_peer_path", (A, True)) and fresh.grant.value == 0
    ui.shut_down()
    assert fresh.grant.value == app.HALT and fresh.calls[-1] == ("shutdown", ()) and ui.peers is None
    ui.receive("request_peer_path", full(peer(B), own=fake.ME, seen=lookup(A)))
    assert not ui.pending and not ui.listening and ui.lookup is None and ui.stopping
    ui.receive("shutdown", dict(ok=True))
    fresh.alive = False
    ui.respond()
    assert ui.backend is None and fake.draft(ui) == "Kept draft" and ui.uncertain and ui.to_address.get() == A
    assert fresh.calls.count(("request_peer_path", (A, True))) == 1 and engine.grant.value == 0
    # A stop with no route request waiting writes nothing where a mailbox page's number goes.
    ui = fake.connected()
    ui.peers_button.invoke()
    ui.listen_button.invoke()
    engine = ui.backend
    ui.shut_down()
    assert engine.grant.value == 0 and ui.peers is None and engine.calls[-1] == ("shutdown", ())


def malformed_or_partial_snapshots_offer_nothing_and_whole_ones_stay_usable(fake):
    """What a snapshot says of peers is read whole or not at all, and never decides whether its messages are
    shown. A reply to a switch or a route request that is not a complete snapshot is not taken over, and a
    refusal leaves the connection status, the draft and the bottom line as they were."""
    good = peer(A, name=NAME)
    assert app.heard_peers(full(good, peer(B, 0, hops=None, state="missing_path")), fake.ME) == [
        dict(address=A, name=NAME, age=45, state="known", hops=1, response=False),
        dict(address=B, name=None, age=0, state="missing_path", hops=None, response=False)]
    assert app.heard_peers(full(on=True), fake.ME) == [] and app.heard_peers(full(good, on=False), fake.ME) is None
    bad = [dict(good, address=A.upper()), dict(good, address=A[:-1]), dict(good, address=f"<{A}>"),
           dict(good, address=fake.ME), dict(good, address=None), dict(good, age_seconds=-1),
           dict(good, age_seconds=True), dict(good, age_seconds="45"), dict(good, age_seconds=4.5),
           dict(good, path_state="online"), dict(good, path_state=None), dict(good, path_state=["known"]),
           dict(good, hops=-1), dict(good, hops="1"), dict(good, hops=True), dict(good, is_path_response=0),
           dict(good, is_path_response=None), dict(good, display_name=7), dict(good, display_name=[NAME]),
           {k: v for k, v in good.items() if k != "address"}, {k: v for k, v in good.items() if k != "age_seconds"},
           {k: v for k, v in good.items() if k != "path_state"}, {k: v for k, v in good.items() if k != "is_path_response"},
           [A], A, None, app.Repeated(good)]
    for row in bad:
        assert app.heard_peers(full(peer(B), row), fake.ME) is None, row
    assert app.heard_peers(full(good, dict(good)), fake.ME) is None  # the same address twice
    assert app.heard_peers(full(*(peer(format(n, "032x")) for n in range(1, 34))), fake.ME) is None  # more than 32
    for rows in (None, {}, "rows", 3):
        assert app.heard_peers(dict(full(), nearby_peers=rows), fake.ME) is None
    assert app.heard_peers({k: v for k, v in full(good).items() if k != "nearby_peers"}, fake.ME) is None
    for on in (1, "true", None):
        assert app.heard_peers(dict(full(good), discovery_enabled=on), fake.ME) is None
    assert app.heard_peers(app.Repeated(full(good)), fake.ME) is None and app.heard_peers(None, fake.ME) is None
    # A name is the sender's words: never a reason to drop a row, and never a second line or a direction mark.
    for name in ("", "   ", "x" * 49, "two\nlines", "tab\there", "right\u202eleft", "zero\u200bwidth", "nb\u00a0sp"):
        assert app.heard_peers(full(peer(A, name=name)), fake.ME)[0]["name"] is None, repr(name)
    assert app.heard_peers(full(peer(A, name="x" * 48)), fake.ME)[0]["name"] == "x" * 48
    # The route request: none, exactly the engine's fields, or unreadable.
    seen = lookup(A)
    assert app.peer_lookup(full(seen=seen)) == seen and app.peer_lookup(full()) is None
    assert app.peer_lookup({}) is None and app.peer_lookup(None) is False
    for wrong in (dict(seen, address=A.upper()), dict(seen, status="online"), dict(seen, status=None),
                  dict(seen, remaining_seconds=31), dict(seen, remaining_seconds=-1), dict(seen, remaining_seconds=True),
                  dict(seen, request_sent=1), dict(seen, refreshed=None), {"address": A}, [seen], "waiting", 0, False,
                  app.Repeated(seen)):
        assert app.peer_lookup(full(seen=wrong)) is False, wrong
    assert app.lookup_words(False, A) == "The status of the route request could not be read."
    assert app.lookup_words(seen, B) == "" and app.lookup_words(None, A) == ""
    # No wording about a route claims that anyone is online or that anything was delivered.
    for status in app.LOOKUPS:
        for sent in (True, False):
            for refreshed in (True, False):
                words = app.lookup_words(lookup(A, status, 7, sent, refreshed), A)
                assert words and not any(claim in words.lower() for claim in (
                    "online", "delivered", "reachable", "will arrive", "received", "nearby")), words
    assert "Nothing was requested" in app.lookup_words(lookup(A, "blocked", 0, False), A)
    # In the window: a list that cannot be read offers no row, and the conversation is shown all the same.
    ui = fake.connected()
    ui.peers_button.invoke()
    ui.receive("status", full(peer(A), peer(B), own=fake.ME, messages=[fake.row(fake.PEER, "Hello")]))
    ui.relist_button.invoke()
    ui.peer_list.selection_set(0)
    ui.to_address.set(fake.PEER)
    assert listed(ui) == [A, B] and "Hello" in fake.shown(ui)
    for broken in (full(peer(A), dict(peer(B), address=B.upper()), own=fake.ME),
                   dict(full(own=fake.ME), nearby_peers=None),
                   {k: v for k, v in full(peer(A), own=fake.ME).items() if k != "nearby_peers"}):
        ui.receive("status", dict(broken, messages=[fake.row(fake.PEER, "Hello"), fake.row(fake.PEER, "Again")]))
        assert listed(ui) == [] and ui.heard is None and ui.chosen_peer() is None, broken
        assert "could not read the list" in ui.peer_summary["text"] and str(ui.pick_button["state"]) == "disabled"
        assert ui.connected and "Again" in fake.shown(ui) and ui.status["text"] == "Interface online"
        ui.receive("status", full(peer(A), peer(B), own=fake.ME, messages=[fake.row(fake.PEER, "Hello")]))
        ui.relist_button.invoke()
        assert listed(ui) == [A, B]  # a whole snapshot is usable again
    # A snapshot of an engine without the fields, and a failed check: listening is not shown as on.
    for answer in (fake.snapshot(), dict(ok=False, error="Cannot save history. Check free space.")):
        ui.receive("status", full(peer(A), own=fake.ME))
        ui.relist_button.invoke()
        ui.receive("status", answer)
        assert not ui.listening and listed(ui) == [] and ui.heard is None and ui.lookup is None, answer
    ui.receive("status", full(own=fake.ME, on=False))
    # An unreadable route request is said, and is not a reason to hide the list.
    ui.receive("status", full(peer(A), own=fake.ME, seen=dict(lookup(fake.PEER), status="delivered")))
    assert ui.lookup is False and ui.route_said["text"] == "The status of the route request could not be read."
    assert ui.heard and ui.listening
    # Replies to the two requests: only a complete snapshot of this address is taken over.
    ui.receive("status", full(own=fake.ME, on=False))
    ui.note("Earlier error", True)
    for reply in (dict(ok=True, discovery_enabled=True, nearby_peers=[]), dict(ok=True),
                  dict(full(peer(A), own=fake.OTHER)), {k: v for k, v in full(own=fake.ME).items() if k != "messages"},
                  dict(full(own=fake.ME), nearby_peers=[7]), dict(full(own=fake.ME), connected="yes"),
                  dict(full(own=fake.ME, seen={"address": A}))):
        ui.listen_button.invoke()
        assert ui.pending == "set_discovery"
        ui.next_status = 99
        ui.receive("set_discovery", reply)
        assert not ui.listening and not ui.pending and ui.peer_note == app.PEER_PARTIAL and ui.next_status == 0, reply
        assert ui.connected and ui.hint["text"] == "Earlier error" and listed(ui) == []
    ui.listen_button.invoke()
    ui.receive("set_discovery", dict(ok=False, error="Could not start listening for announcements."))
    assert ui.peer_note == "Listening was not confirmed. Could not start listening for announcements."
    assert ui.connected and ui.status["text"] == "Interface online" and ui.hint["text"] == "Earlier error"
    assert str(ui.send_button["state"]) == "normal" and not ui.pending
    with patch.object(app, "review", return_value=True):
        ui.route_button.invoke()
    ui.receive("request_peer_path", dict(ok=False, error="A message for this recipient is still queued. Check "
                                                         "delivery before retrying."))
    assert ui.peer_note.startswith("No route result. A message for this recipient is still queued.")
    assert ui.connected and ui.hint["text"] == "Earlier error" and ui.route is None and not ui.guide["text"].startswith("Not")
    # An answer nobody is waiting for, or to another request than the one that is waiting, changes nothing.
    ui.receive("request_peer_path", full(peer(A), own=fake.ME, seen=lookup(fake.PEER)))
    assert not ui.listening and ui.lookup is None
    ui.listen_button.invoke()
    ui.receive("request_peer_path", full(peer(A), own=fake.ME))
    assert not ui.listening and ui.pending == "set_discovery"
    ui.receive("set_discovery", full(peer(A), own=fake.ME))
    assert ui.listening and listed(ui) == [A] and not ui.pending and not ui.peer_note


def the_worker_takes_the_two_requests_only_as_the_window_sends_them(fake):
    """Strict arguments on the worker's side of the pipe: a started session, one true or false, or one complete
    lower-case address with one true or false. Everything else is refused before the engine is called."""
    start = list(fake.SUBMITTED)
    start = [start[0], list(start[1])]
    fine = json.dumps(dict(ok=True, connected=True, address=fake.ME, messages=[]))

    def engine():
        double = fake.engine_double()
        double.set_discovery, double.request_peer_path = Mock(return_value=fine), Mock(return_value=fine)
        return double

    wrong = [["set_discovery", []], ["set_discovery", [1]], ["set_discovery", ["true"]], ["set_discovery", [None]],
             ["set_discovery", [True, True]], ["set_discovery", [[True]]], ["set_discovery", {"enabled": True}],
             ["request_peer_path", []], ["request_peer_path", [A]], ["request_peer_path", [A, 1]],
             ["request_peer_path", [A, None]], ["request_peer_path", [A, "false"]],
             ["request_peer_path", [A.upper(), False]], ["request_peer_path", [f"<{A}>", False]],
             ["request_peer_path", [A + " ", False]], ["request_peer_path", [A[:-1], False]],
             ["request_peer_path", [A + "a1", False]], ["request_peer_path", [[A], False]],
             ["request_peer_path", [None, False]], ["request_peer_path", [A, False, False]],
             ["Request_peer_path", [A, False]], ["request_path", [A]], ["_peer_lookup", [A, False]]]
    refused = dict(ok=False, error=app.NOT_SERVED)
    # Before a session has started nothing of this reaches an engine, which is not even imported.
    for request in (["set_discovery", [True]], ["request_peer_path", [A, False]], *wrong):
        channel = fake.Channel(request, start)
        with patch.dict(sys.modules, messenger=None, mailbox_api=None):
            app.serve(channel, None, types.SimpleNamespace(value=0), app.BUILD, os.getpid())
        assert channel.answers == [refused] and channel.closed, request
    double = engine()
    channel = fake.Channel(start, *wrong, ["set_discovery", [True]], ["request_peer_path", [A, False]],
                           ["request_peer_path", [B, True]], ["set_discovery", [False]], ["status", []],
                           ["shutdown", []])
    with patch.dict(sys.modules, messenger=double, mailbox_api=None):
        app.serve(channel, None, types.SimpleNamespace(value=0), app.BUILD, os.getpid())
    assert channel.answers[1:1 + len(wrong)] == [refused] * len(wrong)
    assert [answer["ok"] for answer in channel.answers[1 + len(wrong):]] == [True] * 6
    assert fake.engine_calls(double) == [
        ("start", tuple(start[1])), ("status", ()), ("shutdown", ()), ("set_discovery", (True,)),
        ("set_discovery", (False,)), ("request_peer_path", (A, False)), ("request_peer_path", (B, True))]
    # An engine without the two entry points is not asked through any other, and the session goes on.
    older = fake.engine_double()
    channel = fake.Channel(start, ["set_discovery", [True]], ["request_peer_path", [A, False]], ["status", []],
                           ["shutdown", []])
    with patch.dict(sys.modules, messenger=older, mailbox_api=None):
        app.serve(channel, None, None, app.BUILD, os.getpid())
    assert channel.answers[1:3] == [refused, refused] and channel.answers[3]["ok"] and channel.answers[4]["ok"]
    assert fake.engine_calls(older) == [("start", tuple(start[1])), ("status", ()), ("shutdown", ())]
    # The window's end of the pipe counts the arguments too, in both builds.
    queued = types.SimpleNamespace(commands=Mock())
    assert app.served("set_discovery") and app.served("request_peer_path")
    for op, args in (("set_discovery", ()), ("set_discovery", (True, True)), ("request_peer_path", (A,)),
                     ("request_peer_path", (A, False, False))):
        assert app.Backend.call(queued, op, *args) is False
    assert not queued.commands.put_nowait.called
    app.Backend.call(queued, "request_peer_path", A, True)
    queued.commands.put_nowait.assert_called_once_with(("request_peer_path", (A, True)))


def a_stop_ends_a_waiting_route_request_in_the_worker(fake):
    """The pipe carries one command at a time, so the stop command itself waits behind a route request. The
    number the window writes at Stop reaches the worker past that: the engine is asked to stop at once, the
    route request ends without its request, and the stop command that follows gets the answer of that one stop.
    First with a stand-in engine, then with the engine of this tree waiting for a route to go."""
    start = [fake.SUBMITTED[0], list(fake.SUBMITTED[1])]
    closing = json.dumps(dict(ok=False, error="Session is closing. No route request sent."))
    stopped = json.dumps(dict(ok=False, cleanup="failed", error="Shutdown incomplete."))  # passed on as it is
    shared = types.SimpleNamespace(value=0)
    released = threading.Event()
    double = fake.engine_double()
    double.request_peer_path = Mock(side_effect=lambda *args: closing if released.wait(5) else "{}")
    double.shutdown = Mock(side_effect=lambda: (released.set(), stopped)[1])
    channel = fake.Channel(start, ["request_peer_path", [A, True]], ["status", []], ["shutdown", []])
    began = time.monotonic()
    timer = threading.Timer(0.2, setattr, (shared, "value", app.HALT))
    timer.start()
    with patch.dict(sys.modules, messenger=double, mailbox_api=None):
        app.serve(channel, None, shared, app.BUILD, os.getpid())
    timer.join()
    assert time.monotonic() - began < 3 and double.shutdown.call_count == 1
    assert channel.answers[1:] == [json.loads(closing), json.loads(double.status.return_value), json.loads(stopped)]
    assert channel.closed
    # Stop written before the request is read: the engine is not asked for a route, and stops once, as asked.
    double = fake.engine_double()
    double.request_peer_path = Mock()
    channel = fake.Channel(start, ["request_peer_path", [A, False]], ["shutdown", []])
    with patch.dict(sys.modules, messenger=double, mailbox_api=None):
        app.serve(channel, None, shared, app.BUILD, os.getpid())
    assert channel.answers[1] == json.loads(closing) and channel.answers[2]["ok"]
    assert not double.request_peer_path.called and double.shutdown.call_count == 1
    # No stop, or no shared memory: the request runs as it is, and a lost pipe still stops the engine once.
    for number in (types.SimpleNamespace(value=0), types.SimpleNamespace(value=7), None):
        double = fake.engine_double()
        double.request_peer_path = Mock(return_value=double.status.return_value)
        channel = fake.Channel(start, ["request_peer_path", [A, True]])
        with patch.dict(sys.modules, messenger=double, mailbox_api=None):
            app.serve(channel, None, number, app.BUILD, os.getpid())
        double.request_peer_path.assert_called_once_with(A, True)
        assert channel.answers[1]["ok"] and double.shutdown.call_count == 1
    # The engine of this tree, over doubles for Reticulum: a refresh has dropped the route and waits for it to go.
    import messenger
    with fake.real_engine() as live:
        engine_doubles(live)
        live.transport.has_path = Mock(return_value=True)  # the old route never goes
        shared = types.SimpleNamespace(value=0)
        channel = fake.Channel(start, ["request_peer_path", [fake.PEER, True]], ["shutdown", []])
        began = time.monotonic()
        timer = threading.Timer(0.3, setattr, (shared, "value", app.HALT))
        timer.start()
        with patch.object(app, "begin", return_value=json.dumps(dict(ok=True))), \
                patch.dict(sys.modules, messenger=messenger):
            app.serve(channel, None, shared, app.BUILD, os.getpid())
        timer.join()
        assert channel.answers[1:] == [json.loads(closing), dict(ok=True)], channel.answers
        assert time.monotonic() - began < 4
        live.inbox.rns.drop_path.assert_called_once_with(bytes.fromhex(fake.PEER))
        live.transport.request_path.assert_not_called()
        live.inbox.router.exit_handler.assert_called_once()
        live.inbox.R.Reticulum.exit_handler.assert_called_once()


def states():
    import test_states as fake
    print(f"mode {app.MODE}, version {app.VERSION}")
    failed = 0
    for check in (an_ordinary_flow_lists_two_peers_keeps_the_draft_and_requests_one_route,
                  stale_rows_sessions_questions_and_stop_change_nothing,
                  malformed_or_partial_snapshots_offer_nothing_and_whole_ones_stay_usable,
                  the_worker_takes_the_two_requests_only_as_the_window_sends_them,
                  a_stop_ends_a_waiting_route_request_in_the_worker):
        try:
            check(fake)
            print("PASS", check.__name__)
        except Exception:  # report every check, then fail
            failed += 1
            print("FAIL", check.__name__)
            traceback.print_exc(limit=-1)
    print(f"{5 - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


def shown():
    """The real controls with a recording worker, at normal size and with text half as large again: the button in
    the main window, the list with two complete addresses, a selection, and the route question as a window of
    the peers window, closed unanswered. Nothing is requested."""
    import test_desktop as desk
    import tkinter as tk
    own, sizes = "01" * 16, []
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp, XDG_DATA_HOME=tmp), \
            patch.object(app, "Backend", desk.StandIn):
        for factor in (1.0, 1.5):
            root = tk.Tk()
            root_size = f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}"
            try:
                root.tk.call("tk", "scaling", factor * 96 / 72)
                ui = app.Desktop(root)
                ui.name.insert(0, "Synthetic")
                ui.host.insert(0, "127.0.0.1")
                ui.connect.invoke()
                ui.receive("start", full(own=own, on=False))
                root.update()

                def whole(widget, outer):  # mapped, inside its window, and no smaller than its words need
                    x, y = widget.winfo_rootx() - outer.winfo_rootx(), widget.winfo_rooty() - outer.winfo_rooty()
                    return (widget.winfo_viewable() and x >= 0 and y >= 0
                            and widget.winfo_width() >= widget.winfo_reqwidth()
                            and widget.winfo_height() >= widget.winfo_reqheight()
                            and x + widget.winfo_width() <= outer.winfo_width()
                            and y + widget.winfo_height() <= outer.winfo_height())

                cut = [name for name in ("peers_button", "share", "send_button", "body")
                       if not whole(getattr(ui, name), root)]
                assert not cut, (factor, cut, root.winfo_width(), root.winfo_height())
                # The button lies beside the words under the message box, not over them, and under Send.
                assert ui.keys.winfo_reqwidth() + ui.peers_button.winfo_width() <= ui.keys.winfo_width(), factor
                assert ui.peers_button.winfo_rooty() >= ui.compose.winfo_rooty() + ui.compose.winfo_height(), factor
                ui.peers_button.focus_force()
                root.update()
                assert root.focus_get() is ui.peers_button  # the keyboard reaches it
                ui.to_address.set(A)
                ui.body.insert("1.0", "Synthetic draft")

                def asked():
                    return [op for op in ui.backend.calls if op != "status"]

                ui.peers_button.invoke()
                ui.receive("status", full(peer(A, name=NAME), peer(B, 200, state="missing_path", hops=None,
                                                                   response=True), own=own))
                ui.relist_button.invoke()
                root.update()
                box = ui.peers
                assert asked() == ["start"] and box.winfo_viewable()  # status checks apart, nothing was asked
                assert [text[:32] for text in ui.peer_list.get(0, "end")] == [A, B]
                assert box.winfo_rootx() >= 0 and box.winfo_rooty() >= 0, factor
                assert box.winfo_rootx() + box.winfo_width() <= root.winfo_screenwidth(), factor
                assert box.winfo_rooty() + box.winfo_height() <= root.winfo_screenheight(), factor
                cut = [name for name in ("listen_button", "relist_button", "pick_button", "route_button",
                                         "refresh_button", "route_to", "route_said", "peer_summary")
                       if not whole(getattr(ui, name), box)]
                assert not cut, (factor, cut, box.winfo_width(), box.winfo_height())
                # Where the screen is smaller than all of it, the list gives its room and scrolls. No button does.
                fits = box.winfo_reqheight() <= root.winfo_screenheight() - 60
                row = ui.peer_list.bbox(0)
                assert ui.peer_list.winfo_viewable() and row and row[3] <= ui.peer_list.winfo_height(), factor
                assert not fits or ui.peer_list.winfo_height() >= 4 * row[3], (factor, ui.peer_list.winfo_height())
                sizes.append(f"{round(factor * 100)}% text: window {box.winfo_width()}x{box.winfo_height()}, list "
                             f"{ui.peer_list.winfo_height()} px high for rows of {row[3]} px")
                assert ui.route_to["text"] == A and str(ui.pick_button["state"]) == "disabled"
                ui.peer_list.selection_set(1)
                ui.peer_list.event_generate("<<ListboxSelect>>")
                root.update()
                assert str(ui.pick_button["state"]) == "normal" and ui.chosen_peer() == B
                with patch.object(app.messagebox, "askyesno", return_value=True) as question:
                    ui.pick_button.invoke()
                assert question.call_args.kwargs["parent"] is box and ui.to_address.get() == B
                assert ui.body.get("1.0", "end-1c") == "Synthetic draft" and ui.route_to["text"] == B
                # The real question, as a window of the peers window. Closing it unanswered is No.
                questions = []

                def close_question():
                    questions.extend(w for w in box.winfo_children() if isinstance(w, tk.Toplevel))
                    for question in questions:
                        assert question.winfo_viewable() and question.title() == "Refresh route"
                        question.destroy()

                root.after(400, close_question)
                ui.refresh_button.invoke()
                root.update()
                assert len(questions) == 1 and ui.peer_note == "Nothing was requested."
                assert ui.peer_said["text"] == "Nothing was requested." and whole(ui.peer_said, box)
                assert asked() == ["start"] and not ui.pending
                ui.close_peers()
                root.update()
                assert ui.peers is None and str(ui.peers_button["state"]) == "normal"
            finally:
                root.after_cancel(ui.timer)
                root.destroy()
    print(f"PASS shown Tk peers window with a recording worker, mode {app.MODE}, screen "
          f"{root_size}: " + "; ".join(sizes))


if __name__ == "__main__":
    if sys.argv[1:] == ["--tk"]:
        shown()
    else:
        states()
