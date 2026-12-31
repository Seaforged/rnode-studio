"""A separate, opt-in Reticulum Transport relay: one private profile, one reviewed interface, one finite session.

    python -IB transport-relay/transport_relay.py create PROFILE
    python -IB transport-relay/transport_relay.py check PROFILE MINUTES
    python -IB transport-relay/transport_relay.py start PROFILE MINUTES
    python -IB transport-relay/transport_relay.py status PROFILE
    python -IB transport-relay/transport_relay.py stop PROFILE

relay.sh (Linux) and relay.bat (Windows) beside this file run the same commands. PROFILE is an absolute path. create
makes a new profile with its own Transport identity there and refuses any path that exists. check reviews the
profile's interface.config and the session length and opens nothing. start reviews the same, asks, and runs Transport
in the foreground for MINUTES (1 to 1440) or until Ctrl+C or stop. It accepts one guarded USB RNode, one TCP server
on 127.0.0.1, or one of each. RNode start needs pyserial 3.5. Needs Python 3.9 or later and rns 1.6.2. See README.md
beside this file. MIT."""
import io
import hashlib
import json
import multiprocessing
from contextlib import ExitStack
import os
from pathlib import Path
import re
import signal
import socket
import stat
import sys
import tempfile
import time
import math

# Isolated Python intentionally omits the script directory from sys.path.
# Only this committed sibling directory supplies the service modules.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from topology_status import fresh, snapshot as topology_snapshot

try:
    import RNS
    from RNS.vendor import configobj
except ImportError as error:  # main() says what is missing before any command runs
    MISSING = error
else:
    MISSING = None

COMMANDS = {"create": 1, "check": 2, "start": 2, "status": 1, "stop": 1}  # and how many arguments each takes
MARKER = b'{"kind": "rnode-transport-relay", "version": 1}\n'
LIMIT = 16 * 1024  # bytes of interface.config
SESSION = (1, 1440)  # minutes a session may last
STOP_WAIT = 30  # seconds stop waits for a running relay to finish
HOST = "127.0.0.1"
IDENTITY = ("reticulum", "storage", "transport_identity")  # where Reticulum itself keeps a Transport identity
NAME = r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,46}[A-Za-z0-9._-])?"  # as linux/usb_profile.py names an interface
TEMPLATE = b"""# The one interface of this Transport relay. Read README.md beside transport_relay.py first.
# This version accepts only a TCP server on 127.0.0.1: programs on this computer can connect, other computers
# cannot. Replace the port with a free one from 1024 to 65535 and give every program that should use the relay a
# TCPClientInterface to the same address and port.
[reticulum]
share_instance = no
enable_transport = yes

[interfaces]
[[Local hub]]
type = TCPServerInterface
enabled = yes
listen_ip = 127.0.0.1
listen_port = REPLACE-WITH-A-PORT
"""
WHY = {  # options Reticulum knows that the template leaves out, and what to do about each
    "port": "Name the port with listen_port only.",
    "device": "Remove device. The relay listens on 127.0.0.1 only.",
    "prefer_ipv6": "Remove prefer_ipv6. The relay listens on 127.0.0.1 only.",
    "interface_enabled": "Keep enabled = yes alone. interface_enabled is a second name for the same switch.",
    "mode": "Remove the interface mode line. The relay uses Reticulum's default mode.",
    "interface_mode": "Remove the interface mode line. The relay uses Reticulum's default mode.",
    "network_name": "Remove the network name. This version has no interface access codes.",
    "networkname": "Remove the network name. This version has no interface access codes.",
    "passphrase": "Remove the passphrase. This version has no interface access codes.",
    "pass_phrase": "Remove the passphrase. This version has no interface access codes.",
    "ifac_size": "Remove ifac_size. This version has no interface access codes.",
    "discoverable": "Remove the discovery options. The relay never publishes its interface.",
    "i2p_tunneled": "Remove i2p_tunneled.",
    "kiss_framing": "Remove kiss_framing.",
    "outgoing": "Remove outgoing. A relay that cannot send forwards nothing.",
}
DECISION = """Starting makes this computer run Reticulum Transport. By itself, without asking again, it forwards traffic
between all programs that connect to this interface: their announcements, which are public, path requests and the
answers to them, link requests, and the packets of the links and messages between those programs. Their contents are
encrypted between the programs: the relay cannot read them and does not check who sent them. It keeps nothing for
later delivery and cannot tell whether anything was delivered or read. It listens on 127.0.0.1 port {port}: other
programs on this computer can connect, other computers cannot. It uses no radio and opens no other interface."""


