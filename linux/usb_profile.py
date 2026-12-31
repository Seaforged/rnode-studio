"""Review of the one Reticulum profile the Direct build accepts: a single RNode on a local USB serial port.

Nothing here writes, opens a serial port or starts Reticulum. The file is read with the configuration parser of
the pinned Reticulum, checked against a fixed list and written out again in one canonical form. Only those
canonical bytes are approved and handed to the engine. A refusal names a line or an option, never a value. MIT."""

import hashlib
import io
import importlib.util
import os
from pathlib import Path
import re
import stat

LIMIT = 16 * 1024  # bytes, for the file and for what is approved
RADIO = ("frequency", "bandwidth", "txpower", "spreadingfactor", "codingrate")  # must match the other radio
AIRTIME = ("airtime_limit_short", "airtime_limit_long")
# The guide as a file on this computer when there is one: beside a source tree's application, or where a package
# puts it. A refusal then names a path a person can open.
GUIDE = next((path for path in (str(Path(__file__).with_name("README.md")), "/usr/share/doc/rnode-messenger/README.md")
              if os.path.isfile(path)), "the Linux README")
TEMPLATE = f"reticulum/config needs exactly this shape: see Direct USB setup in {GUIDE}."
WHY = {  # options Reticulum knows that the template leaves out, and what to do about each
    "interface_enabled": "Keep enabled = yes alone. interface_enabled is a second name for the same switch.",
    "mode": "Remove the interface mode line. Direct uses the default mode.",
    "interface_mode": "Remove the interface mode line. Direct uses the default mode.",
    "network_name": "Remove the network name. The Android client in this preview has no such setting.",
    "networkname": "Remove the network name. The Android client in this preview has no such setting.",
    "passphrase": "Remove the passphrase line. The Android client in this preview has no such setting.",
    "pass_phrase": "Remove the passphrase line. The Android client in this preview has no such setting.",
    "discoverable": "Remove the discovery options. Direct announces only when you choose Announce.",
    "id_callsign": "Remove the callsign beacon lines. They transmit by themselves.",
    "id_interval": "Remove the callsign beacon lines. They transmit by themselves.",
    "flow_control": "Remove flow_control.",
    "outgoing": "Remove outgoing. A receive-only interface cannot answer.",
}


class Refused(Exception):
    """Why this profile is not started. The text is for the user and holds no value from the file."""


def _parser():
    """ConfigObj as the pinned Reticulum ships it, loaded by file so that Reticulum itself is not imported."""
    found = importlib.util.find_spec("RNS")
    if found is None or not found.origin:
        raise Refused("Reticulum is not installed, so the profile cannot be checked.")
    spec = importlib.util.spec_from_file_location("rnode_configobj", Path(found.origin).parent / "vendor/configobj.py")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except OSError:
        raise Refused("Reticulum's configuration parser is missing, so the profile cannot be checked.") from None
    return module


def _line(lines, key):
    """Where an option stands, so a refusal can point at it without repeating it."""
    for number, text in enumerate(lines, 1):
        if re.match(r"\s*" + re.escape(key) + r"\s*=", text):
            return f"Line {number}: "
    return ""


def _number(section, key, low, high, unit, lines):
    value = section[key]
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,10}", value) or not low <= int(value) <= high:
        raise Refused(f"{_line(lines, key)}{key} must be a whole number from {low} to {high}{unit}.")
    return int(value)


def review(data, windows=False):
    """The settings in these bytes, with the canonical configuration as settings["config"]. Raises Refused.
    windows: the port is a Windows COM port, for the mailbox operator. Messenger itself runs on Linux only."""
    if type(data) is not bytes or not data or len(data) > LIMIT:
        raise Refused(f"reticulum/config must be a file of 1 to {LIMIT} bytes.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("reticulum/config must be plain UTF-8 text.") from None
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text) or "\ufeff" in text:
        raise Refused("reticulum/config must be plain text without control characters.")
    lines = text.split("\n")
    configobj = _parser()
    try:
        # ConfigObj(path) splits the file as binary lines. Unicode splitlines
        # can turn the tail of a comment into a setting the file never enabled.
        parsed = configobj.ConfigObj(io.BytesIO(data).readlines(), raise_errors=True, interpolation=False)
    except configobj.DuplicateError as error:
        raise Refused(f"Line {error.line_number}: this option or section appears twice. Keep one.") from None
    except configobj.ConfigObjError as error:
        raise Refused(f"Line {error.line_number}: this line is not valid Reticulum configuration.") from None
    return _checked(parsed, lines, windows)


def _literal_settings(section):
    # Even a reference that happens to resolve is not an explicit setting.
    if any(isinstance(value, str) and "%(" in value for value in section.values()):
        raise Refused("reticulum/config must not use % references. Write each value out.")


