# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline synthetic interop for StudioBeaconWire, no serial, network or real credentials.

python -IB tests/beacon_wire.py --crypto /path/to/Arduino/libraries/Crypto/src
With --out /tmp/beacon_wire an executable test-only fixture is also retained.
It takes receiver_public_hex, GPS_frame_hex or '-' for stdin lines, optional via_hex.
The deterministic seed is public. Never transmit or trust the test identity.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import hmac
import json
import os
import struct
import subprocess

import RNS
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

SOURCES = ("Crypto", "BigNumberUtil", "Curve25519", "Ed25519", "SHA256", "SHA512",
           "Hash", "HKDF", "BlockCipher", "AESCommon", "AES256")
SEED = bytes(range(1, 33))  # Test vector only, must match beacon_wire.cpp
TAG = b"RNSG\x01"
APP = ("rnodestudio", "gps", "v1")


def build(src, dest, compiler):
    fixture = Path(__file__).with_suffix(".cpp").resolve()
    subprocess.run([compiler, "-std=c++11", "-O2", "-Wall", "-I"+str(src),
                    str(fixture), *(str(src/(n+".cpp")) for n in SOURCES), "-o", str(dest)],
                   check=True, cwd=dest.parent, timeout=180)


def reference(target, dest, n, frame):
    # Independently recreate the session, using Python RNS for signing and
    # key derivation, and cryptography primitives for the outbound token.
    session = RNS.Cryptography.hkdf(96, SEED, target.hash, b"Studio GPS beacon v1 session")
    sender = RNS.Identity.from_bytes(session[:64])
    payload = sender.hash + frame
    payload += sender.sign(TAG + dest + payload)
    material = RNS.Cryptography.hkdf(48, session[64:], dest, TAG + n.to_bytes(4, "big"))
    x = X25519PrivateKey.from_private_bytes(material[:32])
    peer = X25519PublicKey.from_public_bytes(target.get_public_key()[:32])
    keys = RNS.Cryptography.hkdf(64, x.exchange(peer), target.hash, None)
    iv = material[32:]
    cipher = Cipher(algorithms.AES(keys[32:]), modes.CBC(iv)).encryptor()
    token = iv + cipher.update(payload + b"\x10"*16) + cipher.finalize()
    mac = hmac.digest(keys[:32], token, "sha256")
    return sender, payload, x.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw) + token + mac


def validate(fixture):
    # Both receiver identities, all positions and every clock field are synthetic.
    targets = [RNS.Identity.from_bytes(bytes(range(i, i+64))) for i in [0, 64]]
    frames = [struct.pack(">3sBBBBBIiiiHIH", b"GPS", 1, 127, 12, 1, 0, i*29, -1234+i,
                          943+i, -16, 34, 1797361200+i, i+1) for i in range(8)]
    frames += [frames[0]]  # Repeated fix still needs an independent ephemeral key and IV.
    sender_keys = set()
    checked = 0
    for target in targets:
        public = target.get_public_key()
        dest = RNS.Destination.hash(target, *APP)
        for via in (None, bytes(range(16))):
            args = [str(fixture), public.hex(), "-"]
            if via:
                args.append(via.hex())
            result = subprocess.run(args, input="".join(f.hex()+"\n" for f in frames),
                                    text=True, stdout=subprocess.PIPE, check=True, timeout=60)
            rows = result.stdout.splitlines()
            assert len(rows) == len(frames)
            ephemerals, ivs = set(), set()
            for n, (frame, line) in enumerate(zip(frames, rows), 1):
                row = json.loads(line)
                raw = bytes.fromhex(row["packet"])
                packet = RNS.Packet(None, raw)
                assert packet.unpack()
                assert packet.hops == 0 and packet.context == RNS.Packet.NONE
                assert packet.packet_type == RNS.Packet.DATA
                assert packet.destination_type == RNS.Destination.SINGLE
                assert packet.transport_id == via
                assert packet.destination_hash == dest == bytes.fromhex(row["destination"])
                assert len(raw) == (243 if via else 227)
                assert packet.transport_type == (RNS.Transport.TRANSPORT if via else RNS.Transport.BROADCAST)
                sender, expected, token = reference(target, dest, n, frame)
                assert token == packet.data
                assert row["sender_public"] == sender.get_public_key().hex()
                assert row["receiver_public"] == public.hex()
                assert row["frame"] == frame.hex()
                sender_keys.add(row["sender_public"])
                ephemerals.add(packet.data[:32])
                ivs.add(packet.data[32:48])
                plain = target.decrypt(packet.data)
                assert plain == expected
                verifier = RNS.Identity(create_keys=False)
                verifier.load_public_key(bytes.fromhex(row["sender_public"]))
                assert plain[:16] == verifier.hash and plain[16:48] == frame
                assert verifier.validate(plain[48:], TAG + dest + plain[:48])
                assert frame not in raw
                checked += 1
            assert len(ephemerals) == len(ivs) == len(rows)
    assert len(sender_keys) == len(targets)
    # Rejection for an empty public key and for a nonzero receiver with a
    # low-order X25519 point. The fixture also checks clear and output bounds.
    for bad in (bytes(64), b"\x01"+bytes(31)+targets[0].get_public_key()[32:]):
        run = subprocess.run([str(fixture), bad.hex(), frames[0].hex()],
                             capture_output=True, timeout=10)
        assert run.returncode == 3 and not run.stdout
    return {"rns": RNS.__version__, "synthetic": True, "matched_packets": checked,
            "routes": ["direct", "configured next hop"], "invalid_receiver_refusals": 2,
            "header_sha256": hashlib.sha256((Path(__file__).resolve().parents[1] /
                                             "StudioBeaconWire.h").read_bytes()).hexdigest()}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Do not run with disabled assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crypto", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compiler", default="g++")
    args = parser.parse_args()
    with TemporaryDirectory() as d:
        exe = (args.out or Path(d)/("fixture.exe" if os.name == "nt" else "fixture")).resolve()
        build(args.crypto.resolve(), exe, args.compiler)
        print(json.dumps(validate(exe)))
