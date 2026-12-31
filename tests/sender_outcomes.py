"""What the sender saves against what the recipient stored. Two LXMF processes over IPv4 loopback.

In each case the recipient's own test process withholds one thing: every proof of a message packet, only
the first, the message packets, every link, a transfer above its limit, every proof of a resource, or the
first proof of a resource before it refuses the next transfer. The sender runs Messenger unchanged. The test
counts each LXMF transmission, each copy that reached the recipient's router, and the rows both sides finally
save. Then: refusals before any hand-off, a recipient that falls silent after one delivered text, and a stop
while a text is under way followed by a restart and a fresh exchange. Temporary profiles only. No radios,
shared instances or network beyond loopback.

python -IB tests/sender_outcomes.py [case ...]
"""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import time

if __name__ == "__main__" and sys.flags.optimize:
    raise SystemExit("sender_outcomes.py requires assertions. Run without -O or -OO.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from local_delivery import Peer, guard_test_process, until

LARGE = "Large " + "\u2693" * 480  # above one link packet: LXMF sends a resource
CASES = {  # withheld by the recipient, text, sender's final state, copies the recipient keeps
    "nothing": (None, "Synthetic normal", "delivered", 1),
    "every_proof": ("proofs", "Synthetic proof lost", "unconfirmed", 1),
    "first_proof": ("first proof", "Synthetic late proof", "delivered", 1),
    "message": ("messages", "Synthetic message lost", "unconfirmed", 0),
    "links": ("links", "Synthetic no link", "failed", 0),
    "over_limit": ("limit", LARGE, "failed", 0),
    "resource_proof": ("resource proofs", LARGE, "unconfirmed", 1),
    "refused_after_timeout": ("first resource proof, then limit", LARGE, "unconfirmed", 1),
}
FINAL = ("delivered", "failed", "unconfirmed")


def child(folder, port):
    guard_test_process()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
    import messenger
    import LXMF
    import RNS
    # Local test processes only, as local_delivery.py --fast-test. The app never overrides network costs.
    RNS.Transport.DESTINATION_COST = RNS.Transport.DESTINATION_VALUE = 8.0
    counts = dict(transmissions=0, packets=0, resource_parts=0, arrived=0, dropped=0, lxmf_attempts_at_failure=None)
    policy = dict(what=None)

    # Counting and withholding in this test process only. Messenger's own code is not touched.
    def wrap(owner, name, around):
        original = getattr(owner, name)
        setattr(owner, name, lambda *args, **kwargs: around(original, *args, **kwargs))

    def withheld(what):
        if policy["what"] == what or (what == "proofs" and policy["what"] == "first proof" and not counts["dropped"]):
            counts["dropped"] += 1
            return True
        return False

    def transmission(send, msg):
        counts["transmissions"] += 1
        return send(msg)

    def packet(send, pkt):
        receipt = send(pkt)  # False: not sent. None: sent without a receipt, as resource parts are.
        if receipt is not False and pkt.destination.type == RNS.Destination.LINK and pkt.packet_type == RNS.Packet.DATA:
            key = {RNS.Packet.NONE: "packets", RNS.Packet.RESOURCE: "resource_parts"}.get(pkt.context)
            if key:
                counts[key] += 1
        return receipt

    def arrival(deliver, router, *args, **kwargs):
        counts["arrived"] += 1
        return deliver(router, *args, **kwargs)

    def receive(original, link, pkt):
        if pkt.packet_type == RNS.Packet.DATA and pkt.context == RNS.Packet.NONE and withheld("messages"):
            return
        return original(link, pkt)

    def inbound(original, *args, **kwargs):
        return None if withheld("everything") else original(*args, **kwargs)  # a board switched off

    def resource_proof(prove, resource):
        if policy["what"] == "first resource proof, then limit" and not counts["dropped"]:
            counts["dropped"] += 1
            messenger._active().router.delivery_per_transfer_limit = 1  # the next transfer is refused
            return None
        return None if withheld("resource proofs") else prove(resource)

    def failure(fail, router, msg):
        counts["lxmf_attempts_at_failure"] = msg.delivery_attempts
        return fail(router, msg)

    validate = RNS.Link.validate_request
    wrap(LXMF.LXMessage, "send", transmission)
    wrap(RNS.Packet, "send", packet)
    wrap(LXMF.LXMRouter, "lxmf_delivery", arrival)
    wrap(LXMF.LXMRouter, "fail_message", failure)
    wrap(RNS.Link, "receive", receive)
    wrap(RNS.Transport, "inbound", inbound)
    wrap(RNS.Link, "prove_packet", lambda prove, link, pkt: None if withheld("proofs") else prove(link, pkt))
    wrap(RNS.Resource, "prove", resource_proof)
    RNS.Link.validate_request = staticmethod(lambda *args: None if withheld("links") else validate(*args))

    def withhold(what):
        assert what in (None, "proofs", "first proof", "messages", "links", "limit", "resource proofs",
                        "first resource proof, then limit", "everything"), what
        policy["what"] = what
        # Kilobytes. LARGE is above one, Messenger's own limit is 8.
        messenger._active().router.delivery_per_transfer_limit = 1 if what == "limit" else 8
        return True

    output = sys.stdout  # upstream exit_handler redirects Python stdout
    output.reconfigure(encoding="utf-8")
    sys.stdout = sys.stderr

    def reply(value):
        print("RESULT " + value, file=output, flush=True)
    info = json.loads(messenger.start(str(folder), "127.0.0.1" if port else "", port, "Outcome test"))
    if not port and info["ok"]:
        server, = [i for i in RNS.Transport.interfaces if hasattr(i, "server")]
        info["port"] = server.server.server_address[1]
    reply(json.dumps(info))
    for line in sys.stdin:
        cmd, *args = json.loads(line)
        if cmd == "stamp_ready":
            reply(json.dumps(messenger._active().dest.stamp is not None))
        elif cmd == "learned":
            dest = bytes.fromhex(args[0])
            reply(json.dumps(RNS.Identity.recall(dest) is not None and RNS.Transport.has_path(dest)))
        elif cmd == "withhold":
            reply(json.dumps(withhold(*args)))
        elif cmd == "counts":
            reply(json.dumps(dict(counts, pending=len(messenger._active().router.pending_outbound))))
        else:
            reply(getattr(messenger, cmd)(*args))
            if cmd == "shutdown":
                break


def peer(folder, port=0):
    if not port:
        folder.mkdir(mode=0o700, parents=True)
        (folder / "reticulum").mkdir(mode=0o700)
        (folder / "reticulum" / "config").write_text(
            "[reticulum]\nshare_instance = no\nenable_transport = no\n"
            "[interfaces]\n[[Listener]]\ntype = TCPServerInterface\nenabled = yes\n"
            "listen_ip = 127.0.0.1\nlisten_port = 0\n")
    return Peer(folder, port, script=__file__, extra=["--child"])


def acquainted(a, b):
    assert a.run("announce")["ok"] and b.run("announce")["ok"]
    until(lambda: a.run("learned", b.address) and b.run("learned", a.address), 720)


def submit(a, b, text):
    def attempt():
        result = a.run("send", b.address, text)
        if not result["ok"]:
            assert result["error"].startswith("Path requested"), result["error"]
            time.sleep(4)
        return result["ok"]
    until(attempt, 120)


def row(peer_or_rows, text):
    rows = peer_or_rows if isinstance(peer_or_rows, list) else peer_or_rows.run("status")["messages"]
    return [r for r in rows if r["text"] == text]


def saved(folder, text):
    """States of this text in the history a stopped profile left on disk."""
    history = folder / "history.json"
    rows = json.loads(history.read_bytes())["rows"] if history.exists() else []
    return [r["state"] for r in rows if r["text"] == text]


def outcome(root, name):
    withheld, text, expected_state, expected_copies = CASES[name]
    with ExitStack() as cleanup:
        b = peer(root / name / "recipient")
        cleanup.callback(b.stop)
        a = peer(root / name / "sender", b.initial["port"])
        cleanup.callback(a.stop)
        until(lambda: a.run("status")["connected"])
        acquainted(a, b)
        assert b.run("withhold", withheld)
        start = time.monotonic()
        submit(a, b, text)
        until(lambda: row(a, text)[0]["state"] in FINAL and a.run("counts")["pending"] == 0, 300)
        seconds = round(time.monotonic() - start, 1)
        live = row(a, text)[0]["state"]
        sent, got = a.run("counts"), b.run("counts")
        a.stop()
        b.stop()
    result = dict(case=name, withheld=withheld, seconds=seconds, shown=live,
                  saved=saved(root / name / "sender", text), stored=len(saved(root / name / "recipient", text)),
                  transmissions=sent["transmissions"], packets=sent["packets"],
                  resource_parts=sent["resource_parts"], lxmf_attempts_at_failure=sent["lxmf_attempts_at_failure"],
                  arrived=got["arrived"], withheld_at_recipient=got["dropped"])
    result["expected"] = dict(saved=[expected_state], stored=expected_copies)
    result["pass"] = result["saved"] == [expected_state] and result["stored"] == expected_copies
    return result


def preflight(root):
    """Refusals before any hand-off: no row, no LXMF transmission, nothing at the recipient."""
    with ExitStack() as cleanup:
        b = peer(root / "preflight" / "recipient")
        cleanup.callback(b.stop)
        a = peer(root / "preflight" / "sender", b.initial["port"])
        cleanup.callback(a.stop)
        until(lambda: a.run("status")["connected"])
        acquainted(a, b)
        unknown = "0123456789abcdef0123456789abcdef"
        refused = [a.run("send", to, text) for to, text in
                   [("invalid", "x"), (b.address, " "), (a.address, "self"), (b.address, "x" * 2049),
                    (unknown, "no path")]]
        b.stop()
        until(lambda: not a.run("status")["connected"])
        refused.append(a.run("send", b.address, "offline"))
        sent = a.run("counts")
        rows = a.run("status")["messages"]
        a.stop()
    result = dict(case="preflight", refused=[r.get("error") for r in refused], rows=len(rows),
                  transmissions=sent["transmissions"], packets=sent["packets"])
    result["pass"] = not any(r["ok"] for r in refused) and not rows and not sent["transmissions"]
    return result


def silent(root):
    """The recipient falls silent after one delivered text, as a board switched off. LXMF keeps the link of
    the first text, so the next one leaves once over it and nothing answers again."""
    folder = root / "silent"
    first, second = "Synthetic before the silence", "Synthetic into the silence"
    with ExitStack() as cleanup:
        b = peer(folder / "recipient")
        cleanup.callback(b.stop)
        a = peer(folder / "sender", b.initial["port"])
        cleanup.callback(a.stop)
        until(lambda: a.run("status")["connected"])
        acquainted(a, b)
        submit(a, b, first)
        until(lambda: row(a, first)[0]["state"] in FINAL, 60)
        before = a.run("counts")["transmissions"]
        assert b.run("withhold", "everything")
        start = time.monotonic()
        submit(a, b, second)
        until(lambda: row(a, second)[0]["state"] in FINAL and a.run("counts")["pending"] == 0, 300)
        seconds = round(time.monotonic() - start, 1)
        sent, got = a.run("counts"), b.run("counts")
        a.stop()
        b.stop()
    sender, recipient = folder / "sender", folder / "recipient"
    result = dict(case="silent", first_saved=saved(sender, first), seconds=seconds, saved=saved(sender, second),
                  stored=len(saved(recipient, second)), transmissions=sent["transmissions"] - before,
                  lxmf_attempts_at_failure=sent["lxmf_attempts_at_failure"], dropped_at_recipient=got["dropped"])
    result["pass"] = (result["first_saved"] == ["delivered"] and result["stored"] == 0 and result["transmissions"] == 1
                      and result["saved"] == ["unconfirmed"])
    return result


def interrupted(root):
    """Stop the sender between LXMF attempts, start it again, then send a fresh text both ways."""
    folder = root / "restart"
    text, fresh, reply = "Synthetic pending at stop", "Synthetic after restart", "Synthetic reply"
    with ExitStack() as cleanup:
        b = peer(folder / "recipient")
        cleanup.callback(b.stop)
        a = peer(folder / "sender", b.initial["port"])
        cleanup.callback(a.stop)
        until(lambda: a.run("status")["connected"])
        acquainted(a, b)
        assert b.run("withhold", "proofs")
        submit(a, b, text)
        until(lambda: a.run("counts")["transmissions"] >= 1 and b.run("counts")["arrived"] >= 1, 120)
        at_stop = row(a, text)[0]["state"]
        a.stop()
        stopped = saved(folder / "sender", text)
        arrived = b.run("counts")["arrived"]
        a = peer(folder / "sender", b.initial["port"])
        cleanup.callback(a.stop)
        after_start = row(a.initial["messages"], text)[0]["state"]
        until(lambda: a.run("status")["connected"])
        time.sleep(30)  # LXMF would have tried again within this time
        quiet = dict(transmissions=a.run("counts")["transmissions"],
                     arrived=b.run("counts")["arrived"] - arrived)
        assert b.run("withhold", None)
        acquainted(a, b)
        submit(a, b, fresh)
        until(lambda: row(a, fresh)[0]["state"] in FINAL, 120)
        submit(b, a, reply)
        until(lambda: row(b, reply)[0]["state"] in FINAL and row(a, reply), 120)
        a.stop()
        b.stop()
    sender, recipient = folder / "sender", folder / "recipient"
    result = dict(case="restart", state_at_stop=at_stop, saved_at_stop=stopped, shown_after_start=after_start,
                  after_start_30_s=quiet, saved={t: saved(sender, t) for t in (text, fresh, reply)},
                  stored={t: saved(recipient, t) for t in (text, fresh, reply)})
    result["pass"] = (at_stop == "queued" and stopped == ["queued"] and after_start == "unconfirmed"
                      and quiet == dict(transmissions=0, arrived=0)
                      and result["saved"] == {text: ["unconfirmed"], fresh: ["delivered"], reply: ["received"]}
                      and result["stored"] == {text: ["received"], fresh: ["received"], reply: ["delivered"]})
    return result


def main(names):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        results = []
        for name in names or ["preflight", *CASES, "silent", "restart"]:
            if name == "preflight":
                results.append(preflight(root))
            elif name == "silent":
                results.append(silent(root))
            elif name == "restart":
                results.append(interrupted(root))
            else:
                results.append(outcome(root, name))
            print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    failed = [r["case"] for r in results if not r["pass"]]
    print("FAIL " + " ".join(failed) if failed else "PASS all cases", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    if "--child" in sys.argv:
        child(Path(sys.argv[1]), int(sys.argv[2]))
    else:
        raise SystemExit(main(sys.argv[1:]))