def _checked(parsed, lines, windows=False):
    if sorted(parsed) != ["interfaces", "reticulum"] or not all(isinstance(parsed[k], dict) for k in parsed):
        raise Refused("The file may hold only [reticulum] and [interfaces], each once and nothing outside them. "
                      + TEMPLATE)
    core = parsed["reticulum"]
    _literal_settings(core)
    for key in core:
        if key not in ("share_instance", "enable_transport"):
            raise Refused(f"{_line(lines, key)}[reticulum] may hold only share_instance = no and "
                          "enable_transport = no. Remove this line.")
    for key in ("share_instance", "enable_transport"):
        # Left out, Reticulum shares this instance with other programs. The template says no in so many words.
        if key not in core or not isinstance(core[key], str) or core[key].lower() not in ("no", "false", "off", "0"):
            raise Refused(f"{_line(lines, key)}[reticulum] must say {key} = no.")
    interfaces = parsed["interfaces"]
    if len(interfaces) != 1 or not all(isinstance(value, dict) for value in interfaces.values()):
        raise Refused("[interfaces] must hold exactly one interface, the RNode on USB, and nothing else. Remove or "
                      "move the others. The Private build accepts profiles with several interfaces.")
    name, = interfaces
    radio = interfaces[name]
    _literal_settings(radio)
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,46}[A-Za-z0-9._-])?", name):
        raise Refused("Name the interface with up to 48 letters, digits, spaces, dots, dashes or underscores.")
    for key in radio:
        if isinstance(radio[key], dict):
            raise Refused("The interface must not hold a section of its own. Remove the lines in [[[ ]]] below it.")
        if key not in ("type", "enabled", "port") + RADIO + AIRTIME:
            raise Refused(_line(lines, key) + WHY.get(key, "this option is outside the Direct USB template. "
                                                           "Remove it."))
    for key in ("type", "enabled", "port") + RADIO:
        if key not in radio:
            raise Refused(f"The interface needs a {key} line. Nothing is assumed for a radio.")
    if radio["type"] != "RNodeInterface":
        raise Refused(_line(lines, "type") + "the interface type must be RNodeInterface.")
    if not isinstance(radio["enabled"], str) or radio["enabled"].lower() not in ("yes", "true", "on", "1"):
        raise Refused(_line(lines, "enabled") + "say enabled = yes when you are ready to use this radio.")
    port = radio["port"]
    if windows:
        if not isinstance(port, str) or not re.fullmatch(r"COM[1-9][0-9]{0,2}", port):
            raise Refused(_line(lines, "port") + "port must be the COM port of this computer's RNode, such as COM5. "
                          "Network and Bluetooth addresses are not accepted here.")
    elif (not isinstance(port, str) or not re.fullmatch(r"/dev/[A-Za-z0-9._:+/-]{1,200}", port)
            or any(part in ("", ".", "..") for part in port.split("/")[2:])):
        raise Refused(_line(lines, "port") + "port must be the serial device of this computer, such as a name "
                      "under /dev/serial/by-id. Network and Bluetooth addresses are not accepted here.")
    frequency = _number(radio, "frequency", 863000000, 928000000, " Hz", lines)
    if 870000000 < frequency < 902000000:
        raise Refused(_line(lines, "frequency") + "frequency must be 863000000 to 870000000 or 902000000 to "
                      "928000000 Hz, as the Android client accepts.")
    found = dict(name=name, port=port, frequency=frequency,
                 bandwidth=_number(radio, "bandwidth", 125000, 500000, " Hz", lines),
                 txpower=_number(radio, "txpower", 13, 14, " dBm, as the Android client accepts", lines),
                 spreadingfactor=_number(radio, "spreadingfactor", 7, 12, "", lines),
                 codingrate=_number(radio, "codingrate", 5, 8, "", lines))
    if found["bandwidth"] not in (125000, 250000, 500000):
        raise Refused(_line(lines, "bandwidth") + "bandwidth must be 125000, 250000 or 500000 Hz.")
    for key in AIRTIME:
        if key in radio:
            if not isinstance(radio[key], str) or not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3})?", radio[key]) or (
                    float(radio[key]) > 100):
                raise Refused(_line(lines, key) + key + " must be a percentage from 0 to 100.")
            value = float(radio[key])
            if int(value * 100) / 100 != value:
                raise Refused(_line(lines, key) + "The radio driver cannot send this " + key
                              + " value exactly. Choose an exact percentage in hundredths and review it again.")
            found[key] = radio[key]
    out = ["[reticulum]", "share_instance = no", "enable_transport = no", "[interfaces]", f"[[{name}]]",
           "type = RNodeInterface", "enabled = yes"]
    out += [f"{key} = {found[key]}" for key in ("port",) + RADIO + AIRTIME if key in found]
    found["config"] = ("\n".join(out) + "\n").encode("ascii")
    return found


