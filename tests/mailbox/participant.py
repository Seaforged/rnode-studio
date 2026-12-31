"""Child of exercise.py, isolated loopback LXMF participants."""
from pathlib import Path
import json, os, socket, sys, threading, traceback

HOST = "127.0.0.1"
HERE = Path.cwd().resolve()
LAB = Path(__file__).resolve().parent
if HERE.parent != LAB or not sys.flags.isolated or not sys.flags.dont_write_bytecode or not __debug__:
    raise SystemExit("Use the isolated mailbox exercise launcher.")
channel = sys.stdout
sys.stdout = sys.stderr
last = "startup"

def reply(data):
    print(json.dumps(data, ensure_ascii=True), file=channel, flush=True)

def fatal(cls, exc, tb):
    where = [(Path(t.filename).name, t.lineno) for t in traceback.extract_tb(tb)]
    reply({"fatal": cls.__name__, "where": where})
    os._exit(71)

def audit(event, args):
    if event in ("socket.bind", "socket.connect", "socket.sendto", "socket.sendmsg"):
        sock, address = args[:2]
        if sock.family != socket.AF_INET or address[0] != HOST:
            os._exit(77)
    if event == "socket.getaddrinfo" and args[0] != HOST:
        os._exit(77)
    if event == "open":
        path, mode, flags = args
        if (isinstance(path, (str, bytes)) and os.fsdecode(path) != os.devnull
                and flags & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND)
                and not Path(os.fsdecode(path)).resolve().is_relative_to(HERE)):
            os._exit(78)
    if event in ("os.mkdir", "os.remove", "os.rename"):
        for path in args[:2 if event == "os.rename" else 1]:
            if not Path(os.fsdecode(path)).resolve().is_relative_to(HERE):
                os._exit(79)

sys.excepthook = fatal
sys.addaudithook(audit)
sys.path.insert(0, str(HERE.parent))
from local_delivery import guard_test_process
guard_test_process()
threading.excepthook = lambda e: fatal(e.exc_type, e.exc_value, e.exc_traceback)
import RNS, LXMF
assert (RNS.__version__, LXMF.__version__) == ("1.6.2", "0.9.4")
RNS.Transport.DESTINATION_COST = RNS.Transport.DESTINATION_VALUE = 8.0
role = sys.argv[1]
assert role in ("node", "sender", "recipient")
port = int(sys.argv[2])
D = RNS.Destination
M = LXMF.LXMessage

def signed_announce(dest):
    packet = dest.announce(send=False)
    packet.pack()
    return packet.raw.hex()

def cache(address, announce):
    packet = RNS.Packet(None, bytes.fromhex(announce))
    assert packet.unpack() and packet.packet_type == RNS.Packet.ANNOUNCE
    assert packet.destination_hash == bytes.fromhex(address)
    assert RNS.Identity.validate_announce(packet) is True
    ident = RNS.Identity.recall(packet.destination_hash)
    assert ident is not None
    assert D.hash(ident, "lxmf", "delivery") == packet.destination_hash
    return True

def known(address):
    dest = bytes.fromhex(address)
    return RNS.Identity.recall(dest) is not None and RNS.Transport.has_path(dest)

def halt():
    if role == "recipient":
        return json.loads(messenger.shutdown())["ok"]
    router.exit_handler()
    RNS.Reticulum.exit_handler()
    return True

commands = dict(cache=cache, known=known, stop=halt)
if role == "recipient":
    import messenger
    start = json.loads(messenger.start(str(HERE / "profile"), HOST, port, "Private synthetic recipient"))
    assert start["ok"]
    inbox = messenger._active()
    rns = inbox.rns
    dest = inbox.dest
    router = inbox.router
    def fetch(sender, node, cleanup):
        from mailbox_sync import check_mailbox
        sender, node = map(bytes.fromhex, (sender, node))
        assert RNS.Identity.recall(sender) and known(node.hex()) and inbox._online()
        result = check_mailbox(inbox, recipient=inbox.dest.hash, sender=sender, node=node,
                               approved=lambda: True, cancel=threading.Event(),
                               **({"request_cleanup": True} if cleanup else {}))
        return dict(status=result.status, listed=result.listed, requested=result.requested,
                    verified=result.verified, cleanup_attempted=result.cleanup_attempted, rows=len(inbox.rows))
    def verify(mid, sender, body):
        disk = messenger._Inbox(inbox.folder, inbox.name)
        assert not inbox.storage_error and disk.rows == inbox.rows
        assert len(disk.rows) == 1 and disk.seen == [mid]
        row, = disk.rows
        assert row["id"] == mid and row["peer"] == sender and row["text"] == body
        assert not row["outgoing"] and row["state"] == "received"
        return True
    commands.update(fetch=fetch, verify=verify)
