# SPDX-License-Identifier: GPL-3.0-or-later
"""Host checks for the prototype BGD1 sender diagnostics. No board, serial port or radio.

From the firmware directory:
  python -IB tests/beacon_diag/run.py --crypto /path/to/Arduino/libraries/Crypto/src
Optional --baseline DIR, a pristine RNode_Firmware directory (for example from
git archive of the base revision), also builds the legacy transcript from it and
requires its BGD1 probes to stay unanswered. --out DIR keeps the transcripts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
FIRMWARE = HERE.parents[1] / "RNode_Firmware"
sys.path.insert(0, str(HERE))
import bgd1  # noqa: E402

SOURCES = ("Crypto", "BigNumberUtil", "Curve25519", "Ed25519", "SHA256", "SHA512",
           "Hash", "HKDF", "BlockCipher", "AESCommon", "AES256")
CONFIGS = {"plain": [], "relay": ["-DSTUDIO_RELAY=1"]}
# SHA-256 of legacy_transcript.cpp output from base a7bc94effa06d336aac7b9a8937dbe964e4dd776.
PINNED = {"plain": "3a870c92234712e6ded2dce9c119af93712995be01db1c36d54d0284fe087e53", "relay": "17f011e3f1efb5d174f8515a77a496bd0b8c8ef4797f3117c18e8675f9745123"}
PROBE = (b"\x11\x22\x33\x44", b"\x00\x00\x00\x04")


def run(args, **kw):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, timeout=600, **kw).stdout


def build(cxx, source, tree, crypto, objects, out, flags):
    exe = out.with_suffix(".exe") if os.name == "nt" else out
    run([cxx, "-std=c++11", "-Wall", "-Wextra", "-Werror", "-O2", *flags, f"-I{tree}",
         f"-I{crypto}", str(HERE / source), *map(str, objects), "-o", str(exe)])
    return exe


def decoder_rejects(frame):
    good = bytes.fromhex(frame)  # an ended record
    for bad in (good[:-1], good[:-2] + good[-1:], good[:2] + b"\xdb\x00" + good[2:],
                good.replace(b"BGD1", b"BGS1", 1)):
        try:
            bgd1.decode(bad)
        except ValueError:
            continue
        raise AssertionError(f"decoder accepted {bad.hex()}")
    try:
        bgd1.decode(good, nonce=b"\0\0\0\0")
    except ValueError:
        pass
    else:
        raise AssertionError("decoder accepted another request's reply")
    payload = bytearray(bgd1.unframe(good))
    payload[15] = 0xFF  # an undefined end reason must decode as unknown
    assert bgd1.decode(bytes((0xC0, 0x77)) + bgd1._escape(payload) + b"\xc0")["reason"] == "unknown"
    assert bgd1.request(*PROBE) == bytes.fromhex("c07742474431011122334400000004c0")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--crypto", type=Path, required=True, help="Arduino Crypto 0.4.0 src directory")
    parser.add_argument("--baseline", type=Path, help="pristine RNode_Firmware directory")
    parser.add_argument("--out", type=Path, help="keep transcripts here")
    parser.add_argument("--cxx", default="g++")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        objects = []
        for name in SOURCES:  # third-party sources, so no -Werror
            objects.append(tmp / f"{name}.o")
            run([args.cxx, "-std=c++11", "-O2", f"-I{args.crypto}", "-c",
                 str(args.crypto / f"{name}.cpp"), "-o", str(objects[-1])])

        frames = {}
        for config, flags in CONFIGS.items():
            out = run([build(args.cxx, "diag_test.cpp", FIRMWARE, args.crypto, objects, tmp / f"diag-{config}", flags)])
            for line in out.splitlines():
                if line.startswith("FIXTURE "):
                    _, name, frame = line.split()
                    frames.setdefault(name, set()).add(frame)
            print(f"diag_test {config}: {out.splitlines()[-1]}")
        cases = json.loads((HERE / "bgd1_fixture.json").read_text(encoding="utf-8"))["cases"]
        assert set(frames) == {c["name"] for c in cases}, "fixture names"
        for case in cases:
            assert frames[case["name"]] == {case["frame"]}, f"firmware frame changed: {case['name']}"
            session = bytes.fromhex(case["session"]) if case["session"] else None
            got = bgd1.decode(bytes.fromhex(case["frame"]), session=session)
            assert got == case["expect"], f"{case['name']}: {got}"
        decoder_rejects(next(c["frame"] for c in cases if c["name"] == "expired_no_fix"))
        print(f"fixture: {len(cases)} firmware frames match and decode as expected")

        trees = {"patched": FIRMWARE}
        if args.baseline:
            trees["baseline"] = args.baseline.resolve()
        for config, flags in CONFIGS.items():
            digests, probes = set(), 0
            for tree, path in trees.items():
                for probe in ([], ["-DPROBE_BGD1=1"]):
                    exe = build(args.cxx, "legacy_transcript.cpp", path, args.crypto, objects,
                                tmp / f"legacy-{config}-{tree}-{len(probe)}", flags + probe)
                    lines = run([exe]).splitlines()
                    legacy = "\n".join(l for l in lines if not l.startswith("# ")) + "\n"
                    for reply in (l[2:] for l in lines if l.startswith("# ")):
                        probes += 1
                        if tree == "baseline":
                            assert reply == "-", "the base image answered BGD1"
                        else:
                            assert bgd1.decode(bytes.fromhex(reply), *PROBE)["accounting_ok"], reply
                    digests.add(hashlib.sha256(legacy.encode()).hexdigest())
                    if args.out:
                        args.out.mkdir(parents=True, exist_ok=True)
                        (args.out / f"legacy-{config}-{tree}{'-probed' if probe else ''}.txt").write_bytes(
                            ("\n".join(lines) + "\n").encode())  # LF, so the unprobed files hash to PINNED
            assert digests == {PINNED[config]}, f"legacy transcript {config} differs: {digests}"
            rows = [l.split() for l in legacy.splitlines()]
            # Escaping keeps 0xC0 out of payloads, so two per frame.
            frames = sum(bytes.fromhex(r[2]).count(0xC0) // 2 for r in rows if r[0] in ("usb", "raw") and r[2] != "-")
            sent = sum(r[0] == "take" and r[2] != "0" for r in rows)
            print(f"legacy {config}: {len(rows)} lines, {frames} USB reply frames, {sent} modem handoffs, "
                  f"identical across {2 * len(trees)} builds; {probes} BGD1 probes; sha256 {PINNED[config]}")
    print("PASS")


if __name__ == "__main__":
    main()
