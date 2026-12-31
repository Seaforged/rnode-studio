"""Pure review of the bounded configuration accepted by the Transport host.

One localhost TCP server, one USB RNode, or one of each. Only the canonical
bytes returned here may be handed to Reticulum. Import and review do not start
Reticulum, import its runtime, open a device or socket, or write a file. MIT.
"""
import importlib.util
import io
import os
from pathlib import Path
import re

LIMIT = 16 * 1024
HOST = "127.0.0.1"
NAME = r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,46}[A-Za-z0-9._-])?"
RADIO = ("frequency", "bandwidth", "txpower", "spreadingfactor", "codingrate")
AIRTIME = ("airtime_limit_short", "airtime_limit_long")
TCP_FIELDS = ("type", "enabled", "listen_ip", "listen_port")
RADIO_FIELDS = ("type", "enabled", "port") + RADIO
WHY = {
    "port": "Name the port with listen_port only.",
    "device": "Remove device. Use the reviewed interface's explicit port field.",
    "prefer_ipv6": "Remove prefer_ipv6. The listener uses 127.0.0.1 only.",
    "interface_enabled": "Keep enabled = yes alone. interface_enabled is a second name for the same switch.",
    "mode": "Remove the interface mode line. The relay uses Reticulum's default mode.",
    "interface_mode": "Remove the interface mode line. The relay uses Reticulum's default mode.",
    "network_name": "Remove the network name. This version has no interface access codes.",
    "networkname": "Remove the network name. This version has no interface access codes.",
    "passphrase": "Remove the passphrase. This version has no interface access codes.",
    "pass_phrase": "Remove the passphrase. This version has no interface access codes.",
    "ifac_size": "Remove ifac_size. This version has no interface access codes.",
    "discoverable": "Remove the discovery options. The relay never publishes its interface.",
    "id_callsign": "Remove the callsign beacon lines. They transmit by themselves.",
    "id_interval": "Remove the callsign beacon lines. They transmit by themselves.",
    "flow_control": "Remove flow_control.",
    "i2p_tunneled": "Remove i2p_tunneled.",
    "kiss_framing": "Remove kiss_framing.",
    "outgoing": "Remove outgoing. A relay that cannot send forwards nothing.",
}


class Refused(Exception):
    """A value-free reason why these bytes cannot be used."""


def _parser():
    """Load the pinned installation's ConfigObj file without importing RNS."""
    found = importlib.util.find_spec("RNS")
    if found is None or not found.origin:
        raise Refused("Reticulum is not installed, so the configuration cannot be checked.")
    spec = importlib.util.spec_from_file_location(
        "rnode_host_configobj", Path(found.origin).parent / "vendor/configobj.py")
    if spec is None or spec.loader is None:
        raise Refused("Reticulum's configuration parser is missing, so the configuration cannot be checked.")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except OSError:
        raise Refused("Reticulum's configuration parser is missing, so the configuration cannot be checked.") from None
    return module


def _line(lines, key):
    for number, text in enumerate(lines, 1):
        if re.match(r"\s*" + re.escape(key) + r"\s*=", text):
            return f"Line {number}: "
    return ""


def _literal(section):
    if any(isinstance(value, str) and "%(" in value for value in section.values()):
        raise Refused("interface.config must not use % references. Write each value out.")


def _enabled(section, lines):
    if not isinstance(section["enabled"], str) or section["enabled"].lower() not in ("yes", "true", "on", "1"):
        raise Refused(_line(lines, "enabled") + "say enabled = yes when you are ready to use this interface.")


def _number(section, key, low, high, unit, lines):
    value = section[key]
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,10}", value) or not low <= int(value) <= high:
        raise Refused(f"{_line(lines, key)}{key} must be a whole number from {low} to {high}{unit}.")
    return int(value)


def _radio(name, section, lines, windows):
    port = section["port"]
    if windows:
        if not isinstance(port, str) or not re.fullmatch(r"COM[1-9][0-9]{0,2}", port):
            raise Refused(_line(lines, "port") + "port must be this computer's USB RNode COM port. "
                          "Network and Bluetooth addresses are not accepted here.")
    elif (not isinstance(port, str) or not re.fullmatch(r"/dev/[A-Za-z0-9._:+/-]{1,200}", port)
          or any(part in ("", ".", "..") for part in port.split("/")[2:])):
        raise Refused(_line(lines, "port") + "port must be this computer's serial device under /dev/. "
                      "Network and Bluetooth addresses are not accepted here.")
    frequency = _number(section, "frequency", 863000000, 928000000, " Hz", lines)
    if 870000000 < frequency < 902000000:
        raise Refused(_line(lines, "frequency") + "frequency must be 863000000 to 870000000 or "
                      "902000000 to 928000000 Hz.")
    found = dict(name=name, port=port, frequency=frequency,
                 bandwidth=_number(section, "bandwidth", 125000, 500000, " Hz", lines),
                 txpower=_number(section, "txpower", 13, 14, " dBm", lines),
                 spreadingfactor=_number(section, "spreadingfactor", 7, 12, "", lines),
                 codingrate=_number(section, "codingrate", 5, 8, "", lines))
    if found["bandwidth"] not in (125000, 250000, 500000):
        raise Refused(_line(lines, "bandwidth") + "bandwidth must be 125000, 250000 or 500000 Hz.")
    for key in AIRTIME:
        if key in section:
            value = section[key]
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3})?", value) or float(value) > 100:
                raise Refused(_line(lines, key) + key + " must be a percentage from 0 to 100.")
            # Match usb_profile.py and the pinned driver's float-to-integer
            # conversion. Never approve a percentage the driver truncates.
            if int(float(value) * 100) / 100 != float(value):
                raise Refused(_line(lines, key) + "The radio driver cannot send this " + key
                              + " value exactly. Choose an exact percentage in hundredths and review it again.")
            found[key] = value
    return found