else:
    config = HERE / "reticulum"
    config.mkdir(mode=0o700)
    head = "[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n[[Loopback]]\nenabled = yes\n"
    if role == "node":
        assert port == 0
        config_text = f"type = TCPServerInterface\nlisten_ip = {HOST}\nlisten_port = 0\n"
    else:
        assert 0 < port < 65536
        config_text = f"type = TCPClientInterface\ntarget_host = {HOST}\ntarget_port = {port}\n"
    (config / "config").write_text(head + config_text, encoding="ascii")
    rns = RNS.Reticulum(configdir=str(config), loglevel=RNS.LOG_ERROR)
    params = dict(storagepath=str(HERE / "lxmf"), autopeer=False, max_peers=0)
    if role == "node":
        calls = []
        intercepted = threading.Event()
        resume = threading.Event()

        class ObservedRouter(LXMF.LXMRouter):
            interrupt = None

            def message_get_request(self, path, data, request_id, link_id, remote_identity, requested_at):
                want, have = data[:2]
                phase = None
                if have and self.interrupt:
                    phase, tid, recipient = self.interrupt
                    self.interrupt = None
                    assert data == [None, [tid]]
                    assert D.hash(remote_identity, "lxmf", "delivery") == recipient
                    link, = [link for link in dest.links if link.link_id == link_id]
                    # Hold the real request before the handler can unlink the file.
                    # The controller independently reads the recipient's history.
                    intercepted.set()
                    assert resume.wait(12)
                output = None
                if phase != "before":
                    output = super().message_get_request(path, data, request_id, remote_identity, requested_at)
                calls.append((remote_identity is not None,
                              None if want is None else len(want), None if have is None else len(have),
                              len(output) if type(output) is list else -1))
                if phase:
                    # Tear down this identified link and suppress the /get response.
                    link.teardown()
                    return None
                return output
        router = ObservedRouter(**params, propagation_cost=13, propagation_cost_flexibility=0)
        router.enable_propagation()
        dest = router.propagation_destination
        def announce():
            dest.announce(app_data=router.get_propagation_node_app_data())
            return True
        def info():
            assert router.propagation_node and not router.peers and not router.static_peers
            return dict(calls=calls.copy(), stored=len(router.propagation_entries),
                        received=router.client_propagation_messages_received,
                        served=router.client_propagation_messages_served)
        def check_stored(tid, recipient):
            global saved_file
            entry = router.propagation_entries[bytes.fromhex(tid)]
            assert entry[0] == bytes.fromhex(recipient) and entry[6] >= 13
            saved_file = Path(entry[1])
            assert saved_file.resolve().is_relative_to(HERE)
            assert saved_file.is_file() and saved_file.stat().st_size == entry[3]
            return True
        def interrupt(phase, tid, recipient):
            assert phase in ("before", "after") and router.interrupt is None
            intercepted.clear()
            resume.clear()
            router.interrupt = phase, bytes.fromhex(tid), bytes.fromhex(recipient)
            return True
        commands.update(announce=announce, info=info, check_stored=check_stored,
                        interrupt=interrupt, intercepted=lambda: intercepted.wait(35), resume=resume.set,
                        removed=lambda: not saved_file.exists())
    else:
        router = LXMF.LXMRouter(**params)
        dest = router.register_delivery_identity(RNS.Identity(), display_name=None)
        def send(node, recipient, text):
            global message
            assert known(node)
            router.set_outbound_propagation_node(bytes.fromhex(node))
            assert router.get_outbound_propagation_cost() == 13
            ident = RNS.Identity.recall(bytes.fromhex(recipient))
            assert ident is not None
            target = D(ident, D.OUT, D.SINGLE, "lxmf", "delivery")
            assert target.hash.hex() == recipient
            message = M(target, dest, text, desired_method=M.PROPAGATED)
            router.handle_outbound(message)
            assert message.method == M.PROPAGATED and message.signature_validated and message.signature
            return message.hash.hex()
        def sent():
            assert message.state not in (M.FAILED, M.REJECTED, M.CANCELLED)
            if message.state != M.SENT or message in router.pending_outbound: return None
            assert message.propagation_stamp_valid and message.propagation_stamp_value >= 13
            return dict(tid=message.transient_id.hex(), resource=message.representation == M.RESOURCE)
        commands.update(send=send, sent=sent)

assert not rns.is_shared_instance and not rns.is_connected_to_shared_instance
iface, = RNS.Transport.interfaces
if role == "node":
    host, port = iface.server.server_address
    assert host == HOST and port
else:
    assert iface.target_ip == HOST and iface.target_port == port
    commands.update(signed=lambda: signed_announce(dest), online=lambda: bool(iface.online))
reply(dict(address=dest.hash.hex(), port=port))
for line in sys.stdin.buffer:
    last, *args = json.loads(line)
    reply(commands[last](*args))
    if last == "stop": break
