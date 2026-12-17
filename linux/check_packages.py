#!/usr/bin/env python3
"""Check locally built packages and compare both payloads with the current source tree."""

import argparse
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import package


def output(*args):
    return subprocess.check_output(args)


def check(wheels, directory):
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    files = package.contents(wheels)
    deb, = directory.glob("*.deb")
    rpm, = directory.glob("*.rpm")
    public_version = package.VERSION.replace("~", ".") + "-" + package.RELEASE
    assert deb.name == f"{package.APP}_{public_version}_all.deb"
    assert rpm.name == f"{package.APP}-{public_version}.noarch.rpm"
    for path in (deb, rpm):
        receipt = Path(str(path) + ".sha256").read_bytes()
        assert receipt == f"{package.digest(path.read_bytes())}  {path.name}\n".encode()
    expected = f"{package.APP} {package.VERSION}-{package.RELEASE}"
    assert output("dpkg-deb", "--show", "--showformat=${Package} ${Version} ${Architecture}",
                  deb).decode() == expected + " all"
    assert output("rpm", "-qp", "--qf", "%{NAME} %{VERSION}-%{RELEASE} %{ARCH}", rpm).decode() == expected + " noarch"
    assert not output("rpm", "-qp", "--scripts", rpm)
    with tarfile.open(fileobj=io.BytesIO(output("dpkg-deb", "--ctrl-tarfile", deb))) as ctrl:
        assert [m.name for m in ctrl] == ["./control"]
    with tarfile.open(fileobj=io.BytesIO(output("dpkg-deb", "--fsys-tarfile", deb))) as archive:
        seen = set()
        for member in archive:
            assert member.uid == member.gid == 0
            if member.isdir():
                assert member.mode == 0o755
                continue
            rel = member.name.removeprefix("./")
            assert rel not in seen and member.isfile() and rel in files, rel
            assert member.mode == (0o755 if rel.startswith("usr/bin/") else 0o644)
            assert archive.extractfile(member).read() == files[rel], rel
            seen.add(rel)
        assert seen == set(files)
    listing = output("rpm", "-qp", "--qf", "[%{FILENAMES} %{FILEMODES:perms} %{FILEUSERNAME} %{FILEGROUPNAME}\n]", rpm)
    seen = set()
    for row in listing.decode().splitlines():
        name, perms, user, group = row.split()
        rel = name.removeprefix("/")
        assert user == group == "root"
        if perms.startswith("d"):
            assert perms == "drwxr-xr-x"
            continue
        assert rel not in seen and rel in files
        assert perms == ("-rwxr-xr-x" if rel.startswith("usr/bin/") else "-rw-r--r--"), rel
        seen.add(rel)
    assert seen == set(files)
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["cpio", "-id", "--no-absolute-filenames"], cwd=d, check=True, input=output("rpm2cpio", rpm))
        disk = {str(p.relative_to(d)): p.read_bytes() for p in Path(d).rglob("*") if p.is_file()}
        assert disk == files
    print(f"Verified {len(files)} files per package, both receipts, names, versions, formats and permissions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    check(args.wheels, args.output)