class Refused(Exception):
    """Why nothing was done. The text is for the person running the relay and repeats no value from a file."""


def _profile(text):
    path = Path(text)
    if not path.is_absolute() or ".." in path.parts:
        raise Refused("Give the profile as an absolute path without '..'.")
    return path


def _private_folder(path):
    mode = path.lstat()
    if not stat.S_ISDIR(mode.st_mode):
        raise Refused(f"{path} must be a folder, not a link or a file.")
    if os.name != "nt" and (mode.st_uid != os.getuid() or mode.st_mode & 0o077):
        raise Refused(f"{path} must belong to you with mode 0700. Run: chmod 700 on it.")


def _file(path, limit):
    """The bytes of an ordinary file, at most limit of them."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise OSError
        with open(path, "rb") as source:
            data = source.read(limit + 1)
    except OSError:
        raise Refused(f"{path.name} is missing or is not an ordinary file.") from None
    if len(data) > limit:
        raise Refused(f"{path.name} is larger than {limit} bytes.")
    return data


def _checked(profile):
    """The profile's Transport identity, or Refused naming what is wrong. Creates nothing."""
    try:
        _private_folder(profile)
        if _file(profile / "relay.json", len(MARKER)) != MARKER:
            raise Refused("")
    except (OSError, Refused):
        raise Refused(f"{profile} is not a relay profile. Check the path. Make one with: create PROFILE") from None
    for part in ("reticulum", "reticulum/storage"):
        try:
            _private_folder(profile / part)
        except OSError:
            raise Refused(f"The profile has no {part} folder. Restore the profile from its backup.") from None
    # Reticulum would quietly make a new identity in place of a missing or damaged one: a different relay.
    identity = RNS.Identity.from_bytes(_file(profile.joinpath(*IDENTITY), 64))
    if identity is None:
        raise Refused("The profile's Transport identity is damaged. Restore the profile from its backup.")
    return identity


def _line(lines, key):
    """Where an option stands, so a refusal can point at it without repeating it."""
    for number, text in enumerate(lines, 1):
        if re.match(r"\s*" + re.escape(key) + r"\s*=", text):
            return f"Line {number}: "
    return ""




def review(data):
    from host_config import review as checked, Refused as ConfigRefused
    try:
        return checked(data, windows=os.name == "nt")
    except ConfigRefused as error:
        raise Refused(str(error)) from None


def _server(found):
    # Keep the original TCP-only test/caller shape usable.
    if "server" in found:
        return found["server"]
    return dict(name=found["name"], port=found["port"])


def _radio_claim(binding):
    key = tuple(getattr(binding, name, None) for name in
                ("device", "vid", "pid", "serial_number", "location", "interface"))
    token = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()
    return Path(tempfile.gettempdir()) / ("rnode-transport-usb-" + token + ".lock")


def _minutes(text):
    low, high = SESSION
    if not re.fullmatch(r"[0-9]{1,4}", text) or not low <= int(text) <= high:
        raise Refused(f"Give the session length as a whole number of minutes from {low} to {high}.")
    return int(text)