def read(profile):
    """The bytes of reticulum/config in a profile only this user can change. Raises Refused."""
    folder = Path(profile)
    try:
        if ".." in folder.parts or any(parent.is_symlink() for parent in folder.parents):
            # The engine refuses such a path after the question. Say so before it, with what to do.
            raise Refused("The path to the profile passes through a link or '..'. Set XDG_DATA_HOME to a folder of "
                          "your own that is reached without either, then start Messenger again.")
        for part in (folder, folder / "reticulum"):
            mode = part.lstat()
            if not stat.S_ISDIR(mode.st_mode):
                raise Refused("The profile and its reticulum folder must be real folders, not links.")
        top = folder.lstat()
        if top.st_uid != os.getuid() or mode.st_uid != os.getuid() or top.st_mode & 0o077:
            raise Refused("The profile must belong to you with mode 0700. Run: chmod 700 on the profile folder.")
        handle = os.open(folder / "reticulum" / "config", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                raise OSError
            with os.fdopen(handle, "rb", closefd=False) as source:
                return source.read(LIMIT + 1)
        finally:
            os.close(handle)
    except OSError:
        raise Refused("Cannot read reticulum/config in the profile. Create it as an ordinary file of your own, as "
                      f"{GUIDE} describes.") from None


def holders(node, proc="/proc"):
    """Other processes of this user that have the device open now, as (pid, name). Best effort: it cannot see
    another user's programs, and a program can open the port a moment later."""
    found = []
    for entry in Path(proc).glob("[0-9]*/fd/*"):
        try:
            pid = int(entry.parts[-3])
            if pid != os.getpid() and os.readlink(entry) == node:
                name = (entry.parents[1] / "comm").read_text(errors="replace").strip()[:32]
                if (pid, name) not in found:
                    found.append((pid, name))
        except (OSError, ValueError):
            continue
    return found


def device(port):
    """The device node this port names now. Raises Refused unless this user can open it and nobody else has."""
    try:
        found = os.stat(port)  # through a link under /dev/serial/by-id to the device itself
        node = os.path.realpath(port)
        # A character device can be a sink or random source. Check the
        # kernel's terminal registration without opening the port. A devpts
        # slave has no per-port sysfs entry and works for local simulators.
        dev = f"{os.major(found.st_rdev)}:{os.minor(found.st_rdev)}"
        tty = os.path.realpath(f"/sys/dev/char/{dev}/subsystem") == "/sys/class/tty"
        if (not stat.S_ISCHR(found.st_mode) or not node.startswith("/dev/")
                or not (tty or re.fullmatch(r"/dev/pts/[0-9]+", node))):
            raise Refused(f"{port} is not a serial device. Check the port line against ls -l /dev/serial/by-id.")
    except OSError:
        raise Refused(f"There is no device at {port} now. Plug in the RNode and check the name with "
                      "ls -l /dev/serial/by-id.") from None
    if not os.access(node, os.R_OK | os.W_OK):
        raise Refused(f"Your user may not open {node}. Add yourself to the group that ls -l shows for it (dialout "
                      "on Debian, Ubuntu and RHEL), then log out and in again. Do not run Messenger as root.")
    busy = holders(node)
    if busy:
        raise Refused(f"{node} is open in another program ({', '.join(f'{n} {p}' for p, n in busy)}). Disconnect "
                      "in Studio and close its tab, or close that program, then try again.")
    return node


def inspect(profile):
    """Everything checked for one profile, as it is now: the settings, their canonical bytes and the device."""
    # Bind the exact source and its canonical form to the same bounded read.
    data = read(profile)
    found = review(data)
    found["source_digest"] = hashlib.sha256(data).digest()
    found["node"] = device(found["port"])
    return found


def summary(found):
    """What the user approves, in full. These are the only settings the engine is given."""
    lines = [f"Interface: {found['name']} (RNode on USB)",
             f"Serial port: {found['port']}" + (f"\n  now {found['node']}" if found["node"] != found["port"] else ""),
             f"Frequency: {found['frequency']} Hz", f"Bandwidth: {found['bandwidth']} Hz",
             f"Spreading factor: {found['spreadingfactor']}", f"Coding rate: 4/{found['codingrate']}",
             f"Transmit power: {found['txpower']} dBm"]
    lines += [f"Airtime limit, {key.rsplit('_', 1)[1]}: {found[key]} %" for key in AIRTIME if key in found]
    return "\n".join(lines + ["Shared instance: no", "Transport: no"])
