"""Two fresh LXMF identities over IPv4 loopback. Uses neither shared instances nor actual radios."""
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def child(folder, port):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "messenger"))
    import messenger
    if "--fast-test" in sys.argv[3:]:
        # Local test processes only. The app never overrides network costs.
        import RNS
        RNS.Transport.DESTINATION_COST = 8.0
        RNS.Transport.DESTINATION_VALUE = 8.0
    # Keep a dedicated reply stream. Upstream exit_handler redirects Python stdout.
    output = sys.stdout
    output.reconfigure(encoding="utf-8")
    sys.stdout = sys.stderr
    def reply(value):
        print("RESULT " + value, file=output, flush=True)
    info = json.loads(messenger.start(str(folder), "127.0.0.1" if port else "", port, "Local test"))
    if not port and info["ok"]:
        import RNS
        server, = [i for i in RNS.Transport.interfaces if hasattr(i, "server")]
        info["port"] = server.server.server_address[1]
    reply(json.dumps(info))
    for line in sys.stdin:
        cmd, *args = json.loads(line)
        if cmd == "stamp_ready":
            reply(json.dumps(messenger._active().dest.stamp is not None))
            continue
        if cmd == "learned":
            import RNS
            dest = bytes.fromhex(args[0])
            reply(json.dumps(RNS.Identity.recall(dest) is not None and RNS.Transport.has_path(dest)))
            continue
        reply(getattr(messenger, cmd)(*args))
        if cmd == "shutdown":
            break


class Peer:
    def __init__(self, root, port=0, script=__file__, extra=()):
        self.p = subprocess.Popen([sys.executable, "-IBu", script, str(root), str(port), *extra],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.initial = self.read()
        assert self.initial["ok"], self.initial
        self.address = self.initial["address"]

    def read(self):
        for line in self.p.stdout:
            if line.startswith(b"RESULT "):
                return json.loads(line[7:])
        raise RuntimeError("Peer exited before replying")

    def run(self, *params):
        self.p.stdin.write((json.dumps(params) + "\n").encode())
        self.p.stdin.flush()
        return self.read()

    def stop(self):
        try:
            if self.p.poll() is None:
                assert self.run("shutdown")["ok"]
                assert self.p.wait(timeout=10) == 0
        finally:
            if self.p.poll() is None:
                self.p.kill()
                self.p.wait()
            self.p.stdout.close()
            self.p.stdin.close()


def until(test, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.2)
    raise AssertionError("Local exchange timed out")


def deliver(sender, receiver, text):
    def attempt():
        result = sender.run("send", receiver.address, text)
        if result["ok"]:
            return True
        assert result["error"].startswith("Path requested"), result["error"]
        time.sleep(8)
    # New Reticulum destinations need a persisted stamp before first use.
    until(attempt, seconds=720)
    def found(peer, state):
        return [r for r in peer.run("status")["messages"] if r["text"] == text and r["state"] == state]
    until(lambda: found(receiver, "received") and found(sender, "delivered"), 100)
    a, = found(sender, "delivered")
    b, = found(receiver, "received")
    assert a["id"] == b["id"] and a["outgoing"] and not b["outgoing"]
    assert a["peer"] == receiver.address and b["peer"] == sender.address


def test_exchange():
    assert not sys.flags.optimize
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folder = root / "one"
        profile = folder / "reticulum"
        folder.mkdir(mode=0o700)
        profile.mkdir(mode=0o700)
        (profile / "config").write_text(
            "[reticulum]\nshare_instance = no\nenable_transport = no\n"
            "[interfaces]\n[[Listener]]\ntype = TCPServerInterface\nenabled = yes\n"
            "listen_ip = 127.0.0.1\nlisten_port = 0\n")
        with ExitStack() as cleanup:
            args = ["--fast-test"] if "--fast-test" in sys.argv else []
            a = Peer(folder, extra=args)
            cleanup.callback(a.stop)
            b = Peer(root / "two", a.initial["port"], extra=args)
            cleanup.callback(b.stop)
            until(lambda: b.run("status")["connected"])
            for other, text in [("invalid", "hello"), (b.address, ""), (a.address, "self"),
                                (b.address, "x" * 2049)]:
                assert not a.run("send", other, text)["ok"]
            assert a.run("announce")["ok"] and b.run("announce")["ok"]
            started = time.monotonic()
            last = None

            def paths_ready():
                nonlocal last
                status = (sum(peer.run("stamp_ready") for peer in (a, b)),
                          sum([a.run("learned", b.address), b.run("learned", a.address)]))
                if status != last:
                    print(f"{time.monotonic()-started:.1f}s stamps {status[0]}/2, paths {status[1]}/2", flush=True)
                    last = status
                return status[1] == 2

            until(paths_ready, 720)
            print("PASS both announces and paths", flush=True)
            deliver(a, b, "Outbound \u2603\nSecond line")
            deliver(b, a, "Reply \u2693")
            deliver(a, b, "Large " + "\U0001f30a" * 480)
            history = a.run("status")["messages"]
            assert len(history) == 3
            print("PASS two-way direct delivery, acknowledgements and resource", flush=True)
        restored = Peer(folder)
        try:
            assert restored.address == a.address
            assert restored.initial["messages"] == history
            print("PASS local history and identity after restart", flush=True)
        finally:
            restored.stop()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        test_exchange()
    else:
        child(Path(sys.argv[1]), int(sys.argv[2]))
