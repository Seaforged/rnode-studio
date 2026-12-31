"""Recipe for the private Transport network kit: the host, its TCP test participant and the source files they
load, as committed in one git commit, in one zip with a manifest and a SHA-256 receipt.

    python -IB transport-relay/kit.py OUTPUT_FOLDER [COMMIT]

COMMIT is a full commit ID. Without it, HEAD is resolved once and that ID is used. The recipe reads the files named
in FILES from that commit's objects and nothing from the working tree or the index. It downloads, installs and
signs nothing. The zip and its receipt are named after the commit and are never overwritten: if either exists,
nothing is written. If a write fails, nothing is removed: the message names what this run created, and that is
not a kit. Members are stored uncompressed, so the bytes do not depend on a compression library.

The kit holds no venv, wheel, firmware, app, test, profile, identity, store or log. It is that commit's source in
another shape. Building one qualifies nothing. The frozen e669 kits have separate attended Windows results in
docs/validation/installed-kit77-field/RESULTS.md; they do not qualify another build. MIT."""
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "rnode-transport-network-dev-"
# Everything the two programs load from this repository, what their guides install from, and the notices.
FILES = (
    # The host: both launchers, the program and the three modules it imports from its own folder.
    "transport-relay/README.md",
    "transport-relay/relay.bat",
    "transport-relay/relay.sh",
    "transport-relay/setup_windows.py",  # offline Windows setup/check, with its batch entry point
    "transport-relay/setup-windows.bat",
    "transport-relay/transport_relay.py",
    "transport-relay/topology_status.py",  # imported when the program loads
    "transport-relay/host_config.py",  # imported at every review of interface.config
    "transport-relay/rnode_guard.py",  # imported after yes, for a USB RNode
    # The participant and Messenger's engine, which it loads from ../../messenger. The engine imports the
    # standard library, RNS and LXMF, and none of the mailbox modules beside it.
    "transport-relay/radio-client/README.md",
    "transport-relay/radio-client/radio_client.py",
    "messenger/messenger.py",
    "docs/network-quickstart.md",  # the walkthrough with a phone and two radios
    "docs/network-kit-quickstart.md",  # shared standalone operator guides, also in Studio
    "docs/network-kit-handoff.md",
    "docs/network-kit-field.md",  # field limits and the remaining physical qualification steps
    "linux/requirements.txt",  # the three pins of the programs themselves
    "transport-relay/requirements-windows.txt",  # the complete lock for Windows, CPython 3.11, 64-bit
    "LICENSE",
    # Terms of what the requirements install. configobj and i2plib come inside the rns wheel.
    "linux/notices/rns.txt",
    "linux/notices/lxmf.txt",
    "linux/notices/configobj.txt",
    "linux/notices/i2plib.txt",
    "linux/notices/pyserial.txt",
    # Terms of what the Windows lock adds, from the license files inside those three wheels.
    "transport-relay/notices/cryptography.txt",
    "transport-relay/notices/cffi.txt",
    "transport-relay/notices/pycparser.txt",
)
CRLF = (".bat",)  # as .gitattributes checks them out
ID = "[0-9a-f]{40}|[0-9a-f]{64}"


def git(root, *args):
    # Objects as stored: a replacement ref never stands in for a committed one.
    return subprocess.run(["git", "--no-replace-objects", "-C", str(root), *args],
                          check=True, capture_output=True).stdout


def members(root, full):
    """The listed files of that commit as {path: (bytes, mode)}, or SystemExit naming the one that is not there
    as an ordinary file."""
    files = {}
    for path in FILES:
        entry, _, name = git(root, "ls-tree", "-z", full, "--", path).rstrip(b"\0").partition(b"\t")
        fields = entry.split()
        if (len(fields) != 3 or fields[0] not in (b"100644", b"100755") or fields[1] != b"blob"
                or name != path.encode()):  # absent, a folder, a link or a submodule
            raise SystemExit(f"{path} is not an ordinary file in {full}. Nothing was written.")
        data = git(root, "cat-file", "blob", fields[2].decode())
        kind = "sha1" if len(fields[2]) == 40 else "sha256"
        if hashlib.new(kind, b"blob %d\0" % len(data) + data).hexdigest().encode() != fields[2]:
            raise SystemExit(f"{path} was not read as {full} names it. Nothing was written.")
        if path.endswith(CRLF):
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        files[path] = (data, 0o755 if path.endswith(".sh") else 0o644)
    return files


