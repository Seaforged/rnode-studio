"""A PC-side LXMF test participant for the host Transport relay: one disposable profile, one TCP client to the relay
on 127.0.0.1, one finite foreground session.

    python -IB transport-relay/radio-client/radio_client.py create PROFILE
    python -IB transport-relay/radio-client/radio_client.py run PROFILE PORT MINUTES

PROFILE is an absolute path. create makes a new, empty participant profile there and refuses any path that exists.
run opens that profile with Messenger's own engine (messenger/messenger.py of this source tree), connects to the relay
at 127.0.0.1 PORT and stays in the foreground for MINUTES (1 to 1440), until stop, the end of input or Ctrl+C. It
runs no Transport, shares no instance, binds no listener and opens no radio. It sends only what a command asks for.

Commands arrive as lines on standard input. Every answer is one JSON line on standard output:

    address              this participant's public LXMF address, to compare with the other side
    announce             announce that address once
    path PEER            what is known about PEER now: no traffic
    request PEER         ask the network for a path to PEER once
    refresh PEER         drop the cached path to PEER, wait for it to go, then ask for a new one once
    discover on          start listing LXMF addresses whose announces arrive: sends nothing
    discover off         stop listing and forget the list
    peers                the addresses heard in the last ten minutes and the last refresh: no traffic
    send PEER TEXT       submit TEXT (up to 160 UTF-8 bytes) to PEER as one direct message
    messages             every saved message: exact ID, peer, text and state
    status               counts only
    stop                 end the session

See README.md beside this file. Needs Python 3.9 or later, rns 1.6.2 and lxmf 0.9.4. MIT."""
import json
import os
from pathlib import Path
import queue
import re
import signal
import socket
import stat
import sys
import threading
import time

COMMANDS = {"create": 1, "run": 3}  # and how many arguments each takes
MARKER = b'{"kind": "rnode-transport-radio-client", "version": 1}\n'
HOST = "127.0.0.1"
SESSION = (1, 1440)  # minutes a session may last
NAME = "Transport test client"  # public: part of every announce
# One LXMF link packet. A longer text travels as a resource, whose completion is not the recipient's packet proof.
TEXT_LIMIT = 160
DISCOVERY = ("discovery_enabled", "discovery_ttl_seconds", "nearby_peers", "peer_lookup")  # as the engine names them
STATES = {"delivered": "confirmed", "queued": "unconfirmed", "unconfirmed": "unconfirmed", "failed": "failed",
          "received": "received"}  # Messenger's saved states, as this participant names them


class Refused(Exception):
    """Why nothing was done. The text repeats no address, key or message."""


def _profile(text):
    path = Path(text)
    if not path.is_absolute() or ".." in path.parts:
        raise Refused("Give the profile as an absolute path without '..'.")
    return path


def _number(text, low, high, what):
    if not re.fullmatch(r"[0-9]{1,5}", text) or not low <= int(text) <= high:
        raise Refused(f"Give {what} as a whole number from {low} to {high}.")
    return int(text)


def _checked(profile):
    """Refused unless profile is a participant profile that create made. Opens nothing else."""
    try:
        mode = profile.lstat()
        marker = profile / "radio-client.json"
        if (not stat.S_ISDIR(mode.st_mode) or not stat.S_ISREG(marker.lstat().st_mode)
                or marker.read_bytes() != MARKER):
            raise OSError
    except OSError:
        raise Refused(f"{profile} is not a participant profile. Check the path. Make one with: create PROFILE") from None
    if os.name != "nt" and (mode.st_uid != os.getuid() or mode.st_mode & 0o077):
        raise Refused(f"{profile} must belong to you with mode 0700. Run: chmod 700 on it.")


def create(profile):
    if os.path.lexists(profile):
        raise Refused(f"{profile} already exists. create never reuses a path: choose a new one.")
    if not profile.parent.is_dir():
        raise Refused(f"{profile.parent} does not exist.")
    os.mkdir(profile, 0o700)
    (profile / "radio-client.json").write_bytes(MARKER)
    print(f"Created a participant profile at {profile}\nIts identity is made at the first run. Use it for tests "
          "only, and keep it private.")
    return 0


def only_the_relay(port):
    """The audit hook of a running participant: it binds nothing and connects only to the relay's address."""
    def hook(event, args):
        if event == "socket.bind":
            raise RuntimeError("The participant binds nothing.")
        if event in ("socket.connect", "socket.sendto"):
            sock, target = args[:2]
            if sock.family in (socket.AF_INET, socket.AF_INET6) and tuple(target[:2]) != (HOST, port):
                raise RuntimeError("The participant connects to the relay only.")
    return hook


