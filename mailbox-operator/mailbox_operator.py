"""The project's private LXMF mailbox operator: one owned profile, one RNode, mail kept only for listed people.

    python -IB mailbox-operator/mailbox_operator.py create PROFILE
    python -IB mailbox-operator/mailbox_operator.py start PROFILE
    python -IB mailbox-operator/mailbox_operator.py status PROFILE
    python -IB mailbox-operator/mailbox_operator.py announce PROFILE
    python -IB mailbox-operator/mailbox_operator.py stop PROFILE

In the operator kit, mailbox-operator/operator.sh (Linux) and operator.bat (Windows) run the same commands with the
kit's own venv. PROFILE is an absolute path. create makes a new profile there and refuses any path that exists. The
others refuse anything that is not such a profile, complete, so a mistyped path never starts a new node. start
reviews the radio, asks, and runs in the foreground until Ctrl+C, stop or a lost port. announce asks the operator
running that profile to announce its propagation address again, for a recipient who was not listening at start.
Needs Python 3.9 or later, rns 1.6.2, lxmf 0.9.4 and pyserial 3.5 (linux/requirements.txt), and for start Python's
Tk module, because the radio start is Linux Messenger's own. See README.md beside this file. MIT."""
import multiprocessing
import os
from pathlib import Path
import re
import signal
import stat
import sys
import time

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "messenger"), str(REPO / "linux")]
try:
    import LXMF
    from LXMF.LXMPeer import LXMPeer
    import RNS
    import mailbox_proof
    import usb_profile
except ImportError as error:  # main() says what is missing before any command runs
    MISSING = error
else:
    MISSING = None

COMMANDS = ("create", "start", "status", "announce", "stop")
MARKER = b'{"kind": "rnode-mailbox-operator", "version": 1}\n'
MAX_RECIPIENTS = 64
STOP_WAIT = 60  # seconds stop waits for a running operator to finish
ANNOUNCE_GAP = 60  # seconds between the announcements a running operator requests, the one at start included
REQUEST_WAIT = 10  # seconds announce waits for the running operator to take its request
# What Reticulum has done on this computer towards an announcement. It says nothing about the radio or a listener.
PREPARATION = {
    "waiting": "waiting to begin. The first time, it can take minutes. Keep the operator running.",
    "preparing": "preparing for {}. The first time, it can take minutes. Keep the operator running: it announces by "
                 "itself afterwards.",
    "prepared": "prepared. This is local work, not proof that an announcement was sent or heard. Allow a few minutes, "
                "then run announce if a client still has not heard this operator.",
    "unavailable": "not available. The work failed or never began. See any error in the operator's own window, then run "
                   "announce to try again.",
}
RADIO_TEMPLATE = b"""[reticulum]
share_instance = no
enable_transport = no

[interfaces]
[[RNode]]
type = RNodeInterface
enabled = yes
port = REPLACE-WITH-THE-RADIO-PORT
frequency = FREQUENCY_HZ
bandwidth = BANDWIDTH_HZ
txpower = POWER_DBM
spreadingfactor = SPREADING_FACTOR
codingrate = CODING_RATE_DENOMINATOR
"""
RECIPIENTS_TEMPLATE = b"""# One LXMF delivery address per line, 32 hexadecimal digits, of each person who asked this operator to keep
# their mail. Compare all 32 digits with them in person. Mail for anyone else is refused, and only these
# addresses can list and download. The operator does not start while this file lists nobody.
"""


class Refused(Exception):
    """Why nothing was done. The text is for the operator and names no address."""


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
    """A complete operator profile, or Refused naming what is missing. Creates nothing."""
    try:
        _private_folder(profile)
        if _file(profile / "operator.json", len(MARKER)) != MARKER:
            raise Refused("")
    except (OSError, Refused):
        raise Refused(f"{profile} is not an operator profile. Check the path. Make one with: create PROFILE") from None
    for part in ("reticulum", "lxmf", "lxmf/messagestore"):
        try:
            _private_folder(profile / part)
        except OSError:
            raise Refused(f"The profile has no {part} folder. Restore the profile from its backup; nothing was "
                          "started or created.") from None
    identity = RNS.Identity.from_bytes(_file(profile / "identity", 64))
    if identity is None:
        raise Refused("The profile's identity file is damaged. Restore it from the backup. A new identity would "
                      "be a different operator.")
    return identity


