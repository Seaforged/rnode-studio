"""One private loopback role. Run submit/exercise.py instead of this file."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import traceback
from types import SimpleNamespace

HOST = "127.0.0.1"
HERE = Path.cwd().resolve()
LAB = Path(__file__).resolve().parent
if HERE.parent != LAB or not sys.flags.isolated or not sys.flags.dont_write_bytecode or not __debug__:
    raise SystemExit("Use the isolated mailbox submission launcher.")
channel = sys.stdout
sys.stdout = sys.stderr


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
sys.path.insert(0, str(LAB))
from local_delivery import guard_test_process
guard_test_process()
threading.excepthook = lambda e: fatal(e.exc_type, e.exc_value, e.exc_traceback)
import RNS
import LXMF
assert (RNS.__version__, LXMF.__version__) == ("1.6.2", "0.9.4")
role, port, fast = sys.argv[1:]
port = int(port)
assert role in ("node", "sender", "recipient") and 0 < port < 65536
if fast == "yes":
    # Optional discovery-only acceleration, never changes a deposit's stamp.
    RNS.Transport.DESTINATION_COST = RNS.Transport.DESTINATION_VALUE = 8.0

if role == "node":
    config = HERE / "reticulum"
    config.mkdir(mode=0o700)
    (config / "config").write_text(
        "[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n"
        "[[Bus]]\nenabled = yes\ntype = TCPClientInterface\n"
        f"target_host = {HOST}\ntarget_port = {port}\n", encoding="ascii")
    rns = RNS.Reticulum(configdir=str(config), loglevel=RNS.LOG_ERROR, logdest=lambda _: None)
    router = LXMF.LXMRouter(storagepath=str(HERE / "lxmf"), autopeer=False, max_peers=0,
                            propagation_cost=16, propagation_cost_flexibility=0)
    if os.environ.get("SF_LAB_BACKUP_PROOF") == "1":
        from mailbox_proof import enable_backup_proof
        enable_backup_proof(router)
    router.enable_propagation()
    dest = router.propagation_destination

    def announce():
        dest.announce(app_data=router.get_propagation_node_app_data())
        return True

    def counts():
        assert router.propagation_node and not router.peers and not router.static_peers
        return [len(router.propagation_entries), router.client_propagation_messages_received,
                router.client_propagation_messages_served]

    def stored(tid, recipient):
        entry = router.propagation_entries[bytes.fromhex(tid)]
        assert entry[0] == bytes.fromhex(recipient) and entry[6] >= 16
        path = Path(entry[1])
        assert path.resolve().is_relative_to(HERE) and path.stat().st_size == entry[3]
        return True

    def stop():
        router.exit_handler()
        RNS.Reticulum.exit_handler()
        return True

    commands = dict(counts=counts, stored=stored)
else:
    import messenger
    assert json.loads(messenger.start(str(HERE / "profile"), HOST, port, "Synthetic " + role))["ok"]
    inbox = messenger._active()
    rns, dest, router = inbox.rns, inbox.dest, inbox.router

    def announce():
        return json.loads(messenger.announce())["ok"]

    def known(address, need_path=True):
        raw = bytes.fromhex(address)
        return RNS.Identity.recall(raw, _no_use=True) is not None and (
            not need_path or RNS.Transport.has_path(raw))

    def stop():
        result = json.loads(messenger.shutdown())
        return result["ok"] and result.get("cleanup") != "failed"

    commands = dict(known=known)
    if role == "sender":
        import mailbox_submit

        def deposit(recipient, node, text, seconds):
            ids = dict(sender=dest.hash, recipient=bytes.fromhex(recipient), node=bytes.fromhex(node))
            grant = mailbox_submit.approve(**ids, text=text, foreground=SimpleNamespace(allowed=lambda: True),
                                           seconds=seconds)
            assert grant is not None
            result = mailbox_submit.submit(grant, text=text, **ids)
            assert not router.pending_outbound and not router.pending_deferred_stamps
            assert not router.direct_links and router.outbound_propagation_node is None
            assert not inbox.rows
            return dict(status=result.status, handed=result.handed_over, resource=result.resource,
                        mid=result.message_id.hex(), tid=result.transient_id.hex())

        commands.update(deposit=deposit)
    else:
        import mailbox_api

        def fetch(sender, node, cleanup):
            raw = mailbox_api.check(dest.hash.hex(), sender, node, cleanup=cleanup,
                                    foreground=SimpleNamespace(allowed=lambda: True))
            return json.loads(raw)

        def verify(mid, sender, body):
            disk = messenger._Inbox(inbox.folder, inbox.name)
            assert not inbox.storage_error and disk.rows == inbox.rows
            assert len(disk.rows) == 1 and disk.seen == [mid]
            row, = disk.rows
            assert row["id"] == mid and row["peer"] == sender and row["text"] == body
            assert not row["outgoing"] and row["state"] == "received"
            return True

        commands.update(fetch=fetch, verify=verify, empty=lambda: not inbox.rows)

assert not rns.is_shared_instance and not rns.is_connected_to_shared_instance
iface, = RNS.Transport.interfaces
assert iface.target_ip == HOST and iface.target_port == port
commands.update(announce=announce, online=lambda: bool(iface.online), stop=stop)
reply(dict(address=dest.hash.hex()))
for line in sys.stdin.buffer:
    cmd, *args = json.loads(line)
    reply(commands[cmd](*args))
    if cmd == "stop":
        break
