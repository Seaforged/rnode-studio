#!/usr/bin/env python3
"""Check locally built packages of one stated mode and compare both payloads with the current source tree.

The mode's rules are written out here and applied to what each package really holds. They do not come from
the builder, so a builder that lists the wrong modules is caught as well."""

import argparse
import ast
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import package


HOME = "usr/share/rnode-messenger/"
MAILBOX = {"mailbox_api", "mailbox_sync", "mailbox_receive", "mailbox_store",
                      "mailbox_journal", "mailbox_submit"}
COMMON = {"app", "build_mode", "messenger", "usb_profile"}
LIBRARIES = {"RNS", "LXMF", "serial"}  # the pinned wheels, as folders
GUIDE = "README.md"  # the Linux guide, also kept where documentation is not installed. Python imports no .md file.
# What each mode is: its version and exactly the modules beside app.py.
EXPECTED = {"direct": ("0.1.0~alpha67.2-1", COMMON), "private": ("0.1.0~alpha69.2-1", COMMON | MAILBOX)}
CARRIERS = (".pyc", ".pyo", ".so", ".whl", ".egg", ".zip", ".tar", ".gz", ".xz", ".bz2", ".deb", ".rpm", ".pth")


def output(*args):
    return subprocess.check_output(args)


def membership(mode, names, files):
    """One package against its mode. names is every file member as the archive lists it, with repeats, and
    files holds the bytes found."""
    version, modules = EXPECTED[mode]
    assert len({name.lower() for name in names}) == len(names), "a file is packaged twice"
    # Everything directly in the application folder: this mode's modules and the three pinned libraries. A folder
    # or file of another name could be imported in place of a module, or as one this mode does not have.
    beside = {name[len(HOME):].split("/")[0] for name in names if name.startswith(HOME)}
    allowed = {module + ".py" for module in modules} | LIBRARIES | {GUIDE}
    assert beside == allowed, f"{mode} must hold exactly {sorted(allowed)} beside app.py, not {sorted(beside)}"
    for name in names:
        low = name.lower()
        assert not low.endswith(CARRIERS) and "__pycache__" not in low, "compiled or nested payload: " + name
        assert not name.startswith(HOME) or name.endswith(".py") or name == HOME + GUIDE, "not Python source: " + name
        if "mailbox" in low:
            assert mode == "private" and name[:len(HOME)] == HOME and name[len(HOME):-3] in MAILBOX, (
                "mailbox file outside the Private list: " + name)
    # The mode constant as shipped: a docstring and these two values, and nothing that could compute another.
    body = ast.parse(files[HOME + "build_mode.py"].decode("utf-8")).body
    assert isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and all(
        isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant) for node in body[1:]), "build_mode.py holds more than constants"
    found = [(node.targets[0].id, node.value.value) for node in body[1:]]
    assert found == [("MODE", mode), ("VERSION", version)], f"build_mode.py says {found}, expected {mode} {version}"


def check(wheels, directory, mode):
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    assert f"{package.MODES[mode]}-{package.RELEASE}" == EXPECTED[mode][0], "builder and checker disagree on the version"
    files = package.contents(wheels, mode)
    deb, = directory.glob("*.deb")
    rpm, = directory.glob("*.rpm")
    public_version = EXPECTED[mode][0].replace("~", ".")
    assert deb.name == f"{package.APP}_{public_version}_all.deb"
    assert rpm.name == f"{package.APP}-{public_version}.noarch.rpm"
    for path in (deb, rpm):
        receipt = Path(str(path) + ".sha256").read_bytes()
        assert receipt == f"{package.digest(path.read_bytes())}  {path.name}\n".encode()
    expected = f"{package.APP} {EXPECTED[mode][0]}"
    assert output("dpkg-deb", "--show", "--showformat=${Package} ${Version} ${Architecture}",
                  deb).decode() == expected + " all"
    assert output("rpm", "-qp", "--qf", "%{NAME} %{VERSION}-%{RELEASE} %{ARCH}", rpm).decode() == expected + " noarch"
    assert not output("rpm", "-qp", "--scripts", rpm)
    with tarfile.open(fileobj=io.BytesIO(output("dpkg-deb", "--ctrl-tarfile", deb))) as ctrl:
        assert [m.name for m in ctrl] == ["./control"]
    with tarfile.open(fileobj=io.BytesIO(output("dpkg-deb", "--fsys-tarfile", deb))) as archive:
        seen, names, held = set(), [], {}
        for member in archive:
            assert member.uid == member.gid == 0
            if member.isdir():
                assert member.mode == 0o755
                continue
            rel = member.name.removeprefix("./")
            names.append(rel)
            held[rel] = archive.extractfile(member).read() if member.isfile() else b""
        membership(mode, names, held)  # before the comparison with the builder's own list
        for member in archive.getmembers():
            if member.isdir():
                continue
            rel = member.name.removeprefix("./")
            assert rel not in seen and member.isfile() and rel in files, rel
            assert member.mode == (0o755 if rel.startswith("usr/bin/") else 0o644)
            assert held[rel] == files[rel], rel
            seen.add(rel)
        assert seen == set(files)
    listing = output("rpm", "-qp", "--qf", "[%{FILENAMES} %{FILEMODES:perms} %{FILEUSERNAME} %{FILEGROUPNAME}\n]", rpm)
    seen, names = set(), []
    for row in listing.decode().splitlines():
        name, perms, user, group = row.split()
        rel = name.removeprefix("/")
        assert user == group == "root"
        if perms.startswith("d"):
            assert perms == "drwxr-xr-x"
            continue
        names.append(rel)
    with tempfile.TemporaryDirectory() as d:
        subprocess.run(["cpio", "-id", "--no-absolute-filenames"], cwd=d, check=True, input=output("rpm2cpio", rpm))
        disk = {str(p.relative_to(d)): p.read_bytes() for p in Path(d).rglob("*") if p.is_file()}
    membership(mode, names, disk)
    for row in listing.decode().splitlines():
        name, perms, user, group = row.split()
        rel = name.removeprefix("/")
        if perms.startswith("d"):
            continue
        assert rel not in seen and rel in files
        assert perms == ("-rwxr-xr-x" if rel.startswith("usr/bin/") else "-rw-r--r--"), rel
        seen.add(rel)
    assert seen == set(files)
    assert disk == files
    print(f"Verified {mode} {EXPECTED[mode][0]}: {len(files)} files per package, the mode constant, the modules "
          "beside app.py, both receipts, names, versions, formats and permissions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=sorted(EXPECTED), required=True, help="the mode these packages must be")
    args = parser.parse_args()
    check(args.wheels, args.output, args.mode)
