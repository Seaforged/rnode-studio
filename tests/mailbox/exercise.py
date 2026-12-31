"""Isolated LXMF retrieval. Run python -IBu tests/mailbox/exercise.py --interrupt-removal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import argparse, json, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
if not sys.flags.isolated or not sys.flags.dont_write_bytecode or not __debug__:
    raise SystemExit("Use python -IB without optimization.")
sys.path.insert(0, str(REPO / "tests" / "interop"))
import check
assert Path(check.__file__).resolve() == REPO / "tests/interop/check.py"

class Node(check.Node):
    def result(self, step):
        value = super().result(step)
        if type(value) is dict and "fatal" in value:
            raise RuntimeError(f"Failure in {step}: {value['fatal']} {value['where']}")
        return value

def await_value(what, function, seconds=40):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = function()
        if value: return value
        time.sleep(0.15)
    raise TimeoutError(what)

def interrupted_fetch(client, node, phase, history, tid, mid, sender, body):
    assert node.call("interrupt", phase, tid, client.address)
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(client.call, "fetch", sender, node.address, True)
        try:
            assert node.call("intercepted")
            assert node.call("check_stored", tid, client.address)
            snapshot = json.loads(history.read_bytes())
            assert snapshot["seen"] == [mid]
            row, = snapshot["rows"]
            assert row["id"] == mid and row["peer"] == sender and row["text"] == body
            assert row["outgoing"] is False and row["state"] == "received"
            assert not pending.done()
            print("PASS exact on-disk row and seen ID while node still holds the removal request and file")
        finally:
            node.call("resume")
        return pending.result()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--deposit-only", action="store_true")
    parser.add_argument("--long", action="store_true")
    parser.add_argument("--retain-first", action="store_true")
    parser.add_argument("--interrupt-removal", action="store_true",
                        help="cut the link before node removal, restart and retry, then cut before the reply")
    options = parser.parse_args()
    if options.interrupt_removal and (options.deposit_only or options.retain_first):
        parser.error("--interrupt-removal requires a fresh fetch with removal enabled")
    body = "\U0001f30a" * 512 if options.long else "Private synthetic note \u2603\nOffline transfer"
    names = ["messenger", "mailbox_receive", "mailbox_store"]
    if not options.deposit_only: names.append("mailbox_sync")
    files = [REPO / "messenger" / (name + ".py") for name in names]
    files.append(REPO / "tests/local_delivery.py")
    source = {file: file.read_bytes() for file in files}
    print("RNS 1.6.2 / LXMF 0.9.4, private 127.0.0.1 TCP, no shared instance", flush=True)
    for file, buf in source.items():
        print(file.name, sha256(buf).hexdigest())
    deadline = time.monotonic() + 150
    with tempfile.TemporaryDirectory(prefix="lxmf-check-") as tmp, ExitStack() as group:
        root = Path(tmp).resolve()
        check.HERE = root
        (root / "participant.py").write_bytes((HERE / "participant.py").read_bytes())
        for file, buf in source.items(): (root / file.name).write_bytes(buf)
        def start(role, port=0):
            peer = Node(group, root / role, deadline, role, port)
            if port: await_value("connected", lambda: peer.call("online"), 12)
            return peer
        node = start("node")
        port = node.initial["port"]
        initial = start("recipient", port)
        recipient = initial.address
        recipient_announce = initial.call("signed")
        initial.stop()
        assert initial.proc.poll() == 0
        print("PASS recipient synthetic signed announce then recipient process exited")
        sender = start("sender", port)
        sender_announce = sender.call("signed")
        assert sender.call("cache", recipient, recipient_announce)
        assert node.call("announce")
        await_value("sender path", lambda: sender.call("known", node.address))
        mid = sender.call("send", node.address, recipient, body)
        sent = await_value("sender proof", lambda: sender.call("sent"), 55)
        assert sent["resource"] == options.long
        # LXMF 0.9.4 increments the client counter after updating its store.
        # Keep the exact single-deposit assertion once both are observable.
        previous = None
        def deposited():
            nonlocal previous
            info = node.call("info")
            if info != previous:
                print(f"deposit counters={info}", flush=True)
                previous = info
            return info["stored"] and info["received"]
        await_value("node store and receipt", deposited)
        assert node.call("check_stored", sent["tid"], recipient)
        info = node.call("info")
        assert info == dict(calls=[], stored=1, received=1, served=0), info
        sender.stop()
        print(f"PASS {len(body.encode())} UTF-8 bytes via real propagated {'resource' if options.long else 'packet'} stored with stamp and proof while recipient offline, then sender exited")
        def reopen():
            client = start("recipient", port)
            assert client.address == recipient and client.call("cache", sender.address, sender_announce)
            assert node.call("announce")
            await_value("receiver path", lambda: client.call("known", node.address))
            return client
        client = reopen()
        print("PASS recipient reopened after sender exit, validated signed sender announce, node identity and path known")
        if not options.deposit_only:
            expected_calls = []
            steps = [(False, None), (True, None)] if options.retain_first else [(True, None)]
            if options.interrupt_removal:
                steps = [(True, "before"), (True, "after")]
            for served, (cleanup, phase) in enumerate(steps, 1):
                if phase:
                    result = interrupted_fetch(client, node, phase, root / "recipient/profile/history.json",
                                               sent["tid"], mid, sender.address, body)
                else:
                    result = client.call("fetch", sender.address, node.address, cleanup)
                info = node.call("info")
                print(f"fetch cleanup={cleanup} cut={phase}: {result}, node counters={info}")
                assert result == dict(status="link_lost" if phase else "verified", listed=1, requested=1, verified=1,
                                      cleanup_attempted=int(cleanup), rows=1)
                expected_calls += [[True, None, None, 1], [True, 1, 0, 1]]
                if cleanup: expected_calls += [[True, None, 1, -1 if phase == "before" else 0]]
                assert info["calls"] == expected_calls
                assert info["received"] == 1 and info["served"] == served, info
                assert client.call("verify", mid, sender.address, body)
                if cleanup and phase != "before":
                    assert info["stored"] == 0 and node.call("removed")
                else:
                    assert info["stored"] == 1 and node.call("check_stored", sent["tid"], recipient)
                assert all(item[0] for item in info["calls"])
                print("PASS live and on-disk recipient history matched exact signed message ID, sender and text")
                if phase:
                    client.stop()
                    client = reopen()
                    assert client.call("verify", mid, sender.address, body)
                    assert node.call("info") == info
                    print("PASS one exact row after restart and no automatic mailbox request")
            empty = client.call("fetch", sender.address, node.address, True)
            assert empty == dict(status="empty", listed=0, requested=0, verified=0, cleanup_attempted=0, rows=1)
            assert node.call("info")["calls"] == expected_calls + [[True, None, None, 0]]
            print("PASS empty follow-up without spurious removal")
            client.stop()
            client = start("recipient", port)
            assert client.address == recipient and client.call("verify", mid, sender.address, body)
            print("PASS recipient restart loaded exactly one matching row")
        client.stop()
        node.stop()
    assert not root.exists()
    for file, data in source.items(): assert data == file.read_bytes(), file.name + " changed during test"
    print("PASS clean exits, private profiles removed, source unchanged")

if __name__ == "__main__":
    main()