def _engine():
    """Messenger's engine and the pinned libraries, or Refused naming what is missing."""
    try:
        import LXMF
        import RNS
        if (RNS.__version__, LXMF.__version__) != ("1.6.2", "0.9.4"):
            raise ImportError
    except ImportError:
        raise Refused(f"The participant needs rns 1.6.2 and lxmf 0.9.4, as linux/requirements.txt pins them, and this "
                      f"Python ({sys.executable}) does not have them.") from None
    folder = Path(__file__).resolve().parents[2] / "messenger"
    sys.path.insert(0, str(folder))
    try:
        import messenger
    except ImportError:
        raise Refused("The participant needs messenger/messenger.py of the same source tree.") from None
    finally:
        sys.path.remove(str(folder))
    return messenger, RNS


def _difference(messenger, RNS, port):
    """What differs between the running engine and what run promises, as words, or None."""
    rns = RNS.Reticulum.get_instance()
    faces = list(RNS.Transport.interfaces)
    router = messenger._active().router
    if (len(faces) != 1 or type(faces[0]).__name__ != "TCPClientInterface" or faces[0].target_ip != HOST
            or faces[0].target_port != port):
        return "Reticulum did not open exactly one TCP client to the relay."
    if (not rns.is_standalone_instance or rns.is_shared_instance or rns.is_connected_to_shared_instance
            or RNS.Reticulum.transport_enabled()):
        return "Reticulum did not start as a standalone instance without Transport."
    if router.autopeer or router.propagation_node:
        return "The LXMF router is peering or propagating."
    if "serial" in sys.modules:
        return "A serial library was loaded."
    return None


class _Session:
    """The commands of one running participant. Every method returns the answer as a dict."""
    def __init__(self, messenger, RNS):
        self.m, self.R, self.inbox = messenger, RNS, messenger._active()

    def _rows(self):
        with self.m._lock:
            return [dict(row) for row in self.inbox.rows]

    @staticmethod
    def _peer(text):
        if not re.fullmatch(r"[0-9a-fA-F]{32}", text):
            raise Refused("Give the peer as its 32-digit hexadecimal LXMF address.")
        return text.lower()

    def address(self):
        return dict(ok=True, address=self.inbox.dest.hash.hex())

    def announce(self):
        reply = json.loads(self.m.announce())
        if not reply["ok"]:
            return dict(ok=False, error=reply["error"])
        # Reticulum sends the announce once its proof of work is ready, which can take minutes.
        return dict(ok=True, destination_stamp=reply["destination_stamp"])

    def path(self, peer):
        dest = bytes.fromhex(self._peer(peer))
        state = self.inbox._path_state(dest, self.R.Identity.recall(dest, _no_use=True))  # reads the cache only
        known = state == "known"
        return dict(ok=True, peer=dest.hex(), path=state, hops=self.R.Transport.hops_to(dest) if known else None,
                    via=self.R.Transport.next_hop(dest).hex() if known else None)

    def request(self, peer):
        reply = json.loads(self.m.request_path(self._peer(peer)))
        if not reply["ok"]:
            return dict(ok=False, error=reply["error"])
        return dict(ok=True, peer=reply["path_peer"], path=reply["path_state"],
                    requested="path_until_monotonic" in reply)

    def refresh(self, peer):
        # One drop of this peer's cached path and at most one request. Never a message.
        reply = json.loads(self.m.request_peer_path(self._peer(peer), True))
        if not reply["ok"]:
            return dict(ok=False, error=reply["error"])
        return dict(ok=True, peer_lookup=reply["peer_lookup"])

    def discover(self, choice):
        if choice not in ("on", "off"):
            raise Refused("Use: discover on, or discover off.")
        return self._heard(json.loads(self.m.set_discovery(choice == "on")))

    def peers(self):
        return self._heard(json.loads(self.m.status()))

    @staticmethod
    def _heard(reply):
        # The engine's own fields, unchanged. A listed address was heard: it is not trusted, near or reached.
        if not reply["ok"]:
            return dict(ok=False, error=reply["error"])
        return dict(ok=True, **{key: reply[key] for key in DISCOVERY})

    def send(self, peer, text):
        peer = self._peer(peer)
        if len(text.encode("utf-8")) > TEXT_LIMIT:
            raise Refused(f"Limit the text to {TEXT_LIMIT} UTF-8 bytes. Nothing was submitted.")
        before = self._rows()
        reply = json.loads(self.m.send(peer, text))  # never with a retry ID: one new message or none
        new = [row for row in self._rows() if row["outgoing"] and row["id"] not in {r["id"] for r in before}]
        if not new:
            return dict(ok=False, submitted=False, error=reply.get("error", "Nothing was submitted."))
        row, = new
        answer = dict(ok=True, submitted=True, id=row["id"], state=STATES[row["state"]],
                      pending=row["state"] == "queued",
                      # Earlier sends of the same text to the same peer: a deliberate repeat is counted, never hidden.
                      repeat_of=[r["id"] for r in before if r["outgoing"] and r["peer"] == peer and r["text"] == text])
        if reply.get("warning") or not reply.get("ok"):
            answer["warning"] = reply.get("warning") or reply.get("error")
        return answer

    def messages(self):
        return dict(ok=True, messages=[
            dict(id=row["id"], direction="sent" if row["outgoing"] else "received", peer=row["peer"],
                 text=row["text"], state=STATES[row["state"]], pending=row["state"] == "queued",
                 # Messenger saves a received message only after LXMF validated its signature.
                 **({} if row["outgoing"] else {"signature": "valid"}))
            for row in self._rows()])

    def status(self):
        reply = json.loads(self.m.status())
        rows = self._rows()
        sent = [STATES[row["state"]] for row in rows if row["outgoing"]]
        answer = dict(ok=reply["ok"], connected=self.inbox._online(),
                      sent={state: sent.count(state) for state in ("confirmed", "unconfirmed", "failed")},
                      pending=sum(row["state"] == "queued" for row in rows),
                      received=sum(not row["outgoing"] for row in rows))
        for key in ("destination_stamp", "pending_verification", "expired_unverified", "history", "error"):
            if key in reply:
                answer[key] = reply[key]
        if reply["ok"]:
            lookup = reply["peer_lookup"]
            answer["discovery"] = dict(enabled=reply["discovery_enabled"], peers=len(reply["nearby_peers"]),
                                       lookup=lookup and lookup["status"])
        return answer