def _recipients(profile):
    found = set()
    for number, line in enumerate(_file(profile / "recipients", 16 * 1024).decode("ascii", "replace").split("\n"), 1):
        line = line.split("#", 1)[0].strip()
        if line:
            if not re.fullmatch(r"[0-9a-fA-F]{32}", line):
                raise Refused(f"recipients, line {number}: write one 32-digit delivery address per line.")
            found.add(bytes.fromhex(line))
    if not found:
        raise Refused("recipients lists nobody. Add the delivery address of each person who asked you to keep "
                      "their mail.")
    if len(found) > MAX_RECIPIENTS:
        raise Refused(f"recipients may list at most {MAX_RECIPIENTS} addresses.")
    return found


def _lock(profile):
    """The profile's lock, held while an operator runs it, or None while another process holds it."""
    handle = open(profile / "lock", "a+b")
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


def _own(held):
    """Keep the profile's lock in this process alone. Reticulum forks its stamp workers on Linux: with a copy of the
    lock, they would show the profile as running after the operator has ended."""
    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=held.close)


def _end_workers():
    """At exit: end the stamp workers Reticulum forked on Linux. They ignore the operator's own signals and would
    otherwise compute on, with the serial port open, after it has ended."""
    while workers := multiprocessing.active_children():
        for worker in workers:
            worker.kill()
            worker.join()


def _address(identity):
    return RNS.Destination.hash(identity, "lxmf", "propagation").hex()


def _stored(profile):
    count = lambda name: sum(1 for f in (profile / "lxmf" / name).iterdir()) if (profile / "lxmf" / name).is_dir() else 0
    return count("messagestore"), count("set-aside")


def _told(state, minutes):
    age = f"{minutes} min" if minutes else "less than a minute"
    return "Announcement preparation: " + PREPARATION[state].format(age)


def _reported(profile):
    """The state and minutes the operator running now last recorded, or None. Only while its lock is held: a record
    left by a killed operator says nothing."""
    try:
        state, minutes = _file(profile / "preparation", 32).decode("ascii").split(" ")
        return (state, int(minutes)) if state in PREPARATION else None
    except (Refused, ValueError):
        return None


class _Preparation:
    """In the running operator: follows Reticulum's own preparation of the propagation announcement, says each change
    and records it for status. It only looks: it starts, repeats and cancels nothing."""
    def __init__(self, profile, destination):
        self.path, self.destination = profile / "preparation", destination
        self.state, self.since, self.recorded = None, 0, None

    def _look(self, requested):
        # Reticulum holds this lock while it loads, computes and saves the stamp. Looked at first: once it is free, a
        # stamp that was made is there.
        busy = self.destination.stamp_generation_lock.locked()
        if self.destination.stamp is not None:
            return "prepared"
        if busy:
            return "preparing"
        # LXMF hands a request on after its delay. Then it is in Reticulum's queue until the work begins.
        due = requested + LXMF.LXMRouter.NODE_ANNOUNCE_DELAY + 5
        return "waiting" if time.monotonic() < due or RNS.Transport.stamp_queues.qsize() else "unavailable"

    def tick(self, requested):
        """requested is when the operator last asked LXMF to announce."""
        state, now = self._look(requested), time.monotonic()
        if state != self.state:
            self.state, self.since = state, now
            print(_told(state, 0))
            sys.stdout.flush()
        record = f"{state} {int((now - self.since) // 60) if state == 'preparing' else 0}"
        if record != self.recorded:  # at most once a minute while the state stays the same
            new = self.path.with_suffix(".new")
            try:
                new.write_bytes(record.encode())
                os.replace(new, self.path)
                self.recorded = record
            except OSError:
                pass  # a full disk, or status reading it on Windows: tried again at the next tick

    def close(self):
        try:
            self.path.unlink()
        except OSError:
            pass  # status ignores it once the profile's lock is free


def create(profile):
    if os.path.lexists(profile):
        raise Refused(f"{profile} already exists. create never reuses a path: choose a new one, or start the "
                      "existing profile.")
    if not profile.parent.is_dir():
        raise Refused(f"{profile.parent} does not exist.")
    os.mkdir(profile, 0o700)
    for part in ("reticulum", "lxmf", "lxmf/messagestore"):
        os.mkdir(profile / part, 0o700)
    identity = RNS.Identity()
    identity.to_file(str(profile / "identity"))
    os.chmod(profile / "identity", 0o600)
    for name, data in (("radio.config", RADIO_TEMPLATE), ("recipients", RECIPIENTS_TEMPLATE),
                       ("operator.json", MARKER)):  # the marker last: a profile without it is never started
        (profile / name).write_bytes(data)
    print(f"Created an operator profile at {profile}\nPropagation address: {_address(identity)}\n"
          "Back up the whole profile: its identity file is the operator. Then fill in radio.config and "
          "recipients, as README.md describes, and run start.")
    return 0


