"""Explicit GPS sharing over a mutually authenticated RNS Link or signed battery reports.

Use a GPS v1 frame on stdin or an explicitly selected USB source. See gps_share.md.
"""
import argparse
import contextlib
import hmac
import json
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

FRAME = struct.Struct(">3sBBBBBIiiiHIH")
MAX_MS = 5000
# Reserve this much of the five-second freshness budget for possible clock skew.
# Deployment requires clocks synchronized within this bound.
SKEW_MS = 250
MAX_PEERS = 64
APP = ("rnodestudio", "gps", "v1")
PATH = "/fix"
CHALLENGE = "/ready"
ACK = b"ACK\x01"
NONCE_LEN = 16
BEACON_DOMAIN = b"RNSG\x01"
BEACON = struct.Struct(">16s32s64s")


class Refused(Exception):
    """A public error code. Never interpolate a payload or a key."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def validate(frame, elapsed_ms=0):
    require(isinstance(frame, bytes) and len(frame) == FRAME.size, "frame_size")
    magic, version, flags, sats, quality, reserved, age, lat, lon, alt, hdop, utc, _ = FRAME.unpack(frame)
    require(magic == b"GPS" and version == 1, "protocol")
    require(not reserved and not (flags & 0x80), "reserved")
    require(flags & 7 == 7 and 1 <= quality <= 5, "no_fix")
    require(0 <= elapsed_ms and age + elapsed_ms < MAX_MS, "stale")
    require(abs(lat) <= 900000000 and abs(lon) <= 1800000000, "coordinates")
    # StudioGPS.h zeroes every absent optional field. A flagged zero altitude,
    # HDOP or satellite count is legitimate, as is a wrapped sentence counter.
    require(0 <= sats <= 99 if flags & 0x40 else sats == 0, "satellites")
    require(abs(alt) <= 999999999 if flags & 0x08 else alt == 0, "altitude")
    require(bool(flags & 0x10) or hdop == 0, "hdop")
    require(946684800 <= utc < 4102444800 if flags & 0x20 else utc == 0, "utc")


def now_ms():
    return time.time_ns() // 1000000


def report(**fields):
    print(json.dumps(fields, separators=(",", ":")), flush=True)


def wait_until(probe, deadline, reason):
    while time.monotonic() < deadline:
        answer = probe()
        if answer:
            return answer
        time.sleep(max(0, min(.01, deadline - time.monotonic())))
    raise Refused(reason)


@contextlib.contextmanager
def transport(config):
    import RNS
    from RNS.Interfaces.Interface import Interface
    # RNS owns process globals. One instance per process, with no shared RPC socket.
    with tempfile.TemporaryDirectory(prefix="studio-gps-") as root:
        Path(root, "config").write_bytes(config)
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            try:
                instance = RNS.Reticulum(configdir=root, loglevel=RNS.LOG_CRITICAL, logdest=lambda *_: None)
            finally:
                # RNS 1.6.2 installs handlers that exit the process immediately.
                # Let the helper unwind the interface, map files and USB handle.
                for sig in handlers:
                    signal.signal(sig, signal.default_int_handler)
            require(instance.is_standalone_instance and len(RNS.Transport.interfaces) == 1, "isolation")
            require(RNS.Transport.interfaces[0].mode == Interface.MODE_FULL, "interface_mode")
            yield RNS.Transport.interfaces[0]
        finally:
            for sig, previous in handlers.items():
                signal.signal(sig, previous)
            # 1.6.2 detaches Python's stdout/stderr in its process exit handler.
            with contextlib.redirect_stdout(sys.stdout), contextlib.redirect_stderr(sys.stderr):
                RNS.Reticulum.exit_handler()
            # RNS 1.6.2 flushes the cache on exit but leaves SQLite open on Windows.
            for store in (getattr(RNS.Transport, "announce_cache", None),
                          getattr(RNS.Identity, "known_destinations_store", None)):
                if store is not None:
                    store.close()


def local_config(port=None):
    suffix = ("type = TCPServerInterface\nlisten_ip = 127.0.0.1\nlisten_port = 0"
              if port is None else
              f"type = TCPClientInterface\ntarget_host = 127.0.0.1\ntarget_port = {port}")
    return ("[reticulum]\nshare_instance = no\nenable_transport = no\n"
            "[interfaces]\n[[GPS loopback]]\nenabled = yes\n" + suffix + "\n").encode()


def selected_config(path, name, gps_port=None):
    """Copy only an explicitly selected interface into a standalone temporary instance."""
    from RNS.vendor.configobj import ConfigObj
    require(path.is_file(), "config")
    settings = ConfigObj(str(path), file_error=True, interpolation=False, encoding="utf-8")
    require(name in settings.get("interfaces", {}), "interface")
    section = settings["interfaces"][name]
    require(section.get("type") in ("RNodeInterface", "TCPClientInterface", "TCPServerInterface")
            and not section.sections, "interface")
    try:
        enabled = [section.as_bool(key) for key in ("enabled", "interface_enabled") if key in section]
    except (TypeError, ValueError):
        raise Refused("interface") from None
    require(enabled and all(enabled), "interface")
    if "mode" in section and "interface_mode" in section:
        aliases = {"accesspoint": "ap", "access_point": "ap", "pointtopoint": "ptp", "gateway": "gw"}
        modes = [str(section[k]).strip().lower() for k in ("mode", "interface_mode")]
        require(len({aliases.get(m, m) for m in modes}) == 1, "interface_mode")
    selected = section.dict()
    if gps_port and selected["type"] == "RNodeInterface":
        # Compare the actual selected config before Reticulum opens any handle.
        # Reject unknown device aliases rather than risking an overlapping UART.
        port = selected.get("port")
        require(isinstance(port, str), "interface_port")
        if not port.lower().startswith(("tcp://", "ble://")):
            port = port.strip().upper().removeprefix("\\\\.\\").removeprefix("\\\\?\\")
            match = re.fullmatch(r"COM([0-9]{1,5}):?", port)
            require(match and int(match[1]) > 0, "interface_port")
            require(f"COM{int(match[1])}" != gps_port.upper(), "port_conflict")
    selected.pop("interface_enabled", None)
    selected.pop("interface_mode", None)
    selected.update(enabled="yes", discoverable="no", mode="full")
    local = ConfigObj({"reticulum": {"share_instance": "no", "enable_transport": "no",
                                     "discover_interfaces": "no", "enable_remote_management": "no"},
                       "interfaces": {"Private GPS": selected}}, interpolation=False, encoding="utf-8")
    return b"\n".join(local.write()) + b"\n"


def read_frame():
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
    frame = sys.stdin.buffer.read(1)
    received, started = now_ms(), time.monotonic()
    frame += sys.stdin.buffer.read(FRAME.size)
    validate(frame, int((time.monotonic() - started) * 1000))
    return frame, received, started


class USBSession(contextlib.ExitStack):
    """Pin one open USB adapter across a bounded sequence of authenticated fixes."""
    binding = None
    stream = None

    def connect(self, **settings):
        import serial
        if self.stream is None:
            self.stream = self.enter_context(serial.Serial(**settings))
        return contextlib.nullcontext(self.stream)


def read_usb(port, serial_number, wait_seconds, deadline, pinned=None):
    """Acquire only after the recipient has authenticated. Keep the USB read in the age budget."""
    import serial
    from serial.tools.list_ports import comports

    # -I omits the script directory. gps_read imports its validator from this
    # module, so reuse this copy when gps_share.py is the entry point.
    if __name__ == "__main__":
        sys.modules.setdefault("gps_share", sys.modules[__name__])
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import gps_read
    finally:
        sys.path.pop(0)
    require(time.monotonic() < deadline, "timeout")
    try:
        if pinned is not None and pinned.binding is None:
            pinned.binding = gps_read.Binding()
        usb = pinned.connect if pinned is not None else serial.Serial
        frame, started = gps_read.read_fix(port, serial_number, usb, comports,
                                           wait_seconds, deadline=deadline,
                                           binding=pinned.binding if pinned is not None else None)
    except (OSError, ValueError):
        raise Refused("usb_io") from None
    end = time.monotonic()
    require(end < deadline, "timeout")
    elapsed = int((end - started) * 1000) + 1
    validate(frame, elapsed)
    return frame, now_ms() - elapsed, started


class MapSession:
    """An opt-in, private handoff directory. Caller serializes all access."""
    # Windows can refuse a replacement even if the reader allows deletion.
    # Burst retries let a short-lived reader close before paying for a
    # full backoff. Bound both the attempts and the planned pauses while
    # holding the receiver lock. Keep group cleanup on its own schedule.
    _RETRY_DELAYS = (0.004, 0.008, 0.016, 0.032)
    _WRITE_DELAYS = (0.004,) + (0, 0, 0, 0.001) * 8 + (0.004, 0.008, 0.016, 0.020)
    _BUSY = (5, 32, 33)  # Windows access denied, sharing violation, lock violation

    class Busy(Refused):
        """Drop one sample without an ACK while the receiver can still recover."""

    def __init__(self, directory, peers):
        self.directory = directory
        self.peers = frozenset(peers)
        self.active = {}
        self.latest = {}
        self.blocked = {}
        self.write_blocked = {}

    def _write(self, name, data, expiry=None, peer=None):
        # Neither readers nor the loopback server should see a partial record.
        path = self.directory / (".pending-" + self.token)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        committed = False
        try:
            with os.fdopen(fd, "wb") as f:
                data = dict(data, session=self.token)
                f.write(json.dumps(data, separators=(",", ":")).encode("ascii"))
            for delay in (*self._WRITE_DELAYS, None):
                remaining = float('inf') if expiry is None else expiry - time.monotonic()
                require(remaining > 0, "stale")
                try:
                    os.replace(path, self.directory / name)
                    committed = True
                    break
                except OSError as exc:
                    if getattr(exc, "winerror", None) not in self._BUSY:
                        raise
                    if delay is None:
                        tick = time.monotonic()
                        if peer in self.active and tick < self.write_blocked.setdefault(peer, tick + 2):
                            raise self.Busy("map_busy") from None
                        raise  # receiver reports persistent failure as map_io
                    require(remaining > delay, "stale")
                    time.sleep(delay)
        finally:
            if not committed:
                path.unlink(missing_ok=True)

    def publish(self, peer, frame, received, age_ms):
        require(peer in self.peers, "sender")
        fix_ms = received - age_ms
        require(fix_ms > self.latest.get(peer, 0), "out_of_order")
        lat, lon = FRAME.unpack(frame)[7:9]
        name = peer.hex()
        expiry = time.monotonic() + (MAX_MS - age_ms) / 1000
        self._write(name + ".json", {"peer": name, "lat": lat / 1e7, "lon": lon / 1e7,
                                     "fix_ms": fix_ms, "received_ms": received}, expiry, peer)
        self.blocked.pop(peer, None)
        self.write_blocked.pop(peer, None)
        self.latest[peer] = fix_ms
        self.active[peer] = (received, expiry)
        require(time.monotonic() < expiry, "stale")

    def expire(self):
        now = now_ms()
        for peer, (received, deadline) in tuple(self.active.items()):
            if (peer in self.blocked or now < received or now - self.latest[peer] >= MAX_MS
                    or time.monotonic() >= deadline):
                try:
                    (self.directory / (peer.hex() + ".json")).unlink(missing_ok=True)
                except OSError as exc:
                    # One attempt per receiver sweep. The server independently
                    # rejects expired fixes even while an old file is locked.
                    tick = time.monotonic()
                    if (getattr(exc, "winerror", None) not in self._BUSY or
                            tick >= self.blocked.setdefault(peer, tick + 2)):
                        raise Refused("map_io") from None
                    continue
                self.blocked.pop(peer, None)
                self.write_blocked.pop(peer, None)
                del self.active[peer]

    @classmethod
    def _cleanup(cls, marker, pending):
        # Share one budget across all files. Keep ownership metadata on a
        # partial failure so an explicit recovery can finish the job.
        failed = False
        for delay in (0, *cls._RETRY_DELAYS):
            if not pending:
                break
            if delay:
                time.sleep(delay)
            retry = []
            for path in pending:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    if getattr(exc, "winerror", None) in cls._BUSY:
                        retry.append(path)
                    else:
                        failed = True
            pending = retry
        require(not pending and not failed, "map_io")
        # Windows cannot unlink a marker held open by this process.
        # Invalidate it under lock so a concurrent recovery cannot claim it
        # in the close/unlink gap. A new session requires an empty folder.
        try:
            marker.truncate(0)
            marker.close()
            Path(marker.name).unlink()
        except OSError:
            raise Refused("map_io") from None

    @staticmethod
    def _regular(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "map_directory")
        return info

    @staticmethod
    def _directory(directory):
        require(directory.is_dir() and not directory.is_symlink() and not
                getattr(directory.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "map_directory")

    @classmethod
    @contextlib.contextmanager
    def _lease(cls, directory, recover=False):
        # A kernel lock survives pauses and is released on process death.
        # Never infer a dead owner from the age of a file or a PID.
        path = directory / ".gps-session"
        try:
            if recover:
                require(cls._regular(path).st_size > 0, "map_directory")
            handle = open(path, "r+b" if recover else "x+b", buffering=0,
                          opener=lambda p, flags: os.open(p, flags, 0o600))
        except OSError:
            raise Refused("map_directory") from None
        with handle:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                require(os.path.samestat(cls._regular(path), os.fstat(handle.fileno())), "map_directory")
            except OSError:
                raise Refused("map_directory") from None
            yield handle

    @classmethod
    def recover(cls, directory):
        """Explicit offline cleanup of a known, abandoned session in a private directory."""
        try:
            cls._directory(directory)
            with cls._lease(directory, recover=True) as marker:
                require(os.fstat(marker.fileno()).st_size <= 4096, "map_directory")
                owner = json.loads(marker.read(4096))
                require(isinstance(owner, dict) and set(owner) == {"format", "session", "peers"}
                        and owner["format"] == "studio-map-1", "map_directory")
                token, peers = owner.get("session"), owner.get("peers")
                require(isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token)
                        and isinstance(peers, list) and 1 <= len(peers) <= MAX_PEERS
                        and all(isinstance(p, str) and re.fullmatch("[0-9a-f]{32}", p) for p in peers)
                        and peers == sorted(set(peers)), "map_directory")
                # Validate *every* entry before touching any. A crashed write
                # may leave one incomplete staging file with our exact token.
                pending = []
                for path in directory.iterdir():
                    info = cls._regular(path)
                    if path.name == ".gps-session":
                        continue
                    if path.name != ".pending-" + token:
                        require(info.st_size <= 4096, "map_directory")
                        record = json.loads(path.read_bytes())
                        require(isinstance(record, dict) and record.get("session") == token, "map_directory")
                        if path.name == "roster.json":
                            require(record == dict(peers=peers, session=token), "map_directory")
                        else:
                            require(path.name == path.stem + ".json" and path.stem in peers
                                    and record.get("peer") == path.stem
                                    and set(record) == {"peer", "lat", "lon", "fix_ms", "received_ms", "session"},
                                    "map_directory")
                    pending.append(path)
                pending.sort(key=lambda p: p.name != "roster.json")
                cls._cleanup(marker, pending)
        except (OSError, ValueError, RecursionError):
            raise Refused("map_directory") from None

    def check_directory(self):
        """Reject unusable destinations before CPU work without reserving a directory."""
        try:
            path = self.directory
            require(not path.is_symlink(), "map_directory")
            if path.exists():
                self._directory(path)
                require(not any(path.iterdir()), "map_directory")
            else:
                require(path.parent.is_dir(), "map_directory")
        except OSError:
            raise Refused("map_directory") from None

    @contextlib.contextmanager
    def open(self):
        # A dedicated empty directory prevents stale records crossing sessions.
        # Never clean up arbitrary contents of a user-selected directory.
        try:
            self.directory.mkdir(exist_ok=True, mode=0o700)
            self.check_directory()
        except OSError:
            raise Refused("map_directory") from None
        with self._lease(self.directory) as marker:
            try:
                try:
                    self.token = secrets.token_hex(16)
                    peers = sorted(peer.hex() for peer in self.peers)
                    manifest = json.dumps(dict(format="studio-map-1", session=self.token, peers=peers))
                    require(marker.write(manifest.encode("ascii")) == len(manifest), "map_io")
                    self._write("roster.json", {"peers": peers})
                except OSError:
                    raise Refused("map_io") from None
                yield self
            finally:
                pending = [self.directory / "roster.json"]
                pending.extend(self.directory / (peer.hex() + ".json") for peer in self.active)
                self._cleanup(marker, pending)


def stamp_material(identity):
    """Mirror RNS 1.6.2 Destination.stamp_material without registering a receiver."""
    import RNS
    return (RNS.Destination.hash(identity, *APP) + identity.get_public_key()
            + RNS.Destination.name_hash(".".join(APP)))


def stamp_worker(public):
    """Offline CPU worker. No Reticulum instance, interfaces, config or private key."""
    import RNS
    from RNS import Stamps
    identity = RNS.Identity(create_keys=False)
    require(RNS.__version__ == "1.6.2" and len(public) == 64 and identity.load_public_key(public),
            "stamp_prepare")
    material = stamp_material(identity)
    # Same target, workblock and size as Destination._await_stamp. Force the
    # single-process primitive so killing the worker never leaves a CPU pool.
    target = Stamps.cost_to_fp(RNS.Transport.DESTINATION_VALUE)
    work = Stamps.stamp_workblock(material, expand_rounds=0)
    stamp, _ = Stamps.job_simple(target, work, material, RNS.Identity.STAMPLENGTH)
    require(stamp is not None, "stamp_prepare")
    return stamp


def watch_parent(fd):
    # The only permitted input was already read. EOF means the parent died.
    # A raw read avoids holding the buffered stdin lock at interpreter shutdown.
    try:
        os.read(fd, 1)
    finally:
        os._exit(1)


def prepare_stamp(identity, seconds):
    import RNS
    from RNS import Stamps
    require(RNS.__version__ == "1.6.2" and RNS.Transport.STAMP_DESTINATIONS
            and RNS.Transport.DESTINATION_VALUE == 25.0, "stamp_prepare")
    started = time.monotonic()
    deadline = started + seconds
    command = [sys.executable, "-IB", str(Path(__file__).resolve()), "_prepare_stamp"]
    try:
        child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL)
        try:
            # Keep the pipe open until exit so an orphaned worker detects EOF.
            # The worker writes only one fixed-size hex stamp, well under pipe capacity.
            child.stdin.write(identity.get_public_key().hex().encode("ascii"))
            child.stdin.flush()
            child.wait(timeout=max(0, deadline - time.monotonic()))
            encoded = child.stdout.read(2 * RNS.Identity.STAMPLENGTH + 1)
        finally:
            # Includes Ctrl+C, timeout and a failed pipe. Avoid Popen.__exit__
            # here because it waits without a deadline, even after a timeout.
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2)
            child.stdin.close()
            child.stdout.close()
        require(child.returncode == 0 and len(encoded) == 2 * RNS.Identity.STAMPLENGTH, "stamp_prepare")
        stamp = bytes.fromhex(encoded.decode("ascii"))
    except subprocess.TimeoutExpired:
        raise Refused("stamp_timeout") from None
    except (OSError, ValueError):
        raise Refused("stamp_prepare") from None
    work = Stamps.stamp_workblock(stamp_material(identity), expand_rounds=0)
    require(len(stamp) == RNS.Identity.STAMPLENGTH
            and Stamps.stamp_valid(stamp, RNS.Transport.DESTINATION_VALUE, work), "stamp_prepare")
    finished = time.monotonic()
    require(finished < deadline, "stamp_timeout")
    return stamp, int(1000 * (finished - started))


def beacon_senders(keys):
    """Load only the public identities explicitly pinned for one-way reports."""
    import RNS
    senders = {}
    for key in keys:
        require(type(key) is bytes and len(key) == 64 and any(key[:32]) and any(key[32:]), "key")
        sender = RNS.Identity(create_keys=False)
        require(sender.load_public_key(key), "key")
        require(sender.hash not in senders, "duplicate_sender")
        senders[sender.hash] = sender
    return senders


def beacon_fix(data, destination_hash, senders, received):
    """Validate a decrypted SINGLE payload. UTC is the fix epoch, rounded down to seconds."""
    require(type(data) is bytes and len(data) == BEACON.size, "frame_size")
    peer, frame, signature = BEACON.unpack(data)
    sender = senders.get(peer)
    require(sender and sender.validate(signature, BEACON_DOMAIN + destination_hash + peer + frame),
            "sender")
    validate(frame)
    fields = FRAME.unpack(frame)
    require(fields[2] & 0x20, "utc")
    utc = fields[11]
    # Both clocks describe the age of the same sample. Charging both ages
    # would subtract the board's acquisition delay twice.
    elapsed = received - utc * 1000 + SKEW_MS
    require(0 <= elapsed < MAX_MS, "stale")
    return peer, frame, utc, max(fields[6], elapsed)


def receiver(identity, allowed, interface, timeout, loopback, map_session=None, prepared=None,
             *, beacon_keys=(), announce_beacons=False):
    import RNS
    pins = [allowed] if isinstance(allowed, bytes) else list(allowed)
    beacons = beacon_senders(beacon_keys)
    require(not beacons or map_session is not None, "usage")
    require(not announce_beacons or (beacons and not loopback), "usage")
    require(1 <= len(pins) + len(beacons) <= MAX_PEERS, "usage")
    require(len(set(pins) | beacons.keys()) == len(pins) + len(beacons), "duplicate_sender")
    readiness = {}
    if prepared is not None:
        from RNS import Stamps
        stamp, elapsed = prepared
        work = Stamps.stamp_workblock(stamp_material(identity), expand_rounds=0)
        # Only the isolated receiver's TemporaryDirectory exists here.
        require(Stamps.store_destination_stamp(RNS.Destination.hash(identity, *APP), stamp,
                                               Stamps.stamp_value(work, stamp)), "stamp_prepare")
    destination = RNS.Destination(identity, RNS.Destination.IN, RNS.Destination.SINGLE, *APP)
    if prepared is not None:
        require(destination.stamp == stamp and destination.stamp_value >= destination.target_value,
                "stamp_prepare")
        readiness = {"stamp_prepared": True, "preparation_ms": elapsed}
    destination.set_max_request_size(128)
    finished = threading.Event()
    lock = threading.Lock()
    accepted = None
    pending = {}
    last_epoch = {}
    count = 0
    failed = False

    def handle(path, data, request_id, link_id, remote, requested_at):
        nonlocal accepted, count, failed
        if not remote or remote.hash not in pins or type(data) is not bytes:
            return None
        peer = remote.hash
        with lock:
            if finished.is_set() or time.monotonic() >= deadline or (accepted is not None and not map_session):
                return None
            if path == CHALLENGE and len(data) == NONCE_LEN:
                # One pending challenge per identity, bound to the same Link.
                pending[peer] = (link_id, data)
                return b"READY" + data
            if (path != PATH or len(data) != NONCE_LEN + 8 + FRAME.size or
                    pending.get(peer) != (link_id, data[:NONCE_LEN])):
                return None
            del pending[peer]
            acquired = int.from_bytes(data[NONCE_LEN:NONCE_LEN + 8], "big")
            frame = data[-FRAME.size:]
            started = time.monotonic()
            received = now_ms()
            # The slowest acceptable receiver clock can understate transit by
            # SKEW_MS. A negative corrected duration fails validate().
            elapsed = received - acquired + SKEW_MS
            try:
                validate(frame, elapsed)
                if map_session:
                    map_session.publish(peer, frame, received, elapsed + FRAME.unpack(frame)[6])
                # A blocked filesystem call can outlast the session or the
                # fix. Account for wall steps and monotonic time before ACK.
                wall = now_ms() - received
                end = time.monotonic()
                require(wall >= 0 and end < deadline, "stale")
                validate(frame, elapsed + max(wall, int((end - started) * 1000)))
            except Refused:
                return None
            except OSError:
                failed = True
                finished.set()
                return None
            accepted = link_id
            count += 1
            return ACK + data[:NONCE_LEN] + frame

    def beacon(data, packet):
        nonlocal count, failed
        if packet.context != RNS.Packet.NONE:
            return
        with lock:
            started = time.monotonic()
            if finished.is_set() or started >= deadline:
                return
            try:
                received = now_ms()
                peer, frame, utc, age = beacon_fix(data, destination.hash, beacons, received)
                require(utc > last_epoch.get(peer, 0), "out_of_order")
                require(time.monotonic() < deadline, "stale")
                map_session.publish(peer, frame, received, age)
                last_epoch[peer] = utc
                wall = now_ms() - received
                end = time.monotonic()
                require(wall >= 0 and end < deadline and
                        age + max(wall, int((end - started) * 1000)) < MAX_MS, "stale")
            except Refused:
                return
            except OSError:
                failed = True
                finished.set()
                return
            count += 1

    def closed(link):
        with lock:
            for peer, (pending_link, _) in tuple(pending.items()):
                if pending_link == link.link_id:
                    del pending[peer]
            if not map_session and accepted is not None and link.link_id == accepted:
                finished.set()

    deadline = time.monotonic() + timeout
    if pins:
        destination.set_link_established_callback(lambda link: link.set_link_closed_callback(closed))
        for path in (CHALLENGE, PATH):
            destination.register_request_handler(path, handle, allow=RNS.Destination.ALLOW_LIST,
                                                 allowed_list=pins)
    else:
        destination.accepts_links(False)
    if beacons:
        destination.set_packet_callback(beacon)
    try:
        if loopback:
            host, port = interface.server.server_address
            require(host == "127.0.0.1", "isolation")
            report(ready=True, port=port, public=identity.get_public_key().hex())
        else:
            wait_until(lambda: interface.online, deadline, "offline")
            if announce_beacons:
                # The standalone instance has one selected interface. A TCP
                # server sends through its accepted clients, not the listener.
                # RNS may queue the announce while preparing a stamp.
                destination.announce()
                readiness["beacon_announce_requested"] = True
            port = interface.server.server_address[1] if hasattr(interface, "server") else None
            report(mode="receive", ready=True, ready_scope="local_interface", port=port, **readiness)
        while not finished.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if map_session:
                with lock:
                    map_session.expire()
            finished.wait(min(.2, left) if map_session else left)
        with lock:
            require(not failed, "map_io")
            require(count and (map_session or finished.is_set()), "receiver_timeout")
            return count
    finally:
        # Drain any in-progress callback before removing the session files.
        with lock:
            finished.set()


def check_response(response, expected):
    require(type(response) is bytes and hmac.compare_digest(response, expected), "bad_ack")


def resolve_path(transport, target, interface, deadline):
    """Wait for one pinned destination. Never retry a Link, challenge or position."""
    # A relay can stop waiting while a fresh receiver computes its first
    # announcement. A new request can then use the path learned by that relay.
    # Keep discovery bounded even in a day-long repeated sharing session.
    end = min(deadline, time.monotonic() + 180)
    interval = max(20, transport.PATH_REQUEST_MI) + 1
    requests = 0
    next_request = time.monotonic()
    while time.monotonic() < end:
        require(interface.online, "offline")
        if transport.has_path(target):
            require(time.monotonic() < end, "no_path")
            return requests
        now = time.monotonic()
        if now >= end:
            break
        if requests < 9 and now >= next_request:
            transport.request_path(target)
            requests += 1
            next_request = time.monotonic() + interval
            continue
        time.sleep(min(0.05, end - now))
    raise Refused("no_path")


def _sender_link(rns, destination):
    # RNS 1.6.2 sends the packet before installing its RequestReceipt. Its
    # response worker can otherwise discard a valid reply in that interval.
    # Restrict this to our single-request, polling Link and that implementation.
    if getattr(rns, "__version__", None) != "1.6.2" or not hasattr(rns.Link, "handle_response"):
        return rns.Link(destination)

    state = threading.Lock()

    class SenderLink(rns.Link):
        _registering = None

        def request(self, *args, **kwargs):
            ready = threading.Event()
            end = time.monotonic() + kwargs["timeout"]
            with state:
                self._registering = (ready, end)
            try:
                return super().request(*args, **kwargs)
            finally:
                with state:
                    self._registering = None
                ready.set()

        def handle_response(self, *args, **kwargs):
            with state:
                registration = self._registering
            if registration is not None:
                ready, end = registration
                ready.wait(max(0, end - time.monotonic()))
            # Leave ID matching, size limits and callbacks to Reticulum.
            return super().handle_response(*args, **kwargs)

    return SenderLink(destination)


def send_fix(identity, public, interface, fix, timeout, count=1, interval=0, request_path=False,
             *, delivery=None):
    import RNS
    peer = RNS.Identity(create_keys=False)
    require(len(public) == 64 and peer.load_public_key(public), "recipient")
    destination = RNS.Destination(peer, RNS.Destination.OUT, RNS.Destination.SINGLE, *APP)
    deadline = time.monotonic() + timeout
    wait_until(lambda: interface.online, deadline, "offline")
    route_details = {}
    if request_path:
        requests = resolve_path(RNS.Transport, destination.hash, interface, deadline)
        route_details = {"path_requests": requests, "hops": RNS.Transport.hops_to(destination.hash)}
    link = _sender_link(RNS, destination)
    try:
        wait_until(lambda: link.status == RNS.Link.ACTIVE, deadline, "link")
        link.identify(identity)

        def ask(path, payload, expected):
            request_end = min(deadline, time.monotonic() + 180)
            left = request_end - time.monotonic()
            require(left > 0, "timeout")
            if path == PATH and delivery is not None:
                # An interruption inside request() leaves delivery uncertain.
                delivery["attempted"] += 1
            receipt = link.request(path, data=payload, timeout=left, max_response_size=len(expected))
            require(receipt, "request")

            def poll():
                response = receipt.get_response()
                if response is None:
                    require(interface.online and link.status == RNS.Link.ACTIVE, "offline")
                    require(receipt.get_status() != receipt.FAILED, "no_ack")
                return response

            response = wait_until(poll, request_end, "no_ack")
            require(time.monotonic() < request_end, "no_ack")
            check_response(response, expected)
            if path == PATH and delivery is not None:
                delivery["verified"] += 1

        require(count == 1 or callable(fix), "usage")
        previous_count = None
        for i in range(count):
            if i:
                require(deadline - time.monotonic() > interval, "timeout")
                time.sleep(interval)
            # Each sample needs a distinct challenge before USB acquisition.
            # A failed transfer aborts the session without replaying older data.
            require(interface.online and link.status == RNS.Link.ACTIVE, "offline")
            challenge = secrets.token_bytes(NONCE_LEN)
            ask(CHALLENGE, challenge, b"READY" + challenge)
            if fix is None:
                report(mode="send", ready=True, authenticated=True, **route_details)
                sample = read_frame()
            elif callable(fix):
                require(interface.online and link.status == RNS.Link.ACTIVE, "offline")
                sample = fix(deadline)
            else:
                sample = fix
            require(interface.online and link.status == RNS.Link.ACTIVE, "offline")
            frame, received, started = sample
            delta = now_ms() - received
            elapsed = int((time.monotonic() - started) * 1000)
            require(abs(elapsed - delta) <= SKEW_MS, "clock")
            validate(frame, max(delta, elapsed))
            current = int.from_bytes(frame[30:32], "big")
            if previous_count is not None:
                require(0 < (current - previous_count) % 65536 < 32768, "repeated_or_reset")
            previous_count = current
            ask(PATH, challenge + received.to_bytes(8, "big") + frame, ACK + challenge + frame)
    finally:
        link.teardown()


def loopback(fix):
    import RNS
    sender = RNS.Identity()
    command = [sys.executable, "-I", str(Path(__file__).resolve()), "_peer", sender.hash.hex()]
    with tempfile.TemporaryDirectory(prefix="studio-peer-") as scratch, subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=dict(os.environ, TMP=scratch, TEMP=scratch, TMPDIR=scratch)) as child:
        try:
            result = queue.Queue(maxsize=1)
            threading.Thread(target=lambda: result.put(child.stdout.readline(512)), daemon=True).start()
            data = json.loads(result.get(timeout=6))
            require(data.get("ready") and 0 < data["port"] <= 65535, "receiver")
            with transport(local_config(data["port"])) as interface:
                send_fix(sender, bytes.fromhex(data["public"]), interface, fix, 7)
                require(child.wait(timeout=5) == 0, "receiver_exit")
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused("usage")


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        require(getattr(namespace, self.dest, None) is None, "usage")
        setattr(namespace, self.dest, values)


def options():
    parser = Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("loopback", help="Read one binary fix on stdin. No external interfaces.")
    recover = commands.add_parser("recover-map", allow_abbrev=False,
                                  help="Offline cleanup of an abandoned Studio map session.")
    recover.add_argument("--map-dir", action=Once, type=Path, required=True)
    for name in ("public", "send", "receive"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--identity", required=True, type=Path)
        if name == "public":
            continue
        sub.add_argument("--allow-network", required=True, action="store_true")
        sub.add_argument("--config", required=True, type=Path)
        sub.add_argument("--interface", required=True)
        sub.add_argument("--timeout", type=int, default=60)
        if name == "receive":
            sub.add_argument("--prepare-stamp-seconds", action=Once, type=int,
                             help="Prepare a receiver stamp offline before connecting (1 to 1800 seconds).")
            sub.add_argument("--sender", default=[], action="append",
                             help="Allowed sender hash (32 hex digits). Repeat only with --map-dir.")
            sub.add_argument("--beacon-key", default=[], action="append",
                             help="Battery sender public key (128 hex digits). Requires --map-dir. Repeat for each board.")
            sub.add_argument("--announce-beacons", action="store_true",
                             help="Request one public receiver destination announcement for routed battery reports.")
            sub.add_argument("--map-dir", action=Once, type=Path,
                             help="Publish current fixes to a private empty Studio directory until timeout")
        else:
            sub.add_argument("--recipient", required=True, action=Once, help="Pinned recipient public key (128 hex digits)")
            sub.add_argument("--request-path", action="store_true",
                             help="Request a route to the pinned peer up to nine times before linking. Requires live input.")
            sub.add_argument("--wait-for-fix", action="store_true",
                             help="Emit ready after authentication. Supply a newly acquired frame then.")
            sub.add_argument("--gps-port", action=Once, help="Separate GPS RNode USB port, e.g. COM11")
            sub.add_argument("--gps-serial", action=Once, help="GPS RNode serial, eight hexadecimal digits")
            sub.add_argument("--gps-wait-seconds", action=Once, type=int,
                             help="Poll USB after authentication for 0 to 300 seconds (default 0)")
            sub.add_argument("--count", action=Once, type=int,
                             help="Opt in to a bounded number of fresh USB fixes (default 1)")
            sub.add_argument("--interval-seconds", action=Once, type=int,
                             help="Wait 1 to 300 seconds after each acknowledgment when count > 1")
    args = parser.parse_args()
    if args.mode == "send" and any(v is not None for v in
                                    (args.gps_port, args.gps_serial, args.gps_wait_seconds)):
        require(args.gps_port and args.gps_serial and not args.wait_for_fix, "usage")
        args.gps_port = args.gps_port.upper()
        require(re.fullmatch(r"COM[1-9][0-9]{0,4}", args.gps_port), "port")
        require(re.fullmatch(r"[0-9a-fA-F]{8}", args.gps_serial)
                and 0 < int(args.gps_serial, 16) < 0xFFFFFFFF, "serial")
        args.gps_wait_seconds = args.gps_wait_seconds or 0
        require(0 <= args.gps_wait_seconds <= 300, "wait_seconds")
    if args.mode == "send":
        require(not args.request_path or args.gps_port or args.wait_for_fix, "live_input_required")
        args.count = 1 if args.count is None else args.count
        if args.count == 1:
            require(args.interval_seconds is None, "usage")
        else:
            require(args.gps_port and 2 <= args.count <= 86400 and args.interval_seconds is not None
                    and 1 <= args.interval_seconds <= 300, "usage")
    if args.mode == "receive":
        require(not args.beacon_key or args.map_dir, "usage")
        require(not args.announce_beacons or args.beacon_key, "usage")
        require(1 <= len(args.sender) + len(args.beacon_key) <= (MAX_PEERS if args.map_dir else 1), "usage")
        require(args.prepare_stamp_seconds is None or 1 <= args.prepare_stamp_seconds <= 1800, "usage")
    return args


def unhex(value, size):
    require(len(value) == size * 2 and all(c in "0123456789abcdefABCDEF" for c in value), "key")
    result = bytes.fromhex(value)
    require(any(result), "key")
    return result


def explicit_peer(args, *, delivery=None):
    import RNS
    require(args.identity.is_file(), "identity")
    with args.identity.open("rb") as source:
        raw = source.read(65)
    require(len(raw) == 64 and any(raw), "identity")
    identity = RNS.Identity.from_bytes(raw)
    require(identity is not None, "identity")
    if args.mode == "public":
        report(ok=True, mode="public", identity_hash=identity.hash.hex(),
               public=identity.get_public_key().hex(),
               destination=RNS.Destination.hash(identity, *APP).hex())
        return
    sending = args.mode == "send"
    mapping = bool(getattr(args, "map_dir", None))
    repeated = sending and args.count > 1
    require(args.allow_network and 1 <= args.timeout <= (86400 if mapping or repeated else 180), "usage")
    if sending:
        pin = unhex(args.recipient, 64)
    else:
        pins = [unhex(value, 16) for value in args.sender]
        beacon_keys = [unhex(value, 64) for value in args.beacon_key]
        roster = pins + list(beacon_senders(beacon_keys))
        require(len(roster) == len(set(roster)), "duplicate_sender")
    gps_port = getattr(args, "gps_port", None)
    config = selected_config(args.config, args.interface, gps_port)
    if sending and gps_port:
        def fix(deadline):
            return read_usb(gps_port, args.gps_serial, args.gps_wait_seconds, deadline, pinned)
    else:
        fix = read_frame() if sending and not args.wait_for_fix else None
    destination = MapSession(args.map_dir, roster) if mapping else None
    prepared = None
    if not sending and args.prepare_stamp_seconds is not None:
        if destination:
            destination.check_directory()
        prepared = prepare_stamp(identity, args.prepare_stamp_seconds)
    session = destination.open() if destination else contextlib.nullcontext()
    source = USBSession() if repeated else contextlib.nullcontext()
    with session as publisher, transport(config) as interface, source as pinned:
        if sending:
            send_fix(identity, pin, interface, fix, args.timeout, args.count, args.interval_seconds,
                     request_path=args.request_path, delivery=delivery)
        else:
            return receiver(identity, pins, interface, args.timeout, False, publisher, prepared,
                            beacon_keys=beacon_keys, announce_beacons=args.announce_beacons)


def main():
    # Keep progress through Link, USB and transport cleanup failures.
    delivery = {"attempted": 0, "verified": 0}
    try:
        if sys.argv[1:] == ["_prepare_stamp"]:
            public = bytes.fromhex(sys.stdin.buffer.read(128).decode("ascii"))
            threading.Thread(target=watch_parent, args=(sys.stdin.fileno(),), daemon=True).start()
            sys.stdout.buffer.write(stamp_worker(public).hex().encode("ascii"))
            return 0
        if len(sys.argv) == 3 and sys.argv[1] == "_peer":
            import RNS
            allowed = unhex(sys.argv[2], 16)
            with transport(local_config()) as interface:
                receiver(RNS.Identity(), allowed, interface, 14, True)
            return 0
        args = options()
        if args.mode == "recover-map":
            MapSession.recover(args.map_dir)
            report(ok=True, mode=args.mode)
            return 0
        started = time.monotonic()
        if args.mode == "loopback":
            loopback(read_frame())
        else:
            accepted = explicit_peer(args, delivery=delivery)
            if args.mode == "public":
                return 0
        # Returning bytes from the request handler cannot prove delivery.
        acknowledged = {"ack_verified": True}
        if args.mode == "receive":
            acknowledged = {"accepted_count": accepted, "ack_verified": False}
        elif args.mode == "send" and args.count > 1:
            acknowledged["verified_count"] = args.count
        report(ok=True, mode=args.mode, authenticated=True, bytes=FRAME.size,
               elapsed_ms=int(1000 * (time.monotonic() - started)), **acknowledged)
        return 0
    except KeyboardInterrupt:
        code = "stopped"
    except Refused as exc:
        code = str(exc)
    except ImportError:
        code = "dependency"
    except Exception:
        code = "transport"
    details = {}
    if delivery["attempted"]:
        details = dict(delivery_unconfirmed=delivery["attempted"] > delivery["verified"],
                       verified_count=delivery["verified"])
    report(ok=False, error=code, **details)
    return 1


if __name__ == "__main__":
    sys.exit(main())
