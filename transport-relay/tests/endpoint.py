"""Test-only endpoint for test_relay.py. Upstream RNS 1.6.2 and LXMF 0.9.4 in their own process, a disposable
identity and exactly one interface: a TCP client to the relay under test on 127.0.0.1. Production stamp costs and
checks, and Messenger's own LXMF router class. It never imports the relay, binds no socket and can connect nowhere
else. Commands arrive as JSON lines on
stdin; each answer leaves as one JSON line on the original stdout.

    python -IB endpoint.py FOLDER PORT"""
import json
from pathlib import Path
import socket
import sys
import threading

HOST = "127.0.0.1"
FOLDER, PORT = Path(sys.argv[1]), int(sys.argv[2])


def only_the_relay(event, args):
    if event == "socket.bind":
        raise RuntimeError("The endpoint binds nothing.")
    if event in ("socket.connect", "socket.sendto"):
        sock, target = args[:2]
        if sock.family in (socket.AF_INET, socket.AF_INET6) and tuple(target[:2]) != (HOST, PORT):
            raise RuntimeError("The endpoint connects to the relay only.")


def main(channel):
    source = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(source / "tests"), str(source / "messenger")]
    from local_delivery import guard_test_process  # the shared worker guard of the repository's process tests
    import messenger  # standard library only at import; opens nothing
    del sys.path[:2]
    guard_test_process()
    import LXMF
    import RNS
    assert (RNS.__version__, LXMF.__version__) == ("1.6.2", "0.9.4")
    profile = FOLDER / "reticulum"
    profile.mkdir(parents=True)
    (profile / "config").write_text("[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n"
                                    "[[Relay]]\ntype = TCPClientInterface\nenabled = yes\n"
                                    f"target_host = {HOST}\ntarget_port = {PORT}\n", encoding="ascii")
    rns = RNS.Reticulum(configdir=str(profile), loglevel=RNS.LOG_ERROR)
    face, = RNS.Transport.interfaces
    # Messenger's router keeps a new direct link while RNS 1.6.2 stamps its request. Upstream LXMF 0.9.4 would expire
    # it at once, which fails direct delivery wherever the stamp takes longer than one job pass, as here on Windows.
    router = messenger._router_class(LXMF, RNS)(storagepath=str(FOLDER / "lxmf"), autopeer=False)
    local = router.register_delivery_identity(RNS.Identity())
    M, inbox, sent, lock = LXMF.LXMessage, [], {}, threading.Lock()

    def receive(message):
        with lock:
            inbox.append(dict(source=message.source_hash.hex(), text=message.content.decode("utf-8"),
                              signed=bool(message.signature_validated), direct=message.method == M.DIRECT))

    router.register_delivery_callback(receive)

    def path(address):
        dest = bytes.fromhex(address)
        known = RNS.Transport.has_path(dest) and RNS.Identity.recall(dest) is not None
        return dict(known=known, hops=RNS.Transport.hops_to(dest) if known else None,
                    via=RNS.Transport.next_hop(dest).hex() if known else None)

    def send(address, text):
        dest = RNS.Destination(RNS.Identity.recall(bytes.fromhex(address)), RNS.Destination.OUT,
                               RNS.Destination.SINGLE, "lxmf", "delivery")
        assert dest.hash.hex() == address
        message = M(dest, local, text, desired_method=M.DIRECT)
        router.handle_outbound(message)
        assert message.method == M.DIRECT and message.signature_validated and message.signature
        sent[message.hash.hex()] = message
        return message.hash.hex()

    def status():
        with lock:
            return dict(inbox=inbox.copy(), online=bool(face.online),
                        delivered=[key for key, message in sent.items() if message.state == M.DELIVERED],
                        failed=[key for key, message in sent.items() if message.state == M.FAILED],
                        attempts={key: message.delivery_attempts for key, message in sent.items()})

    def stop():
        router.exit_handler()
        RNS.Reticulum.exit_handler()
        return True

    commands = dict(announce=lambda: router.announce(local.hash) or True, path=path, send=send, status=status,
                    stop=stop)
    reply = lambda value: print(json.dumps(value, ensure_ascii=True), file=channel, flush=True)
    reply(dict(address=local.hash.hex(), identity=local.identity.hash.hex(), interfaces=len(RNS.Transport.interfaces),
               kind=type(face).__name__, target=[face.target_ip, face.target_port],
               standalone=rns.is_standalone_instance and not rns.is_connected_to_shared_instance,
               transport=RNS.Reticulum.transport_enabled()))
    for line in sys.stdin:
        command, *args = json.loads(line)
        reply(commands[command](*args))
        if command == "stop":
            break


if __name__ == "__main__":
    sys.addaudithook(only_the_relay)
    output, sys.stdout = sys.stdout, sys.stderr  # Reticulum's exit handler redirects stdout
    main(output)