def status(profile):
    identity = _checked(profile)
    handle = _lock(profile)
    if handle:
        handle.close()
    stored, aside = _stored(profile)
    print(f"Operator: {'stopped' if handle else 'running'}\nPropagation address: {_address(identity)}\n"
          f"Envelopes in the store: {stored}\nFiles set aside: {aside}")
    if handle:
        print("Announcement preparation: none, the operator is stopped.")
    else:
        found = _reported(profile)
        print(_told(*found) if found else "Announcement preparation: not reported. The operator may be waiting for its "
              "yes, starting or stopping. Look at its own window.")
    return 0


def _clear(profile):
    """Remove what is left of an operator that no longer runs. Only while holding the profile's lock."""
    for name in ("stop", "announce", "preparation", "preparation.new"):
        (profile / name).unlink(missing_ok=True)


def stop(profile):
    _checked(profile)
    handle = _lock(profile)
    if handle:
        _clear(profile)
        handle.close()
        print("The operator is not running.")
        return 0
    (profile / "stop").write_bytes(b"")
    end = time.monotonic() + STOP_WAIT
    while time.monotonic() < end:
        time.sleep(0.5)
        handle = _lock(profile)
        if handle:
            _clear(profile)  # an announcement request it did not take is never made later
            handle.close()
            print("The operator stopped. Its own output says whether the radio confirmed the off request.")
            return 0
    print(f"The operator did not stop within {STOP_WAIT} seconds. Press Ctrl+C in its window.")
    return 1