def manifest(name, full, files):
    return "\n".join([
        "RNode Transport network kit: private development kit",
        f"Kit: {name}",
        f"Source commit: {full}",
        "Made by transport-relay/kit.py from that commit's committed files, as listed below. Nothing came from a",
        "working tree, a download or a build, and nothing is signed.",
        "",
        "Contents: the Transport host (transport-relay), its TCP test participant (transport-relay/radio-client),",
        "Messenger's engine, which the participant loads (messenger/messenger.py), the pinned requirements, the Windows",
        "setup helper, six guides and the notices. Begin with docs/network-kit-handoff.md, then",
        "docs/network-kit-quickstart.md for separately extracted Windows kits.",
        "The host-only guide is transport-relay/README.md. Run its commands from this",
        "folder. A link in a guide that leaves the files listed below points into the source repository at this",
        "commit, not into the kit.",
        "",
        "Not included, for you to install as that section says: Python 3.9 or later, and rns 1.6.2, lxmf 0.9.4 and",
        "pyserial 3.5 exactly as linux/requirements.txt pins them. The host needs rns, and pyserial for a USB RNode.",
        "The participant needs rns and lxmf. Their terms are under linux/notices. rns.txt and lxmf.txt restrict use.",
        "On Windows install transport-relay/requirements-windows.txt instead, with CPython 3.11, 64-bit. It pins",
        "the same three wheels and adds cryptography 46.0.4, cffi 2.0.0 and pycparser 3.0, each to one wheel file by",
        "SHA-256. With cryptography installed, Reticulum uses it (PyCA, OpenSSL) and not its own internal code. The",
        "terms of those three are under transport-relay/notices.",
        "The included transport-relay/setup-windows.bat helper provides the offline setup/check path in the guides.",
        "Also not included: a venv, wheels, firmware, the Android app, Studio, tests, profiles, identities, stores",
        "and logs.",
        "",
        "Limits: not a release, not published and not signed. The kit is this commit's source in another shape.",
        "Building it qualifies nothing. Separate attended Windows installed-kit results for the frozen kits from",
        "e669de53a66b0ca2b903a7463986f8eb676cbe98 are recorded in",
        "docs/validation/installed-kit77-field/RESULTS.md in the source repository, outside this kit.",
        "Those results apply only to those exact frozen kits; they do not qualify this build by construction.",
        "Native Linux is not qualified. Necessary third-radio and alternate physical route proofs remain open.",
        "The Windows lock was installed and checked on Windows 10 with CPython 3.11.9 only.",
        "",
        "SHA-256, size in bytes, mode and path of each file:",
    ] + [f"{hashlib.sha256(data).hexdigest()}  {len(data):>7}  {mode:04o}  {path}"
         for path, (data, mode) in sorted(files.items())]) + "\n"


def build(output, commit="HEAD", root=ROOT):
    """Write the kit of that commit and its receipt into the folder output. Returns the zip's path."""
    if commit != "HEAD" and not re.fullmatch(ID, commit):
        raise SystemExit("Give the commit as its full ID, or leave it out for HEAD. Nothing was written.")
    try:
        full = git(root, "rev-parse", "--verify", "--end-of-options", commit + "^{commit}").decode().strip()
        when = int(git(root, "show", "-s", "--format=%ct", full))
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise SystemExit(f"git did not find the commit {commit} in {root}. Nothing was written.") from None
    if not re.fullmatch(ID, full) or commit not in ("HEAD", full):
        raise SystemExit(f"{commit} is not the ID of a commit. Nothing was written.")
    name = PREFIX + full[:12]
    target = Path(output) / f"{name}.zip"
    receipt = Path(f"{target}.sha256")
    for path in (target, receipt):
        if os.path.lexists(path):
            raise SystemExit(f"{path} exists already. Nothing was written.")
    files = members(root, full)
    files["MANIFEST.txt"] = (manifest(name, full, files).encode(), 0o644)
    date = time.gmtime(max(when, 315532800))[:6]  # the commit's time; zip times start in 1980
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as kit:
        for path in ["MANIFEST.txt"] + sorted(set(files) - {"MANIFEST.txt"}):
            data, mode = files[path]
            info = zipfile.ZipInfo(f"{name}/{path}", date)
            info.compress_type, info.external_attr, info.create_system = zipfile.ZIP_STORED, (0o100000 | mode) << 16, 3
            kit.writestr(info, data)
    digest = hashlib.sha256(buffer.getvalue()).hexdigest()
    made = []  # what this run created itself: after a failure it is named and left, never removed
    try:
        for path, data in ((target, buffer.getvalue()), (receipt, f"{digest}  {target.name}\n".encode("ascii"))):
            with open(path, "xb") as out:  # x: a file that appeared meanwhile is refused, never replaced
                made.append(path)
                out.write(data)
    except OSError as error:
        left = (f"This run created {' and '.join(map(str, made))} and removed nothing. Whole or partial, what is "
                "there is not a kit: delete it yourself before you build again." if made else "Nothing was written.")
        raise SystemExit(f"{path} could not be written: {error.strerror or error}. No kit was made. {left}") from None
    print(f"{target.name}\nSHA-256 {digest}\nFrom commit {full}. Private development kit: not a release, not signed. "
          "Building it adds no hardware qualification.")
    return target


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or not Path(sys.argv[1]).is_dir():
        print(__doc__)
        sys.exit(2)
    build(*sys.argv[1:])