def review(data, windows=(os.name == "nt")):
    """Return name/port aliases, radio/server settings and canonical config bytes.

    name and port retain the TCP-only caller's meaning when a server is present.
    For RNode-only profiles name is the radio name and port is None; the serial
    device is radio["port"]. This function does not test or open that device.
    """
    if type(data) is not bytes or not data or len(data) > LIMIT:
        raise Refused(f"interface.config must be a file of 1 to {LIMIT} bytes.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("interface.config must be plain UTF-8 text.") from None
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text) or "\ufeff" in text:
        raise Refused("interface.config must be plain text without control characters.")
    lines = text.split("\n")
    configobj = _parser()
    try:
        parsed = configobj.ConfigObj(io.BytesIO(data).readlines(), raise_errors=True, interpolation=False)
    except configobj.DuplicateError as error:
        raise Refused(f"Line {error.line_number}: this option or section appears twice. Keep one.") from None
    except configobj.ConfigObjError as error:
        raise Refused(f"Line {error.line_number}: this line is not valid Reticulum configuration.") from None
    if sorted(parsed) != ["interfaces", "reticulum"] or not all(isinstance(parsed[key], dict) for key in parsed):
        raise Refused("The file may hold only [reticulum] and [interfaces], each once and nothing outside them.")
    core = parsed["reticulum"]
    _literal(core)
    for key in core:
        if key not in ("share_instance", "enable_transport"):
            raise Refused(_line(lines, key) + "[reticulum] may hold only share_instance = no and "
                          "enable_transport = yes. Remove this line.")
    for key, choices, required in (("share_instance", ("no", "false", "off", "0"), "no"),
                                   ("enable_transport", ("yes", "true", "on", "1"), "yes")):
        if not isinstance(core.get(key), str) or core[key].lower() not in choices:
            raise Refused(_line(lines, key) + f"[reticulum] must say {key} = {required}.")
    interfaces = parsed["interfaces"]
    if not 1 <= len(interfaces) <= 2 or not all(isinstance(value, dict) for value in interfaces.values()):
        raise Refused("[interfaces] must hold exactly one interface, or one of each supported type, and nothing else.")
    radio = server = None
    for name, section in interfaces.items():
        if not re.fullmatch(NAME, name):
            raise Refused("Name the interface with up to 48 letters, digits, spaces, dots, dashes or underscores.")
        _literal(section)
        if any(isinstance(value, dict) for value in section.values()):
            raise Refused("The interface must not hold a section of its own. Remove the lines in [[[ ]]] below it.")
        kind = section.get("type")
        if kind not in ("RNodeInterface", "TCPServerInterface"):
            raise Refused(_line(lines, "type") + "the interface type must be TCPServerInterface or RNodeInterface.")
        if (kind == "RNodeInterface" and radio is not None) or (kind == "TCPServerInterface" and server is not None):
            raise Refused("[interfaces] must hold exactly one interface of each type at most. Remove the extra interface.")
        if kind == "RNodeInterface" and "port" not in section and {"listen_ip", "listen_port"} <= set(section):
            raise Refused(_line(lines, "type") + "cannot run Transport on an RNode with TCP listener fields. "
                          "Give the explicit USB radio settings instead.")
        required = RADIO_FIELDS if kind == "RNodeInterface" else TCP_FIELDS
        allowed = required + AIRTIME if kind == "RNodeInterface" else required
        for key in section:
            if key not in allowed:
                why = WHY.get(key, "this option is outside the relay's template. Remove it.")
                if kind == "TCPServerInterface" and key in ("device", "prefer_ipv6"):
                    why = f"Remove {key}. The relay listens on {HOST} only."
                raise Refused(_line(lines, key) + why)
        for key in required:
            if key not in section:
                raise Refused(f"The interface needs a {key} line. Nothing is assumed.")
        _enabled(section, lines)
        if kind == "RNodeInterface":
            radio = _radio(name, section, lines, windows)
        else:
            if section["listen_ip"] != HOST:
                raise Refused(_line(lines, "listen_ip") + f"listen_ip must be {HOST}. Any other address could accept "
                              "connections from other computers, which this version does not offer.")
            port = section["listen_port"]
            if not isinstance(port, str) or not re.fullmatch(r"[0-9]{4,5}", port) or not 1024 <= int(port) <= 65535:
                raise Refused(_line(lines, "listen_port") + "listen_port must be a whole number from 1024 to 65535.")
            server = dict(name=name, port=int(port))
    out = ["[reticulum]", "share_instance = no", "enable_transport = yes", "[interfaces]"]
    if radio is not None:
        out += [f"[[{radio['name']}]]", "type = RNodeInterface", "enabled = yes"]
        out += [f"{key} = {radio[key]}" for key in ("port",) + RADIO + AIRTIME if key in radio]
    if server is not None:
        out += [f"[[{server['name']}]]", "type = TCPServerInterface", "enabled = yes",
                f"listen_ip = {HOST}", f"listen_port = {server['port']}"]
    return dict(name=server["name"] if server else radio["name"], port=server["port"] if server else None,
                config=("\n".join(out) + "\n").encode("ascii"), radio=radio, server=server)