def announce(profile):
    """Leave one announcement request for the operator running this profile, and say what became of it."""
    _checked(profile)
    handle = _lock(profile)
    if handle:
        handle.close()
        raise Refused("The operator is not running this profile, so nothing was announced. Start it first.")
    try:
        os.close(os.open(profile / "announce", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        print(f"An announcement request is already waiting for this operator. It requests at most one announcement "
              f"every {ANNOUNCE_GAP} seconds.")
        return 0
    end = time.monotonic() + REQUEST_WAIT
    while time.monotonic() < end:
        time.sleep(0.5)
        if not (profile / "announce").exists():
            break
    handle = _lock(profile)  # only the running operator removes the request, and only when it makes it
    if handle:
        _clear(profile)
        handle.close()
        print("The operator stopped before it announced. Nothing was announced, and the request was removed.")
        return 1
    if (profile / "announce").exists():
        print(f"The request is waiting. The operator requests at most one announcement every {ANNOUNCE_GAP} seconds, "
              "its start included, and requests this one when that time has passed. Its own output says when.")
    else:
        print("Announcement requested. LXMF sends it about 20 seconds later, through the radio's own announce "
              "limits, if the operator is still running then.")
    found = _reported(profile)
    if found and found[0] != "prepared":
        print(_told(*found))
    return 0


def _take_request(profile, router, last):
    """In the running operator: make the waiting announcement request if ANNOUNCE_GAP has passed since the last
    one. Returns the time of the last request."""
    if time.monotonic() - last < ANNOUNCE_GAP:
        return last
    try:
        (profile / "announce").unlink()  # the request is taken once, whatever follows
    except OSError:
        return last
    router.announce_propagation_node()  # LXMF queues it: a thread sends it 20 seconds later
    print("Announcement requested.")
    sys.stdout.flush()
    return time.monotonic()


def start(profile, ask=input):
    identity = _checked(profile)
    allowed = _recipients(profile)
    held = _lock(profile)  # kept until this process ends
    if not held:
        raise Refused("This profile is already running.")
    _clear(profile)  # requests made for an earlier run are never acted on, nor its preparation shown
    found = usb_profile.review(_file(profile / "radio.config", usb_profile.LIMIT), windows=os.name == "nt")
    found["node"] = usb_profile.device(found["port"]) if os.name != "nt" else found["port"]
    stored, _ = _stored(profile)
    print(usb_profile.summary(found))
    print(f"\nPropagation address: {_address(identity)}\nRecipients listed: {len(allowed)}\n"
          f"Envelopes in the store: {stored}\n\n"
          "This opens the serial port and can cause radio traffic. Frequency, bandwidth, spreading factor and "
          "coding rate must be the same on every client's radio. Disconnect Studio from this RNode first and "
          "check the antenna. A port name does not prove which radio is behind it. Once the radio is online the "
          "operator announces its propagation address after about 20 seconds and answers path requests for it. The first "
          "time, preparing that announcement can take minutes: status shows it.")
    try:
        answer = ask("Type yes to bring this radio online: ")
    except EOFError:
        answer = ""
    if answer.strip() != "yes":
        print("Nothing was started and the port was not opened.")
        return 1
    (profile / "reticulum" / "config").write_bytes(found["config"])  # Reticulum reads only the reviewed form
    _own(held)
    import app  # Linux Messenger's one radio start: no retries, an off request after a failed readback
    with app.one_attempt():
        RNS.Reticulum(configdir=str(profile / "reticulum"), loglevel=RNS.LOG_NOTICE)
    if not any(getattr(radio, "online", False) for radio in RNS.Transport.interfaces):
        print(_said(app.stand_down()))
        return 1
    router = LXMF.LXMRouter(identity=identity, storagepath=str(profile), autopeer=False, max_peers=0,
                            propagation_limit=mailbox_proof.LIMIT // 1000, sync_limit=mailbox_proof.LIMIT // 1000)
    router.offer_request = lambda *args: LXMPeer.ERROR_NO_ACCESS  # no peer may sync into this store
    aside = mailbox_proof.verify_store(router)
    mailbox_proof.enable_backup_proof(router, allowed)
    router.enable_propagation()
    if aside:
        print(f"{aside} damaged or foreign files were moved from the store to lxmf/set-aside.")
    stopping = []
    for name in ("SIGINT", "SIGTERM"):
        signal.signal(getattr(signal, name), lambda *_: stopping.append(True))
    print("Operator running. Stop it with Ctrl+C, or with the stop command and this profile.")
    sys.stdout.flush()
    last, told = time.monotonic(), False  # enable_propagation() has just requested the first announcement
    preparation = _Preparation(profile, router.propagation_destination)
    while not stopping and not app.LOST.is_set() and not (profile / "stop").exists():
        time.sleep(0.5)
        if (profile / "announce").exists():
            made = _take_request(profile, router, last)
            if made == last and not told:
                print(f"An announcement request is waiting: at most one every {ANNOUNCE_GAP} seconds.")
                sys.stdout.flush()
            last, told = made, made == last
        preparation.tick(last)
    preparation.close()
    lost, console = app.LOST.is_set(), sys.stdout
    router.exit_handler()  # saves what LXMF remembers, including the IDs it has seen
    RNS.Reticulum.exit_handler()  # closes the radio, with an off request while its port is there; mutes stdout
    _end_workers()
    (profile / "stop").unlink(missing_ok=True)
    if lost:
        print(_said(app.USB_LOST), file=console)
    elif app.LOST.is_set():
        print("Stopped. The off request could not be written to the radio: check standby on the board.", file=console)
    else:
        print("Stopped. The radio was asked to switch off. Check standby on a board with its own battery.",
              file=console)
    console.flush()
    os._exit(1 if app.LOST.is_set() else 0)  # as Reticulum exits: no thread of the radio outlives this


def _said(text):
    return text.replace("Messenger", "The operator")  # Linux Messenger's own radio texts, here for the operator


def _lacking(command):
    """What this Python lacks for the command, as text for its user, or None."""
    install = (f"Install them into the kit's venv as README.md says: {sys.executable} -m pip install --no-deps "
               f"--require-hashes -r {REPO / 'linux' / 'requirements.txt'}")
    if sys.version_info < (3, 9):
        return f"This operator needs Python 3.9 or later. This is Python {sys.version.split()[0]} at {sys.executable}."
    if MISSING is not None:
        if MISSING.name in ("RNS", "LXMF") or (MISSING.name or "").startswith(("RNS.", "LXMF.")):
            return f"This Python ({sys.executable}) lacks rns 1.6.2 and lxmf 0.9.4. " + install
        return (f"This copy of the operator is incomplete: {MISSING.name or MISSING} is missing. Extract the whole kit "
                "again.")
    if (RNS.__version__, LXMF.__version__) != ("1.6.2", "0.9.4"):
        return (f"This operator needs rns 1.6.2 and lxmf 0.9.4, as linux/requirements.txt pins them. This Python has "
                f"rns {RNS.__version__} and lxmf {LXMF.__version__}. " + install)
    if command == "start":
        try:
            import serial
        except ImportError:
            serial = None
        if getattr(serial, "__version__", None) != "3.5":
            return "start needs pyserial 3.5 for the RNode's serial port. " + install
        try:
            import tkinter  # noqa: F401  Linux Messenger's radio start, which start uses, imports it
        except ImportError:
            return ("start needs Python's Tk module (tkinter). On Debian or Ubuntu install python3-tk, on RHEL "
                    "python3-tkinter. Python from python.org on Windows includes it.")
    return None


def main(argv):
    if len(argv) != 2 or argv[0] not in COMMANDS:
        print(__doc__)
        return 2
    lacking = _lacking(argv[0])
    if lacking:
        print(lacking)
        return 2
    try:
        return globals()[argv[0]](_profile(argv[1]))
    except (Refused, usb_profile.Refused) as refusal:
        print(f"Refused: {refusal}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