def _answer(session, line):
    """The answer to one command line. Never raises and never repeats what the line held."""
    try:
        words = line.decode("utf-8").strip().split(None, 2)
        name = words[0].lower() if words else ""
        if name in ("address", "announce", "messages", "status", "peers") and len(words) == 1:
            return getattr(session, name)()
        if name in ("path", "request", "refresh", "discover") and len(words) == 2:
            return getattr(session, name)(words[1])
        if name == "send" and len(words) == 3:
            return session.send(words[1], words[2])
        return dict(ok=False, error="Unknown command. Use: address, announce, path PEER, request PEER, "
                                    "refresh PEER, discover on, discover off, peers, send PEER TEXT, messages, "
                                    "status or stop.")
    except UnicodeDecodeError:
        return dict(ok=False, error="Commands must be UTF-8 text.")
    except Refused as refusal:
        return dict(ok=False, error=str(refusal))
    except Exception as error:
        return dict(ok=False, error=f"The command failed ({type(error).__name__}).")


def run(profile, port, minutes):
    _checked(profile)
    port = _number(port, 1024, 65535, "the relay's port")
    minutes = _number(minutes, *SESSION, "the session length in minutes")
    messenger, RNS = _engine()
    output, sys.stdout = sys.stdout, sys.stderr  # Reticulum's exit handler redirects stdout
    say = lambda **answer: print(json.dumps(answer, ensure_ascii=True), file=output, flush=True)
    sys.addaudithook(only_the_relay(port))
    started = json.loads(messenger.start(str(profile), HOST, port, NAME))
    if not started["ok"]:
        sys.stdout = output
        raise Refused(started["error"])
    lines = queue.Queue()

    def read():
        for line in sys.stdin.buffer:
            lines.put(line)
        lines.put(None)

    code, reason = 0, None
    try:
        problem = _difference(messenger, RNS, port)
        if problem:
            code, reason = 1, f"not started: {problem}"
        stopping = []
        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), lambda *_: stopping.append(True))
        ends = time.time() + minutes * 60
        deadline = time.monotonic() + minutes * 60  # either clock ends the session
        session = _Session(messenger, RNS)
        if not reason:
            threading.Thread(target=read, daemon=True).start()
            say(event="ready", interface=f"TCPClientInterface {HOST}:{port}", interfaces=1, transport=False,
                shared_instance=False, autopeer=False, connected=session.inbox._online(), text_limit=TEXT_LIMIT,
                ends=time.strftime("%Y-%m-%d %H:%M", time.localtime(ends)))
        while not reason:
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                line = b""
            if stopping:
                reason = "Ctrl+C"
            elif time.monotonic() >= deadline or time.time() >= ends:
                reason = "session ended"
            elif line is None:
                reason = "end of input"
            elif line.strip().lower() == b"stop":
                reason = "stop command"
            elif line.strip():
                say(**_answer(session, line))
    finally:
        stopped = json.loads(messenger.shutdown())  # ends LXMF and Reticulum and closes the interface
        with messenger._lock:
            open_ids = [row["id"] for row in messenger._session.rows
                        if row["outgoing"] and row["state"] in ("queued", "unconfirmed")]
        # A message still pending now is saved as unconfirmed. It is never sent again by itself.
        say(event="stopped", ok=stopped["ok"], reason=reason or "error", unconfirmed=open_ids,
            **({} if stopped["ok"] else {"error": stopped["error"]}))
    os._exit(code if stopped["ok"] else 1)  # as Reticulum exits: no thread of the participant outlives this


def main(argv):
    if not argv or argv[0] not in COMMANDS or len(argv) != 1 + COMMANDS[argv[0]]:
        print(__doc__)
        return 2
    if sys.version_info < (3, 9):
        print(f"The participant needs Python 3.9 or later. This is Python {sys.version.split()[0]}.")
        return 2
    try:
        return globals()[argv[0]](_profile(argv[1]), *argv[2:])
    except Refused as refusal:
        print(f"Refused: {refusal}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
