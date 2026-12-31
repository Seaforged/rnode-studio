"""Recipe for the private development operator kit: the files named in FILES, as committed in one git commit, in
one zip with a manifest. It reads nothing from the working tree and downloads, installs and signs nothing. The kit
has no profile, identity, store or credential: the operator makes a profile only on an explicit create.

    python -IB mailbox-operator/kit.py OUTPUT_FOLDER [COMMIT]

COMMIT defaults to HEAD. The zip is named after the commit, and the same commit always gives the same bytes. It
prints the zip's SHA-256 and writes it beside the zip. A kit is not validated on radio hardware. MIT."""
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
# Everything the operator runs, its guide, the pinned requirements and the notices. Nothing else.
FILES = (
    "mailbox-operator/README.md",
    "mailbox-operator/mailbox_operator.py",
    "mailbox-operator/operator.sh",
    "mailbox-operator/operator.bat",
    "messenger/mailbox_proof.py",
    "linux/app.py",  # Linux Messenger's radio start, which the operator uses
    "linux/build_mode.py",  # imported by app.py
    "linux/usb_profile.py",
    "linux/requirements.txt",
    "LICENSE",
    "linux/notices/rns.txt",
    "linux/notices/lxmf.txt",
    "linux/notices/configobj.txt",
    "linux/notices/i2plib.txt",
    "linux/notices/pyserial.txt",
)
CRLF = (".bat",)  # as .gitattributes checks them out


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def build(output, commit="HEAD"):
    """Write the kit for commit into the folder output. Returns the zip's path."""
    full = git("rev-parse", "--verify", commit + "^{commit}").decode().strip()
    when = int(git("show", "-s", "--format=%ct", full))
    name = f"rnode-mailbox-operator-dev-{full[:12]}"
    target = Path(output) / f"{name}.zip"
    if target.exists():
        raise SystemExit(f"{target} exists already. Nothing was written.")
    files = {}
    for path in FILES:
        mode = git("ls-tree", full, "--", path).split(b" ", 1)[0]
        if mode not in (b"100644", b"100755"):
            raise SystemExit(f"{path} is not a file in {full}. Nothing was written.")
        data = git("cat-file", "blob", f"{full}:{path}")
        if path.endswith(CRLF):
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        files[path] = (data, 0o755 if path.endswith(".sh") else 0o644)
    lines = [
        "RNode mailbox operator: private development kit",
        f"Kit: {name}",
        f"Source commit: {full}",
        "Made by mailbox-operator/kit.py from the commit's files, as listed below. Not validated on radio hardware.",
        "Not a release. Windows and Linux radio use, and native Debian and RHEL installs, are not qualified.",
        "Not included: Python 3.9 or later with Tk, and rns 1.6.2, lxmf 0.9.4 and pyserial 3.5 as",
        "linux/requirements.txt pins them. See mailbox-operator/README.md.",
        "",
        "SHA-256 and size of each file:",
    ] + [f"{hashlib.sha256(data).hexdigest()}  {len(data):>7}  {path}" for path, (data, _) in sorted(files.items())]
    files["MANIFEST.txt"] = (("\n".join(lines) + "\n").encode(), 0o644)
    date = time.gmtime(max(when, 315532800))[:6]  # the commit's time; zip times start in 1980
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as kit:
        for path in ["MANIFEST.txt"] + sorted(set(files) - {"MANIFEST.txt"}):
            data, mode = files[path]
            info = zipfile.ZipInfo(f"{name}/{path}", date)
            info.compress_type, info.external_attr, info.create_system = zipfile.ZIP_DEFLATED, (0o100000 | mode) << 16, 3
            kit.writestr(info, data)
    target.write_bytes(buffer.getvalue())
    digest = hashlib.sha256(buffer.getvalue()).hexdigest()
    Path(f"{target}.sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii", newline="\n")
    print(f"{target.name}\nSHA-256 {digest}\nFrom commit {full}. Private development kit, not validated on hardware.")
    return target


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or not Path(sys.argv[1]).is_dir():
        print(__doc__)
        sys.exit(2)
    build(*sys.argv[1:])
