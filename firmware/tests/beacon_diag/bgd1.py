# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference host decoder for the prototype BGD1 sender summary. Standard library only.

request() builds the 13-byte read for native USB KISS command 0x77. decode() takes the
complete reply frame. An image without BGD1 never replies, so treat a timeout as
"unsupported or unavailable", never as an empty session.
"""
import struct

FEND, FESC, TFEND, TFESC, CMD = 0xC0, 0xDB, 0xDC, 0xDD, 0x77
STATES = ("none since boot", "prepared", "running", "ended")
REASONS = {1: "lease expired", 2: "preparation expired", 3: "USB stop", 4: "button",
           5: "radio offline", 6: "control conflict",
           7: "host command, radio stop, disconnect or sleep", 8: "encoder failure",
           9: "key setup failed"}
FIELDS = ("seconds", "first_fix", "last_fix", "fresh_epochs", "longest_gap", "encodes",
          "handoffs", "aged_out", "withdrawn", "longest_wait_ms", "tx_confirmed", "tx_failed")


def _escape(data):
    out = bytearray()
    for b in data:
        out += bytes((FESC, TFEND if b == FEND else TFESC)) if b in (FEND, FESC) else bytes((b,))
    return bytes(out)


def request(nonce, serial):
    """Frame a BGD1 read. nonce: 4 fresh random bytes. serial: the 4 EEPROM serial bytes."""
    if len(nonce) != 4 or len(serial) != 4:
        raise ValueError("nonce and serial are 4 bytes each")
    return bytes((FEND, CMD)) + _escape(b"BGD1\x01" + nonce + serial) + bytes((FEND,))


def unframe(frame):
    if len(frame) < 4 or frame[0] != FEND or frame[1] != CMD or frame[-1] != FEND:
        raise ValueError("not a complete KISS 0x77 frame")
    out, body = bytearray(), iter(frame[2:-1])
    for b in body:
        if b == FEND:
            raise ValueError("frame boundary inside payload")
        if b == FESC:
            b = {TFEND: FEND, TFESC: FESC}.get(next(body, None))
            if b is None:
                raise ValueError("invalid escape")
        out.append(b)
    return bytes(out)


def decode(frame, nonce=None, serial=None, session=None):
    """Decode one reply. Optional nonce/serial must match the request. session is the
    4-byte nonce of the host's own BGS1 prepare; it classifies the record."""
    p = unframe(frame)
    if len(p) != 49 or p[:4] != b"BGD1":
        raise ValueError("not a 49-byte BGD1 reply")
    if (nonce is not None and p[5:9] != nonce) or (serial is not None and p[9:13] != serial):
        raise ValueError("reply belongs to another request or board")
    if p[13] == 1:
        return {"result": "refused"}  # the echoed operation was not a v1 read
    if p[13] != 0 or p[4] != 1 or p[14] > 3 or p[24] & 0xF0:
        raise ValueError("unknown result, operation, state or flags")
    state, reason, tag = p[14], p[15], p[16:20]
    out = {"result": "ok", "state": STATES[state], "tag": tag.hex(),
           "reason": REASONS.get(reason, "unknown") if state == 3 else None,
           "uptime_ms": struct.unpack(">I", p[20:24])[0],
           "started": bool(p[24] & 1), "fix_now": bool(p[24] & 2),
           "queued": bool(p[24] & 4), "dropped_at_end": bool(p[24] & 8)}
    values = struct.unpack(">12H", p[25:49])
    out.update(zip(FIELDS, values))
    for key in ("first_fix", "last_fix"):
        out[key] = None if out[key] == 0xFFFF else out[key]
    if session is not None:
        # The record lives in RAM until the next accepted prepare. An empty record
        # after your prepare means the board restarted and the summary is lost.
        out["record"] = ("no session since boot" if state == 0 else
                         "this session" if tag == session else "another session")
    # Every encode ends in exactly one bucket; every handoff gets one completion.
    out["accounting_ok"] = (
        out["encodes"] == out["handoffs"] + out["aged_out"] + out["withdrawn"] +
        out["queued"] + out["dropped_at_end"] + (state == 3 and reason == 8) and
        out["handoffs"] == out["tx_confirmed"] + out["tx_failed"])
    return out
