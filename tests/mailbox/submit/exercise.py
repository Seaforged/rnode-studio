"""Private deposit, return and explicit fetch via a real loopback LXMF node.

Run python -IBu tests/mailbox/submit/exercise.py from the source tree.
No identity or path injection. Synthetic consent for the disposable peers only.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import queue
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
if not sys.flags.isolated or not sys.flags.dont_write_bytecode or not __debug__:
    raise SystemExit("Use python -IB without optimization.")
sys.path.insert(0, str(REPO / "tests" / "interop"))
import check
assert Path(check.__file__).resolve() == REPO / "tests/interop/check.py"


class Role(check.Node):
    def result(self, step):
        # A full-cost deposit can outlast the interop smoke test's one-minute timeout.
        try:
            raw = self.lines.get(timeout=max(0, min(self.deadline - time.monotonic(),
                                                    200 if step == "deposit" else 60)))
        except queue.Empty:
            raise TimeoutError("Timeout during " + step) from None
        if raw is None:
            raise RuntimeError(f"Stopped during {step}, exit {self.proc.wait(10)}")
        data = json.loads(raw)
        if isinstance(data, dict) and "fatal" in data:
            raise RuntimeError(f"{step} failed with {data['fatal']} at {data['where']}")
        return data


class Bus:
    """Fan out complete HDLC frames. Optionally lose one deposit proof only."""
    def __init__(self):
        self.lock, self.clients = threading.Lock(), []
        self.deposit = self.first_proof = None
        self.packets = self.proofs = self.dropped = 0
        self.armed = False

    def join(self, group, conn, role=None):
        conn.settimeout(2)
        group.callback(conn.close)
        with self.lock:
            self.clients.append(conn)
            if role == "node":
                self.node = conn
            elif role == "sender":
                self.sender = conn
        threading.Thread(target=self.run, args=(conn,), daemon=True).start()

    def arm(self):
        import RNS
        assert RNS.__version__ == "1.6.2"
        with self.lock:
            assert not self.armed and self.node in self.clients and self.sender in self.clients
            self.rns = RNS
            self.armed = True

    def lose_proof(self, conn, frame):
        # Called under the bus lock. Decode a copy, forward original bytes.
        rns = self.rns
        raw = frame.replace(b"\x7d\x5e", b"\x7e").replace(b"\x7d\x5d", b"\x7d")
        p = rns.Packet(None, raw)
        if not p.unpack() or p.destination_type != rns.Destination.LINK or p.context != rns.Packet.NONE:
            return False  # Includes LRPROOF, resource and link-control traffic.
        if conn is self.sender and p.packet_type == rns.Packet.DATA:
            self.packets += 1
            if self.packets == 1:
                self.deposit = (p.destination_hash, p.packet_hash)
        if (conn is self.node and p.packet_type == rns.Packet.PROOF and self.packets == 1
                and len(p.data) == rns.PacketReceipt.EXPL_LENGTH
                and (p.destination_hash, p.data[:rns.Identity.HASHLENGTH//8]) == self.deposit):
            self.proofs += 1
            if self.proofs == 1:
                self.first_proof = raw
                self.dropped += 1
                return True
            if raw != self.first_proof:
                self.first_proof = None
        return False

    def verify_backup(self):
        with self.lock:
            self.armed = False
            assert self.packets == 1, "Expected one deposit packet"
            assert self.dropped == 1 and self.proofs == 2 and self.first_proof is not None, \
                "Expected one lost proof followed by one identical proof"

    def run(self, conn):
        buf = b""
        try:
            while True:
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    return
                frames = (buf + chunk).split(b"\x7e")
                buf = frames.pop()
                assert len(buf) <= 8192
                for frame in frames:
                    if frame:
                        with self.lock:
                            if self.armed and self.lose_proof(conn, frame):
                                continue
                            for other in self.clients:
                                if other is not conn:
                                    other.sendall(b"\x7e" + frame + b"\x7e")
        except OSError:
            return
        finally:
            with self.lock:
                self.clients.remove(conn)


def exercise(options):
    files = list((REPO / "messenger").glob("*.py"))
    files += [REPO / "tests/local_delivery.py", Path(__file__).with_name("participant.py")]
    code = {f: f.read_bytes() for f in files}
    begin = time.monotonic()
    print("Loopback 127.0.0.1, RNS 1.6.2, LXMF 0.9.4, propagation cost 16, discovery",
          "test cost 8" if options.fast_discovery else "production defaults", flush=True)
    with tempfile.TemporaryDirectory(prefix="lxmf-submit-") as tmp, ExitStack() as group:
        check.HERE = root = Path(tmp).resolve()
        for path, buf in code.items():
            (root / path.name).write_bytes(buf)
        bus = Bus()

        def start(role):
            with socket.socket() as server:
                server.settimeout(15)
                server.bind(("127.0.0.1", 0))
                server.listen(1)
                client = Role(group, root / role, begin + 1200, role, server.getsockname()[1],
                              "yes" if options.fast_discovery else "no")
                conn, peer = server.accept()
                assert peer[0] == "127.0.0.1"
                bus.join(group, conn, role)
            check.wait_for(role + " connection", lambda: client.call("online"), 15)
            return client

        assert "SF_LAB_BACKUP_PROOF" not in os.environ, "Use --drop-first-proof to opt in"
        if options.drop_first_proof:
            with patch.dict(os.environ, SF_LAB_BACKUP_PROOF="1"):
                node = start("node")
        else:
            node = start("node")
        sender, recipient = start("sender"), start("recipient")
        assert len({node.address, sender.address, recipient.address}) == 3
        assert node.call("counts") == [0, 0, 0] and recipient.call("empty")
        assert not sender.call("known", recipient.address, False)
        assert not recipient.call("known", sender.address, False)
        assert not sender.call("known", node.address, False)
        print("Fresh profiles online. Announcing all three destinations.", flush=True)
        for client in (node, sender, recipient):
            assert client.call("announce")
        check.wait_for("signed announces", lambda: (
            sender.call("known", node.address) and sender.call("known", recipient.address)
            and recipient.call("known", sender.address)), 60 if options.fast_discovery else options.discovery_limit)
        recipient_address = recipient.address
        recipient.stop()
        assert recipient.proc.poll() == 0
        print("PASS destinations learned on the wire. Recipient process exited.",
              round(time.monotonic() - begin, 2), "s", flush=True)
        body = "Private synthetic note \u2603\nOffline deposit"
        if options.drop_first_proof:
            bus.arm()
        started = time.monotonic()
        result = sender.call("deposit", recipient_address, node.address, body, 180)
        print("Deposit status", result["status"], "after", round(time.monotonic()-started, 2), "s")
        assert result["status"] == "accepted" and result["handed"] and not result["resource"]
        mid, tid = result["mid"], result["tid"]
        check.wait_for("one stored envelope", lambda: node.call("counts") == [1, 1, 0], 15)
        assert node.call("stored", tid, recipient_address)
        sender.stop()
        assert sender.proc.poll() == 0 and node.call("counts") == [1, 1, 0]
        if options.drop_first_proof:
            bus.verify_backup()
            print("PASS lost first proof, identical backup accepted, one deposit packet, one receive.")
        print("PASS one on-disk envelope, no fetch. Sender exited before recipient restart.")
        client = start("recipient")
        assert client.address == recipient_address and client.call("empty")
        assert client.call("known", sender.address, False)
        assert node.call("announce")
        check.wait_for("recipient route", lambda: client.call("known", node.address), 45)

        def fetch(cleanup, served):
            res = client.call("fetch", sender.address, node.address, cleanup)
            print("Fetch", served, res["status"], "verified", res["verified"],
                  "removal attempts", res["cleanup_attempted"])
            assert res == dict(ok=True, status="verified", listed=1, requested=1, verified=1,
                               cleanup_attempted=int(cleanup), more=False)
            assert client.call("verify", mid, sender.address, body)
            assert node.call("counts") == [int(not cleanup), 1, served]

        assert node.call("counts") == [1, 1, 0]
        fetch(False, 1)
        fetch(False, 2)
        print("PASS two explicit checks, exact ID, sender and text, one stored inbox row, node copy retained.")
        if options.remove:
            fetch(True, 3)
            print("PASS a separate cleanup request removed the entry after confirmed save.")
        client.stop()
        client = start("recipient")
        assert client.address == recipient_address and client.call("verify", mid, sender.address, body)
        assert node.call("counts") == ([0, 1, 3] if options.remove else [1, 1, 2])
        client.stop()
        node.stop()
    assert not root.exists()
    assert all(p.read_bytes() == b for p, b in code.items())
    print("PASS restart retained one message, clean exits, disposable profiles removed, source unchanged.")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--fast-discovery", action="store_true",
                      help="Lower the isolated RNS announce cost only. Deposit remains at 16.")
    args.add_argument("--discovery-limit", type=int, default=840,
                      help="Maximum seconds to wait for full-cost discovery.")
    args.add_argument("--remove", action="store_true", help="Request removal on a separate third fetch.")
    args.add_argument("--drop-first-proof", action="store_true",
                      help="Opt the private node into one backup proof and lose its first deposit proof.")
    exercise(args.parse_args())
