"""Internal subprocess for check.py. All control traffic stays on private pipes."""
import json
from pathlib import Path
import socket
import sys
import threading

HOST = "127.0.0.1"


def local_sockets(event, args):
    if event in ("socket.bind", "socket.connect", "socket.sendto"):
        sock, target = args[:2]
        if sock.family in (socket.AF_INET, socket.AF_INET6) and target[0] != HOST:
            raise RuntimeError("External addresses disabled")


def known(address):
    dest = bytes.fromhex(address)
    return bool(RNS.Identity.recall(dest) is not None and RNS.Transport.has_path(dest))


def reference():
    """Standalone upstream LXMF peer plus a separate link destination withholding proofs."""
    assert "messenger" not in sys.modules
    profile = Path.cwd() / "reticulum"
    profile.mkdir(mode=0o700)
    (profile / "config").write_text(
        "[reticulum]\nshare_instance = no\nenable_transport = no\n"
        "[interfaces]\n[[Loopback]]\ntype = TCPServerInterface\nenabled = yes\n"
        f"listen_ip = {HOST}\nlisten_port = 0\n", encoding="ascii")
    rns = RNS.Reticulum(configdir=str(profile), loglevel=RNS.LOG_ERROR)
    server, = RNS.Transport.interfaces
    host, port = server.server.server_address
    assert host == HOST and port and not rns.is_shared_instance and not rns.is_connected_to_shared_instance
    router = LXMF.LXMRouter(storagepath=str(Path.cwd() / "lxmf"), autopeer=False, enforce_stamps=True)
    local = router.register_delivery_identity(RNS.Identity(), display_name="Reference", stamp_cost=8)
    sink = RNS.Destination(RNS.Identity(), RNS.Destination.IN, RNS.Destination.SINGLE, "lxmf", "delivery")
    inbox, withheld, sent = [], [], {}
    lock = threading.Lock()
    M = LXMF.LXMessage

    def record(message):
        return dict(id=message.hash.hex(), source=message.source_hash.hex(),
                    dest=message.destination_hash.hex(), signed=bool(message.signature_validated),
                    text=message.content.decode("utf8"))

    def receive(message):
        with lock:
            inbox.append(dict(record(message), direct=message.method == M.DIRECT,
                              ticket=bool(message.stamp_checked and message.stamp_valid
                                          and message.stamp_value == M.COST_TICKET)))

    def without_proof(data, packet):
        with lock:
            withheld.append(dict(record(M.unpack_from_bytes(data)), link=packet.destination_type == RNS.Destination.LINK))

    router.register_delivery_callback(receive)
    sink.set_proof_strategy(RNS.Destination.PROVE_NONE)
    sink.set_link_established_callback(lambda link: link.set_packet_callback(without_proof))

    def announce():
        router.announce(local.hash)
        sink.announce()
        return True

    def send(address, text, direct=True):
        key = RNS.Identity.recall(bytes.fromhex(address))
        dest = RNS.Destination(key, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        assert dest.hash.hex() == address
        method = M.DIRECT if direct else M.OPPORTUNISTIC
        msg = M(dest, local, text, desired_method=method, include_ticket=not sent)
        router.handle_outbound(msg)
        sent[msg.hash.hex()] = msg
        return dict(id=msg.hash.hex(), direct=msg.method == M.DIRECT, resource=msg.representation == M.RESOURCE)

    def status():
        with lock:
            return dict(inbox=inbox.copy(), withheld=withheld.copy(),
                        proved=[key for key, msg in sent.items() if msg.state == M.DELIVERED])

    def stop():
        router.exit_handler()
        RNS.Reticulum.exit_handler()
        return True

    return dict(port=port, address=local.hash.hex(), sink=sink.hash.hex()), dict(
        known=known, announce=announce, send=send, status=status, stop=stop)


def client(port):
    import messenger
    profile = Path.cwd() / "profile"
    info = json.loads(messenger.start(str(profile), HOST, port, "Test client"))
    assert info["ok"]
    rns = RNS.Reticulum.get_instance()
    assert not rns.is_shared_instance and not rns.is_connected_to_shared_instance
    client_if, = RNS.Transport.interfaces
    assert client_if.target_ip == HOST and client_if.target_port == port

    def api(func):
        return lambda *args: json.loads(func(*args))

    return info, dict(known=known, announce=api(messenger.announce), send=api(messenger.send),
                      status=api(messenger.status), stop=api(messenger.shutdown))


if __name__ == "__main__":
    channel = sys.stdout
    sys.stdout = sys.stderr
    sys.addaudithook(local_sockets)
    import LXMF
    import RNS
    assert (RNS.__version__, LXMF.__version__) == ("1.6.2", "0.9.4")
    # Isolated test processes only. The shipping clients retain network defaults.
    RNS.Transport.DESTINATION_COST = 8.0
    RNS.Transport.DESTINATION_VALUE = 8.0

    def reply(result):
        print(json.dumps(result, ensure_ascii=True), file=channel, flush=True)

    if len(sys.argv) == 1:
        initial, commands = reference()
    else:
        sys.path.insert(0, sys.argv[1])
        initial, commands = client(int(sys.argv[2]))
    reply(initial)
    for line in sys.stdin.buffer:
        command, *args = json.loads(line)
        reply(commands[command](*args))
        if command == "stop":
            break