def _lock(path):
    """An exclusive lock on path, held while the handle is open, or None while another process holds it."""
    handle = open(path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def _claim(port):
    """The lock that makes one relay on this computer the owner of an address. Pinned Reticulum binds its server
    with SO_REUSEADDR, and on Windows that lets a second server bind the same port as a running one."""
    return Path(tempfile.gettempdir()) / f"rnode-transport-relay-{HOST}-{port}.lock"


def _free(port):
    """Whether nothing holds the port now. A test bind that the system makes exclusive, then closed at once."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        probe.bind((HOST, port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _own(*held):
    """Keep the locks in this process alone. Reticulum forks proof-of-work workers on Linux: with copies of the locks
    they would show the relay as running after it has ended."""
    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=lambda: [handle.close() for handle in held])


def _end_workers():
    """At exit: end the workers Reticulum forked on Linux. They would otherwise keep a copy of the listening socket."""
    while workers := multiprocessing.active_children():
        for worker in workers:
            worker.kill()
            worker.join()


def _scrub(text):
    """A Reticulum log line without long hexadecimal runs: they can be keys or addresses of the relay's users. ASCII
    only, since a Windows console or pipe may not encode more."""
    return re.sub(r"[0-9A-Fa-f]{12,}", lambda found: found.group()[:4] + "...", text)


def _clock(seconds):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))


def _summary(profile, identity, found, minutes):
    lines = [f"Profile: {profile}", f"Transport identity: {identity.hash.hex()}"]
    radio, server = found.get("radio"), _server(found)
    if radio:
        lines += [f"Interface: {radio['name']}, one guarded USB RNode on {radio['port']}",
                  "Radio: " + ", ".join(f"{key}={radio[key]}" for key in
                                         ("frequency", "bandwidth", "txpower", "spreadingfactor", "codingrate"))]
        lines += [f"{key}={radio[key]}" for key in ("airtime_limit_short", "airtime_limit_long") if key in radio]
    if server:
        lines.append(f"Interface: {server['name']}, a TCP server on {HOST} port {server['port']} (this computer only)")
    lines += [f"Session: {minutes} min from the start, unless stopped sooner",
              "Shared instance: no. Other interfaces: none. Transport: yes."]
    return "\n".join(lines)


def create(profile):
    if os.path.lexists(profile):
        raise Refused(f"{profile} already exists. create never reuses a path: choose a new one, or check the "
                      "existing profile.")
    if not profile.parent.is_dir():
        raise Refused(f"{profile.parent} does not exist.")
    for part in ((), ("reticulum",), ("reticulum", "storage")):
        os.mkdir(profile.joinpath(*part), 0o700)
    identity = RNS.Identity()
    identity.to_file(str(profile.joinpath(*IDENTITY)))  # the file and form Reticulum loads its Transport identity from
    os.chmod(profile.joinpath(*IDENTITY), 0o600)
    (profile / "interface.config").write_bytes(TEMPLATE)
    (profile / "relay.json").write_bytes(MARKER)  # last: a profile without it is never started
    print(f"Created a relay profile at {profile}\nTransport identity: {identity.hash.hex()}\n"
          "Its identity file is the relay: back up the profile and keep it private. Then choose the port in "
          "interface.config, as README.md describes, and run check.")
    return 0


def check(profile, minutes):
    identity = _checked(profile)
    minutes = _minutes(minutes)
    found = review(_file(profile / "interface.config", LIMIT))
    print(_summary(profile, identity, found, minutes) + "\n\nChecked. Nothing was opened or started.")
    return 0


def _reported(profile):
    """What the relay running now last recorded, or None. Only while its lock is held: a record left by a relay that
    was killed says nothing."""
    try:
        record = json.loads(_file(profile / "status", 4096))
        return record if isinstance(record, dict) and record.get("state") == "running" else None
    except (Refused, ValueError):
        return None


def status(profile):
    identity = _checked(profile)
    handle = _lock(profile / "lock")
    if handle:
        handle.close()
        print(f"Relay: stopped\nTransport identity: {identity.hash.hex()}")
        return 0
    record = _reported(profile)
    if not record:
        print(f"Relay: starting, waiting for its yes, or stopping. Look at its own window.\n"
              f"Transport identity: {identity.hash.hex()}")
        return 0
    if not fresh(record) or not isinstance(record.get("ends"), (int, float)) or not math.isfinite(record["ends"]):
        print("Relay: status sample stale or unavailable; current interface state is unknown.\n"
              f"Transport identity: {identity.hash.hex()}\n"
              "The profile is held. Look at its foreground window; do not infer delivery or start a second owner.")
        return 0
    left = max(0, int(record["ends"] - time.time()) // 60)
    interface = (f"Interface: {record['interface']}, a TCP server on {HOST} port {record['port']} (this computer only)\n"
                 if record.get("port") is not None else "Interface: guarded USB RNode; no local TCP listener\n")
    def counted(key):
        value = record.get(key)
        return str(value) if type(value) is int and value >= 0 else "unavailable"
    def observed(key):
        value = record.get(key)
        return "online" if value is True else "offline" if value is False else "unknown"
    age = max(0.0, time.monotonic() - record["sample_monotonic"])
    radio = ("Guarded USB RNode interface at sample: " + observed("radio_online") + "\n") if record.get("radio_present") else ""
    listener = ("Local TCP listener at sample: " + observed("listener_online") + "\n") if record.get("port") is not None else ""
    print(f"Relay: running\nTransport identity: {identity.hash.hex()}\nStatus sample age: {age:.1f} s\n" + interface + radio + listener +
          f"Session: ends at {_clock(record['ends'])}, in about {left} min\n"
          f"Programs connected now: {counted('clients')}\n"
          f"Bytes through the interface: {counted('rx')} received, {counted('tx')} sent\n"
          f"Cached path entries: {counted('paths_total')}\nLink-table entries: {counted('links_total')}\n"
          f"Path entries sampled: {counted('paths_sampled')}; expired or marked: {counted('paths_expired')}\n"
          f"On an online interface: {counted('paths_online_interface')}; unavailable interface: {counted('paths_unavailable_interface')}; "
          f"unknown: {counted('paths_unknown')}\n"
          f"Topology sample complete: {'yes' if record.get('sample_complete') is True else 'no'}; "
          f"path sample truncated: {'yes' if record.get('paths_truncated') is True else 'no'}\n"
          "These are sampled interface states and cached entries, not proof of reachability, delivery or reading.")
    return 0


def _clear(profile):
    """Remove what is left of a relay that no longer runs. Only while holding the profile's lock."""
    for name in ("stop", "status", "status.new"):
        (profile / name).unlink(missing_ok=True)


def stop(profile):
    _checked(profile)
    handle = _lock(profile / "lock")
    if handle:
        _clear(profile)
        handle.close()
        print("The relay is not running.")
        return 0
    (profile / "stop").write_bytes(b"")
    end = time.monotonic() + STOP_WAIT
    while time.monotonic() < end:
        time.sleep(0.5)
        handle = _lock(profile / "lock")
        if handle:
            _clear(profile)
            handle.close()
            print("The relay stopped. Its own window says whether its port was released.")
            return 0
    print(f"The relay did not stop within {STOP_WAIT} seconds. Press Ctrl+C in its window.")
    return 1


def _own_interfaces():
    """Reticulum's interfaces less the one it spawns for each program that connects to the server."""
    return [face for face in RNS.Transport.interfaces if getattr(face, "parent_interface", None) is None]


def _effective(found, identity, guard=None):
    """What differs between the running Reticulum and the reviewed configuration, as words, or None."""
    rns = RNS.Reticulum.get_instance()
    own = _own_interfaces()
    if not rns.is_standalone_instance or rns.is_shared_instance or rns.is_connected_to_shared_instance:
        return "Reticulum did not start as a standalone instance."
    if not RNS.Reticulum.transport_enabled():
        return "Reticulum did not enable Transport."
    if (RNS.Reticulum.remote_management_enabled() or RNS.Reticulum.probe_destination_enabled()
            or RNS.Reticulum.publish_blackhole_enabled()):
        return "Reticulum enabled a service the relay does not offer."
    server, radio = _server(found), found.get("radio")
    expected = int(server is not None) + int(radio is not None)
    if len(own) != expected:
        return "Reticulum did not open exactly the reviewed interfaces."
    servers = [face for face in own if type(face).__name__ == "TCPServerInterface"]
    radios = [face for face in own if type(face).__name__ == "RNodeInterface"]
    if server and (len(servers) != 1 or servers[0].name != server["name"] or
                   servers[0].bind_ip != HOST or servers[0].bind_port != server["port"] or not servers[0].online):
        return "Reticulum did not open exactly the reviewed listener."
    if radio:
        if guard is None or len(radios) != 1 or tuple(radios) != tuple(guard.radios):
            return "Reticulum did not open exactly the guarded USB RNode."
        try:
            guard.check()
        except Exception:
            return "The guarded USB RNode did not confirm the reviewed settings."
    elif radios:
        return "An unreviewed USB RNode was opened."
    if RNS.Transport.identity.hash != identity.hash:
        return "Reticulum did not load this profile's Transport identity."
    return None


class _Record:
    """In the running relay: what status shows, written for it at most every two seconds. Counts only."""
    def __init__(self, profile, found, ends):
        self.path, self.found, self.ends, self.last, self.written = profile / "status", found, ends, 0, None

    def tick(self, server, guard=None):
        if time.monotonic() - self.last < 2:
            return
        self.last = time.monotonic()
        radio = guard.radios[0] if guard and guard.radios else None
        topology = topology_snapshot(RNS.Transport, radio=radio, server=server, guard=guard, now=self.last)
        record = json.dumps(dict(state="running", ends=self.ends, interface=self.found["name"], port=self.found["port"],
                                 radio=radio is not None,
                                 clients=len(server.spawned_interfaces) if server else 0,
                                 rx=(server.rxb if server else 0) + (radio.rxb if radio else 0),
                                 tx=(server.txb if server else 0) + (radio.txb if radio else 0),
                                 paths=topology["paths_total"], links=topology["links_total"], **topology))
        if record != self.written:
            new = self.path.with_suffix(".new")
            try:
                new.write_text(record, encoding="ascii")
                os.replace(new, self.path)
                self.written = record
            except OSError:
                pass  # status reading it on Windows: written again at the next tick

    def close(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass  # a Windows status reader can hold it; status ignores it once the profile lock is free


def start(profile, minutes, ask=input):
    identity = _checked(profile)
    minutes = _minutes(minutes)
    found = review(_file(profile / "interface.config", LIMIT))
    held = _lock(profile / "lock")  # kept until this process ends
    if not held:
        raise Refused("This profile is already running. Nothing else was started.")
    _clear(profile)  # a stop requested for an earlier run is never acted on
    radio, selected_server = found.get("radio"), _server(found)
    binding = guard = None
    if radio:
        try:
            import rnode_guard
        except ImportError:
            raise Refused("The USB radio guard is missing. Nothing was opened.") from None
        try:
            binding = rnode_guard.snapshot(radio["port"])
        except (rnode_guard.GuardError, RuntimeError, ValueError, OSError):
            raise Refused("The selected USB RNode is unavailable or cannot be bound to this review. Nothing was opened.") from None
        decision = ("Starting configures and powers the one reviewed USB RNode, then automatically forwards "
                    "Reticulum announcements, path traffic, links and packets. Announcements are public; normal "
                    "application encryption is unchanged. This is a host Transport, not a mailbox. It does not "
                    "store texts for later or report delivery. A lost radio ends this session; it is never "
                    "reopened or reconfigured automatically. Stop attempts verified standby on the same "
                    "admitted handle. A missing board may need attended recovery.")
        if selected_server:
            decision += (f" One additional TCP listener on {HOST} port {selected_server['port']} accepts local "
                         "application traffic. There is no LAN listener or shared instance.")
    else:
        decision = DECISION.format(port=found["port"])
    print(_summary(profile, identity, found, minutes) + "\n\n" + decision)
    try:
        answer = ask(f"\nType yes to run Transport on this interface for {minutes} min: ")
    except EOFError:
        answer = ""
    if answer.strip() != "yes" or (profile / "stop").exists():
        print("Nothing was started. No interface was opened.")
        return 1
    claims = [held]
    if selected_server:
        claim = _lock(_claim(selected_server["port"]))
        if not claim:
            raise Refused(f"Another Transport relay on this computer is using {HOST} port {selected_server['port']}. Nothing was started.")
        claims.append(claim)
        if not _free(selected_server["port"]):
            raise Refused(f"{HOST} port {selected_server['port']} is in use by another program. Nothing was started. Choose another port in interface.config.")
    if radio:
        claim = _lock(_radio_claim(binding))
        if not claim:
            raise Refused("Another Transport relay owns this reviewed USB RNode. Nothing was started.")
        claims.append(claim)
    (profile / "reticulum" / "config").write_bytes(found["config"])  # Reticulum reads only the reviewed form
    _own(*claims)
    console = sys.stdout
    say = lambda text: (print(text, file=console), console.flush())
    record = None
    with ExitStack() as owned:
        if radio:
            try:
                guard = owned.enter_context(rnode_guard.Guard(radio, binding))
            except rnode_guard.GuardError as error:
                raise Refused(str(error)) from None
        try:
            RNS.Reticulum(configdir=str(profile / "reticulum"), loglevel=RNS.LOG_WARNING,
                          logdest=lambda line: say(_scrub(line)))
            problem = _effective(found, identity, guard) if guard else _effective(found, identity)
            servers = [face for face in _own_interfaces() if type(face).__name__ == "TCPServerInterface"]
            server = servers[0] if servers else None
            stopping = []
            for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), lambda *_: stopping.append(True))
            ends = time.time() + minutes * 60
            deadline = time.monotonic() + minutes * 60
            record = _Record(profile, found, ends)
            reason = f"Not started: {problem} Owned interfaces were closed again." if problem else None
            if not reason:
                say(f"Transport relay running until {_clock(ends)}. Stop it with Ctrl+C, or with the stop command and this profile.")
            while not reason:
                record.tick(server, guard)
                time.sleep(0.5)
                if stopping:
                    reason = "Stopped with Ctrl+C."
                elif (profile / "stop").exists():
                    reason = "Stopped with the stop command."
                elif time.monotonic() >= deadline or time.time() >= ends:
                    reason = "The session ended."
                elif guard and guard.lost.is_set():
                    problem = reason = "The USB RNode was lost. No automatic reopen was attempted."
                elif server is not None and not server.online:
                    problem = reason = "The interface closed by itself."
        finally:
            try:
                if guard is not None:
                    guard.close()  # OFF/readback while the admitted handle and reader are still available
            finally:
                try:
                    if record is not None:
                        record.close()
                finally:
                    try:
                        RNS.Reticulum.exit_handler()
                    finally:
                        _end_workers()
    (profile / "stop").unlink(missing_ok=True)
    for _ in range(10):
        released = selected_server is None or _free(selected_server["port"])
        if released:
            break
        time.sleep(0.5)
    if guard is not None:
        say("USB cleanup: " + guard.cleanup + ". No port was reopened for cleanup.")
        if guard.cleanup != "off_confirmed":
            problem = problem or "USB standby was not confirmed."
    suffix = (f" {HOST} port {selected_server['port']} is free again." if released else
              f" {HOST} port {selected_server['port']} is still held: see Troubleshooting in README.md.") if selected_server else " No local listener was opened."
    say(reason + suffix)
    os._exit(1 if problem or not released else 0)  # as Reticulum exits: no thread of the relay outlives this


def _lacking():
    """What this Python lacks for the relay, as text for its user, or None."""
    if sys.version_info < (3, 9):
        return f"The relay needs Python 3.9 or later. This is Python {sys.version.split()[0]} at {sys.executable}."
    if MISSING is not None or RNS.__version__ != "1.6.2":
        return (f"The relay needs rns 1.6.2, as linux/requirements.txt pins it, and this Python ({sys.executable}) "
                "does not have it. Install it as README.md describes.")
    return None


def main(argv):
    if not argv or argv[0] not in COMMANDS or len(argv) != 1 + COMMANDS[argv[0]]:
        print(__doc__)
        return 2
    lacking = _lacking()
    if lacking:
        print(lacking)
        return 2
    try:
        return globals()[argv[0]](_profile(argv[1]), *argv[2:])
    except Refused as refusal:
        print(f"Refused: {refusal}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
