"""Two production radio adapters against simulated RNodes. IPv4 loopback only.

Transport 1 uses a fake Android GATT byte bridge with short reads. Transport 2
uses the Wi-Fi adapter with a loopback socket injected instead of a LAN host.
Only DATA frames are exchanged. All command responses are simulated.

Use --default-stamps for the slower first-contact check. Both modes run
the Android Python bootstrap in the child processes on the host.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time

if __name__ == "__main__" and sys.flags.optimize:
    raise SystemExit("radio_delivery.py requires assertions. Run without -O or -OO.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from local_delivery import Peer, deliver, guard_test_process, until

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "android/app/src/main/python"), str(root / "messenger")]
IS_PEER = __name__ == "__main__" and len(sys.argv) == 6 and sys.argv[3] == "--peer"
if IS_PEER:
    # Set the platform before the first import of RNS in each peer.
    os.environ["ANDROID_ROOT"] = "/system"
    import android_runtime
    android_runtime.engine()
import radio_runtime as r


class Fragmented:
    def __init__(self, sock):
        self.sock = sock

    def read(self, n):
        return self.sock.recv(min(n, 7))

    def available(self):
        import select
        return int(bool(select.select([self.sock], [], [], 0)[0])) * 7

    def isOpen(self):
        return self.sock.fileno() >= 0

    def write(self, data):
        self.sock.sendall(bytes(data))

    def close(self):
        self.sock.close()


def child(folder, port, mode, policy):
    guard_test_process()
    assert r.RNS.vendor.platformutils.is_android()
    assert r.RNS.Stamps.job_android is r.RNS.Stamps.job_simple
    assert mode in ("ble", "wifi") and policy in ("fast", "default")
    if policy == "fast":
        r.CONFIG += b"\n[stamps]\ndestination_cost = 8\ndestination_value = 8\n"
    sock = socket.create_connection(("127.0.0.1", int(port)), timeout=5)
    output = sys.stdout
    output.reconfigure(encoding="utf-8")
    sys.stdout = sys.stderr
    if mode == "wifi":
        r.Wifi.__init__ = lambda self, host: setattr(self, "sock", sock)
        transport = "192.168.10.1"  # dummy value, socket already injected
    else:
        transport = Fragmented(sock)
    def emit(value):
        print("RESULT " + value, file=output, flush=True)
    emit(r.start_radio(folder, mode, transport, 915000000, 125000, 7, 5, 13, True))
    for line in sys.stdin:
        cmd, *args = json.loads(line)
        if cmd == "progress":
            dest = bytes.fromhex(args[0])
            local = r.messenger._active().dest
            progress = json.loads(r.status())
            assert progress["ok"] and progress["stamp"] not in ("failed", "unsaved")
            emit(json.dumps(dict(online=r._radio.online, ready=progress["stamp"] == "ready",
                                 value=local.target_value, tx=progress["tx_bytes"], rx=progress["rx_bytes"],
                                 accepted=r._radio.rxb, writes=progress["announce_writes"],
                                 learned=r.RNS.Identity.recall(dest) is not None and r.RNS.Transport.has_path(dest))))
            continue
        if cmd == "shutdown":
            connected = r._radio.online
            result = r.shutdown()
            assert json.loads(result)["standby_confirmed"] is connected
            emit(result)
            break
        emit(getattr(r, cmd)(*args))


def check_paths(peers, policy):
    start = time.monotonic()
    previous = [None, None]

    def sample():
        current = []
        for i, peer in enumerate(peers):
            state = peer.run("progress", peers[1-i].address)
            assert state["online"]
            assert state["value"] == (25 if policy == "default" else 8)
            if state != previous[i]:
                # Local counters describe the interface write, never RF delivery.
                print(f'{time.monotonic()-start:.2f}s {("ble","wifi")[i]} '
                      f'stamp_ready={state["ready"]} adapter_tx_bytes={state["tx"]} '
                      f'adapter_rx_bytes={state["rx"]} accepted_bytes={state["accepted"]} '
                      f'peer_path={state["learned"]}', flush=True)
                previous[i] = state
            current.append(state)
        return current

    def prepared():
        states = sample()
        assert all(not s["learned"] and s["writes"] == 0 and s["tx"] == 0 for s in states)
        return all(s["ready"] for s in states)
    until(prepared, 720 if policy == "default" else 60)
    for peer in peers:
        assert peer.run("announce")["ok"]
    until(lambda: all(s["ready"] and s["tx"] > 0 and s["writes"] == 1 and s["learned"]
                      for s in sample()), 60)
    # One direct announcement in each direction, no losses or extra packets.
    # RNS owns the accepted-byte count and updates it just after path discovery.
    def accounted():
        states = sample()
        return all(s["rx"] == s["accepted"] == states[1-i]["tx"] for i, s in enumerate(states))
    until(accounted, 3)


def test_pair(policy="fast"):
    commands = [[], []]
    boards = [None, None]
    errors = []
    finished = [threading.Event(), threading.Event()]
    def serve(i, drop=None):
        try:
            conn, _ = listener.accept()
            settings = {}
            if i == 1:
                conn.settimeout(6.5)
            boards[i] = conn
            decoder = r.Decoder()
            while data := conn.recv(4096):
                for kind, message in decoder.feed(data):
                    if kind == r.DATA:
                        if boards[1-i] and not finished[1-i].is_set():
                            try:
                                boards[1-i].sendall(r.frame(0, message))
                            except OSError:
                                pass
                    else:
                        commands[i].append((kind, message))
                        if kind == r.LEAVE:
                            return
                        reply = {8: b"\x46", 0x47: b"\x3f", 0x50: b"\x01\x56"}.get(kind, message)
                        if kind == r.STATE and message == b"\xff":
                            reply = b"\x00"
                        if kind in range(1, 6):
                            if message == (bytes(4) if kind in (1, 2) else b"\xff"):
                                reply = settings[kind]
                            else:
                                settings[kind] = message
                        conn.sendall(r.frame(kind, reply))
                        if drop is not None and len(commands[i]) == 15:
                            assert drop.wait(10)
                            conn.close()
                            return
        except Exception as exc:
            errors.append(type(exc).__name__)
        finally:
            finished[i].set()
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener, ExitStack() as sockets:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        port = listener.getsockname()[1]
        peers = []
        with ExitStack() as clients:
            for i, mode in enumerate(("ble", "wifi")):
                threading.Thread(target=serve, args=(i,), daemon=True).start()
                peer = Peer(Path(tmp) / mode, port, __file__, ["--peer", mode, policy])
                peers.append(peer)
                clients.callback(peer.stop)
                sockets.callback(boards[i].close)
                assert peer.initial["connected"]
                assert commands[i][10:15] == [(1, bytes(4)), (2, bytes(4)), (3, b"\xff"),
                                              (4, b"\xff"), (5, b"\xff")]
            print("PASS both simulated KISS configurations", flush=True)
            a, b = peers
            time.sleep(8)
            assert all(c.count((r.DETECT, b"\x73")) >= 3 for c in commands)
            print("PASS BLE and Wi-Fi local liveness checks", flush=True)
            check_paths(peers, policy)
            print("PASS synthetic radio paths", flush=True)
            # Only the first short DATA has the V4 signal-report prefix.
            # Both must stay in RX totals but never count as accepted.
            for i, peer in enumerate(peers):
                baseline = peer.run("status")
                signal = r.frame(r.STAT_RSSI, b"\xc0") + r.frame(r.STAT_SNR, b"\xdb")
                boards[i].sendall(signal + r.frame(r.DATA, b"\xc0\xdb"*9)*2)
                until(lambda: peer.run("status")["short_frames"] == 2, 5)
                snapshot = peer.run("status")
                assert snapshot["rx_lengths"][-2:] == [18, 18]
                assert snapshot["short_bytes"] == 36
                assert snapshot["short_with_signal"] == 1
                assert snapshot["rx_with_signal"] == baseline["rx_with_signal"] + 1
                assert snapshot["rx_bytes"] == baseline["rx_bytes"] + 36
                assert snapshot["rx_filtered"] == baseline["rx_filtered"] + 36
                assert snapshot["rx_accepted"] == baseline["rx_accepted"]
                assert snapshot["rx_unclassified"] == 0
            print("PASS both adapters separated 36 filtered bytes from accepted traffic", flush=True)
            deliver(a, b, "BLE \u2192 Wi-Fi")
            deliver(b, a, "Wi-Fi \u2192 BLE")
            deliver(a, b, "\U0001f30a" * 512)
            deliver(b, a, "\U0001f6f0" * 512)
            print("PASS two-way direct and 2,048-byte resource messages through simulated radios", flush=True)
        for i in range(2):
            assert finished[i].wait(3)
            assert commands[i][-2:] == [(r.STATE, b"\x00"), (r.LEAVE, b"\xff")], commands[i]
        assert not errors, errors
        print("PASS both standby and leave requests", flush=True)

        # Reuse only the synthetic Wi-Fi profile. Force a socket loss, then
        # reconnect through a new process as required by the RNS singleton.
        for drop in (threading.Event(), None):
            finished[1].clear()
            commands[1].clear()
            threading.Thread(target=serve, args=(1,drop), daemon=True).start()
            peer = Peer(Path(tmp) / "wifi", port, __file__, ["--peer", "wifi", policy])
            try:
                assert peer.initial["connected"] and peer.address == b.address
                assert any(row["text"] == "BLE \u2192 Wi-Fi" for row in peer.initial["messages"])
                if drop is not None:
                    drop.set()
                    until(lambda: not peer.run("status")["connected"], 5)
                    assert not peer.run("announce")["ok"]
                    assert not peer.run("send", a.address, "never submit")["ok"]
                assert peer.run("status")["tx_bytes"] == 0
            finally:
                peer.stop()
                boards[1].close()
            assert finished[1].wait(3) and not errors, errors
        assert commands[1][-2:] == [(r.STATE, b"\x00"), (r.LEAVE, b"\xff")]
        print("PASS Wi-Fi loss, offline refusal, profile reopen and confirmed standby", flush=True)


if __name__ == "__main__":
    if IS_PEER:
        child(sys.argv[1], sys.argv[2], sys.argv[4], sys.argv[5])
    elif sys.argv[1:] == ["--default-stamps"]:
        test_pair("default")
    elif len(sys.argv) == 1:
        test_pair()
    else:
        raise SystemExit("usage: radio_delivery.py [--default-stamps]")
