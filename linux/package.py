#!/usr/bin/env python3
"""Build both Linux packages from the same immutable payload. No root or network required."""

import argparse
import hashlib
import io
import lzma
import os
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
APP = "rnode-messenger"
VERSION = "0.1.0~alpha2"
RELEASE = "1"
SUMMARY = "Direct LXMF messaging over Reticulum"
PREFIX = "usr/share/" + APP
DOC = "usr/share/doc/" + APP
EPOCH = int(os.environ.get("SOURCE_DATE_EPOCH", "1767225600"))
# Wheel name, digest and exact package directories. No installers or console scripts.
WHEELS = (
    ("rns-1.6.2-py3-none-any.whl",
     "37257114f991c6d7717c94a4969dc549e46d1d1635f1c83e9d03065ddb200e16", ("RNS",)),
    ("lxmf-0.9.4-py3-none-any.whl",
     "72debace801dec8b2c841ee3475fce36b7b00ea8e259822e15557ddfddc1e464", ("LXMF",)),
    ("pyserial-3.5-py2.py3-none-any.whl",
     "c4451db6ba391ca6ca299fb3ec7bae67a5c55dde170964c7a14ceefec02f2cf0", ("serial",)),
)
NOTICE_FILES = (
    ("RNS 1.6.2", "markqvist/Reticulum/blob/1.6.2/LICENSE", "rns"),
    ("ConfigObj 5.0.9 (in RNS)", "DiffSK/configobj/blob/v5.0.9/LICENSE", "configobj"),
    ("i2plib 0.0.14 (in RNS)", "l-n-s/i2plib/blob/v0.0.14/LICENSE", "i2plib"),
    ("LXMF 0.9.4", "markqvist/LXMF/blob/0.9.4/LICENSE", "lxmf"),
    ("pySerial 3.5", "pyserial/pyserial/blob/v3.5/LICENSE.txt", "pyserial"),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def contents(wheels):
    license_text = (ROOT.parent / "LICENSE").read_text(encoding="utf-8")
    notices = ["RNode Messenger original code\n\n" + license_text.strip()]
    for name, url, stem in NOTICE_FILES:
        license_text = (ROOT / "notices" / (stem + ".txt")).read_text(encoding="utf-8")
        notices.append(f"{name}\nhttps://github.com/{url}\n\n" + license_text.strip())
    files = {
        f"usr/bin/{APP}": f'#!/bin/sh\nexec /usr/bin/python3 -IB /{PREFIX}/app.py "$@"\n'.encode(),
        f"{PREFIX}/app.py": (ROOT / "app.py").read_bytes(),
        f"{PREFIX}/messenger.py": (ROOT.parent / "messenger" / "messenger.py").read_bytes(),
        f"usr/share/applications/{APP}.desktop": (ROOT / (APP + ".desktop")).read_bytes(),
        f"usr/share/icons/hicolor/scalable/apps/{APP}.svg": (ROOT / (APP + ".svg")).read_bytes(),
        f"{DOC}/copyright": ("\n\n\n".join(notices) + "\n").encode(),
        f"{DOC}/README.md": (ROOT / "README.md").read_bytes(),
    }
    for name, sha, packages in WHEELS:
        data = (wheels / name).read_bytes()
        if digest(data) != sha:
            raise ValueError("Wheel hash mismatch: " + name)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for path in z.namelist():
                member = PurePosixPath(path)
                if not member.parts or member.parts[0] not in packages or member.suffix != ".py":
                    continue
                target = f"{PREFIX}/{path}"
                if member.is_absolute() or ".." in member.parts or "\\" in path or target in files:
                    raise ValueError("Invalid package path: " + path)
                files[target] = z.read(path)
    return files


def archive(files):
    buf = io.BytesIO()
    parents = {d for n in files for d in PurePosixPath(n).parents if str(d) != "."}
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for folder in sorted(parents):
            member = tarfile.TarInfo("./" + str(folder) + "/")
            member.mode, member.type, member.mtime = 0o755, tarfile.DIRTYPE, EPOCH
            tar.addfile(member)
        for path, data in sorted(files.items()):
            member = tarfile.TarInfo("./" + path)
            member.size, member.mtime = len(data), EPOCH
            member.mode = 0o755 if path.startswith("usr/bin/") else 0o644
            tar.addfile(member, io.BytesIO(data))
    return buf.getvalue()


def deb(files, data, work):
    size = sum((len(blob) + 1023) // 1024 for blob in files.values())
    control = f"""Package: {APP}
Version: {VERSION}-{RELEASE}
Architecture: all
Maintainer: Seaforged contributors <noreply@github.com>
Section: net
Priority: optional
Installed-Size: {size}
Depends: python3 (>= 3.9), python3-tk, python3-cryptography (>= 3.4.7)
Description: {SUMMARY}
 Send and receive direct messages using a dedicated local Reticulum profile.
 Configure a TCP peer or bring an existing RNode profile.
"""
    (work / "debian-binary").write_bytes(b"2.0\n")
    (work / "control.tar.xz").write_bytes(lzma.compress(archive({"control": control.encode()})))
    (work / "data.tar.xz").write_bytes(lzma.compress(data))
    out = work / f"{APP}_{VERSION}-{RELEASE}_all.deb"
    subprocess.run(["ar", "rcD", str(out), "debian-binary", "control.tar.xz", "data.tar.xz"],
                   cwd=work, check=True)
    subprocess.run(["dpkg-deb", "--info", str(out)], check=True, stdout=subprocess.DEVNULL)
    return out


def rpm(data, work):
    # Explicit modes also work on shared filesystems without Unix permission bits.
    spec = f"""Name: {APP}
Version: {VERSION}
Release: {RELEASE}
Summary: {SUMMARY}
License: MIT AND LicenseRef-Reticulum AND BSD-3-Clause
BuildArch: noarch
Source0: payload.tar
AutoReqProv: no
Requires: /bin/sh, python3 >= 3.9, python3-tkinter, python3-cryptography >= 3.4.7
%global debug_package %{{nil}}
%global __os_install_post %{{nil}}

%description
Send and receive direct messages using a dedicated local Reticulum profile.
Configure a TCP peer or bring an existing RNode profile.

%install
mkdir -p "%{{buildroot}}"
tar --no-same-owner -xf "%{{SOURCE0}}" -C "%{{buildroot}}"

%files
%defattr(0644,root,root,0755)
%attr(0755,root,root) /usr/bin/{APP}
/{PREFIX}
/usr/share/applications/{APP}.desktop
/usr/share/icons/hicolor/scalable/apps/{APP}.svg
%dir /{DOC}
%license /{DOC}/copyright
%doc /{DOC}/README.md
"""
    for directory in ("BUILD", "BUILDROOT", "SOURCES", "SPECS", "RPMS", "SRPMS"):
        (work / directory).mkdir()
    (work / "SOURCES" / "payload.tar").write_bytes(data)
    path = work / "SPECS" / f"{APP}.spec"
    path.write_bytes(spec.encode())
    subprocess.run(["rpmbuild", "--define", f"_topdir {work}", "--define", f"_tmppath {work}",
                    "--define", "_buildhost builder.invalid", "--define", "_binary_payload w6.xzdio",
                    "--define", "use_source_date_epoch_as_buildtime 1",
                    "--define", "clamp_mtime_to_source_date_epoch 1",
                    "--define", "_build_id_links none", "-bb", str(path)], cwd=work,
                   env=dict(os.environ, SOURCE_DATE_EPOCH=str(EPOCH)), check=True)
    result, = (work / "RPMS" / "noarch").glob("*.rpm")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", type=Path)
    parser.add_argument("output", type=Path, help="new directory for packages")
    args = parser.parse_args()
    files = contents(args.wheels)
    data = archive(files)
    with tempfile.TemporaryDirectory(prefix="rnode-") as temp:
        work = Path(temp).resolve()
        debpath, rpmpath = deb(files, data, work), rpm(data, work)
        args.output.mkdir(parents=True, exist_ok=False)
        for src in (debpath, rpmpath):
            raw = src.read_bytes()
            # Keep native prerelease ordering, with URL-safe download names.
            name = src.name.replace("~", ".")
            (args.output / name).write_bytes(raw)
            line = f"{digest(raw)}  {name}\n"
            (args.output / (name + ".sha256")).write_bytes(line.encode())
            print(line.strip())


if __name__ == "__main__":
    main()
