"""Run from a source checkout with python -IB tests/interop/check.py."""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1] / "messenger"
SHORT = "Hello \u2603\nLine two \u2014 \u65e5\u672c\u8a9e"
LONG = "\U0001f30a" * 512  # Exactly 2048 UTF-8 bytes, too large for one link packet.


class Node:
    def __init__(self, group, folder, deadline, *args):
        self.deadline = deadline
        folder.mkdir(exist_ok=True, mode=0o700)
        env = os.environ.copy()
        for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
                     "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            env[name] = str(folder)
        if os.name == "nt":
            env["HOMEDRIVE"], env["HOMEPATH"] = os.path.splitdrive(str(folder))
        self.proc = subprocess.Popen(
            [sys.executable, "-IBu", str(HERE / "participant.py"), *map(str, args)],
            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        group.callback(self.close)
        self.lines = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()
        self.initial = self.result("startup")
        self.address = self.initial["address"]

    def read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def result(self, step):
        left = self.deadline - time.monotonic()
        try:
            raw = self.lines.get(timeout=max(0, min(left, 60)))
        except queue.Empty:
            raise TimeoutError("Timed out during " + step) from None
        if raw is None:
            code = self.proc.wait(timeout=10)
            reason = "protocol worker exception" if code == 71 else f"exit {code}"
            raise RuntimeError(f"Participant stopped during {step} ({reason})")
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("ok") is False:
            raise RuntimeError("Messenger failed during " + step)
        return data

    def call(self, cmd, *args):
        self.proc.stdin.write((json.dumps([cmd, *args], ensure_ascii=False) + "\n").encode("utf8"))
        self.proc.stdin.flush()
        return self.result(cmd)

    def stop(self):
        assert self.call("stop")
        assert self.proc.wait(timeout=12) == 0

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        self.proc.stdin.close()
        self.proc.stdout.close()


def wait_for(what, check, seconds=90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.2)
    raise TimeoutError("Timed out waiting for " + what)


def exercise(tmp, engine):
    deadline = time.monotonic() + 360
    with ExitStack() as group:
        ref = Node(group, tmp / "reference", deadline)
        sink = ref.initial["sink"]

        def start():
            return Node(group, tmp / "client", deadline, engine, ref.initial["port"])

        client = start()
        assert ref.address != client.address and not client.initial["messages"]
        wait_for("connection", lambda: client.call("status")["connected"])

        def snapshot():
            info = client.call("status")
            assert set(info) == {"ok", "address", "name", "connected", "messages",
                                 "destination_stamp", "pending_verification", "expired_unverified"}
            assert info["destination_stamp"] in (None, "pending", "ready")
            assert info["address"] == client.address and info["name"] == "Test client"
            for field in ("pending_verification", "expired_unverified"):
                assert type(info.get(field)) is int and info[field] >= 0, field
            return info

        def rows():
            return snapshot()["messages"]

        def check_client(key, text, state):
            row, = [row for row in rows() if row["id"] == key]
            assert (row["peer"], row["text"], row["state"]) == (ref.address, text, state)
            assert row["outgoing"] == (state == "delivered")

        def proved(msg):
            return msg["id"] in ref.call("status")["proved"]

        # Only the recipient has announced. The sender knows a usable path
        # while the recipient has neither a path nor a cached verification key.
        client.call("announce")
        wait_for("one-way path", lambda: ref.call("known", client.address))
        assert not client.call("recognizes", ref.address)
        print("PASS only the recipient is known before first contact", flush=True)
        held = []

        def check_held():
            view = snapshot()
            assert not view["messages"] and view["expired_unverified"] == 0
            assert view["pending_verification"] <= len(held)
            public = json.dumps(view, ensure_ascii=False)
            assert ref.address not in public
            for key, text in held:
                assert text not in public and key not in public
            return view["pending_verification"] == len(held)

        assert check_held()
        for direct, body in ((True, "First contact via direct"), (False, "First contact via opportunistic")):
            incoming = ref.call("send", client.address, body, direct, direct)
            assert incoming["direct"] == direct and not incoming["resource"]
            held.append((incoming["id"], body))
            method = "direct" if direct else "opportunistic"
            wait_for(method + " private hold before sender announcement", check_held, 120 if direct else 30)
            wait_for(method + " protocol proof while held", lambda: proved(incoming), 30)
            assert check_held() and not client.call("recognizes", ref.address)
            print("PASS first-contact", method, "acknowledged with identity and text withheld", flush=True)

        ref.call("announce")
        wait_for("both paths and receipt control",
                 lambda: ref.call("known", client.address) and client.call("known", ref.address)
                 and client.call("known", sink))
        wait_for("verification after sender announcement", lambda: snapshot()["pending_verification"] == 0)
        assert len(rows()) == len(held) and snapshot()["expired_unverified"] == 0
        for key, body in held:
            check_client(key, body, "received")
        print("PASS later announcement releases both verified packets to the inbox exactly once", flush=True)

        for resource, body in ((False, SHORT), (True, LONG)):
            # The only ticket was in the first, initially unverified message.
            incoming = ref.call("send", client.address, body, True, False)
            assert incoming["direct"] and incoming["resource"] == resource
            wait_for("proof at reference sender", lambda: proved(incoming), 120)
            wait_for("client acceptance after proof", lambda: any(r["id"] == incoming["id"] for r in rows()))
            check_client(incoming["id"], body, "received")
            result = client.call("send", ref.address, body)
            assert "warning" not in result
            key = result["messages"][-1]["id"]
            wait_for("proof at client sender", lambda: any(
                r["id"] == key and r["state"] == "delivered" for r in rows()))
            wait_for("ticket-enforcing peer acceptance after proof", lambda: any(
                m["id"] == key for m in ref.call("status")["inbox"]), 30)
            check_client(key, body, "delivered")
            msg, = [m for m in ref.call("status")["inbox"] if m["id"] == key]
            assert msg == dict(id=key, text=body, source=client.address, dest=ref.address,
                               signed=True, direct=True, ticket=True)
            print("PASS signed direct", "resource" if resource else "packet", "and ticketed reply", flush=True)

        body = "Known peer via opportunistic"
        opportunistic = ref.call("send", client.address, body, False)
        assert not opportunistic["direct"] and not opportunistic["resource"]
        wait_for("opportunistic proof", lambda: proved(opportunistic))
        wait_for("opportunistic inbox entry", lambda: any(r["id"] == opportunistic["id"] for r in rows()))
        check_client(opportunistic["id"], body, "received")
        print("PASS known signed opportunistic packet reaches the inbox", flush=True)

        # A network proof can precede application-level filtering.
        filtered = ref.call("send", client.address, LONG + "x")
        assert filtered["direct"] and filtered["resource"]
        wait_for("proof on filtered message", lambda: proved(filtered))
        assert len(rows()) == 7
        print("PASS oversized text filtered despite protocol proof", flush=True)

        late = ref.initial["late"]
        assert not client.call("recognizes", late)
        assert client.call("shorten_hold")
        body = "This envelope must expire"
        expiring = ref.call("send_late", client.address, body)
        assert not expiring["direct"] and not expiring["resource"]

        def counters():
            view = snapshot()
            public = json.dumps(view, ensure_ascii=False)
            assert late not in public and expiring["id"] not in public and body not in public
            return view["pending_verification"], view["expired_unverified"]

        wait_for("pending expiry control", lambda: counters() == (1, 0), 20)
        wait_for("proof on expiry control", lambda: proved(expiring), 20)
        wait_for("unverified expiration", lambda: counters() == (0, 1), 15)
        assert not client.call("recognizes", late)
        ref.call("announce_late")
        wait_for("expired sender announcement", lambda: client.call("known", late))
        assert counters() == (0, 1)
        print("PASS expired first contact remains private after late announcement", flush=True)

        result = client.call("send", sink, "Without proof")
        assert "warning" not in result
        sent = result["messages"][-1]
        assert sent["peer"] == sink and sent["outgoing"] and sent["state"] == "queued"
        wait_for("unproved message at sink", lambda: ref.call("status")["withheld"])
        captured = ref.call("status")["withheld"][0]
        assert captured == dict(id=sent["id"], source=client.address, dest=sink,
                                signed=True, text="Without proof", link=True)
        time.sleep(2)
        history = rows()
        assert len(history) == 8 and history[-1] == sent
        assert counters() == (0, 1)
        print("PASS link bytes without a proof remain queued", flush=True)
        client.stop()
        restored = start()
        history[-1]["state"] = "unconfirmed"
        assert restored.address == client.address
        assert restored.initial["messages"] == history
        assert restored.initial["pending_verification"] == restored.initial["expired_unverified"] == 0
        restored.stop()
        ref.stop()
        print("PASS identity and history survived restart, unresolved send marked unconfirmed", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without optimization")
    source = (ENGINE / "messenger.py").read_bytes()
    print("Messenger SHA-256", sha256(source).hexdigest(), flush=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        # Both process starts use the same source, even during parallel development.
        (root / "messenger.py").write_bytes(source)
        exercise(root, root)
    if source != (ENGINE / "messenger.py").read_bytes():
        raise SystemExit("The engine changed during testing. Rerun this check.")
    print("PASS clean process exits and temporary profile removal", flush=True)
