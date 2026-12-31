"""Build Alpha 6 or the private Studio candidate offline with Python 3.11.

With --development COMMIT, build a current-development snapshot of that one commit instead. That mode reads the
commit's files from git, never the working tree, and needs the commit to hold this same recipe, so the commit
alone decides the archive. It leaves the two historical recipes and their pins alone."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import posixpath
import re
import subprocess
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
NAME = "RNode-Studio-0.1.0-alpha6"
REVISION = "2d9769b537522fb3db2cc449d7b59a93aee70e1f"
BASE_DIGEST = "5002d817f756988031f8cc12c9d6e456050e356d78fe6546808c18399342d9c1"
PRIVATE_NAME = "RNode-Studio-rc16-dev5-06ed8e1-identity-private"
PRIVATE_REVISION = "06ed8e1089a25c3a07eedd952c9b8abedc076196"
PRIVATE_DIGEST = "0c67781b526d62d3f2bb370e5024a81fd387e418d8595cafca3c2381fc0ea4e5"
LICENSE_DIGEST = "91d47a832b424e12b8ef9be5e04212de73f55139eff4bb28202b97497b04d5e6"
DOCS = ("README.md", "gps_share.md")
# Explicit membership keeps diagnostic logs, backups, local profiles and keys out of the ZIP.
FILES = """THIRD_PARTY_NOTICES.md docs/r2-recovery.md docs/r2-service.md gps_read.py
gps_share.py index.html pytest.ini r2_device.py r2_recovery.py r2_service.py serve.py
tests/mesh_lab/battery_probe.py tests/mesh_lab/independent_probe/browser_map.py
tests/mesh_lab/independent_probe/probe.py tests/mesh_lab/independent_probe/probe_relay.py""".split()
TESTS = """accessibility backup_integrity beacon_receiver beacon_ui ble_export build_identity
delivery_status first_contact gps gps_read gps_share last_known layout live_ui map_interaction
map_io map_render map_timing network_map privacy r2_recovery r2_device r2_service r2_ui
receiver_prep receiver_recovery relay_ui roster_layer screen sender_order session studio studio_distance tool_ui""".split()
FILES.extend(f"tests/test_{name}.py" for name in TESTS)
# Current development: every file under studio/ that the selected commit must hold, and no other. The lists above
# stay as their pins need them. These seven are the private guide, the two Transport guides that README.md links,
# and the tests of those features with the test modules they import.
DEV_NAME = "RNode-Studio-development-{}-private"
DEV_FILES = (*FILES, *DOCS, "docs/candidate-firmware.md", "docs/transport-host-export.md",
             "docs/transport-status.md", "tests/test_beacon_last.py", "tests/test_host_export.py",
             "tests/test_receiver_record.py", "tests/test_transport_status.py")
# Guide links that leave the archive for the source repository. Any other link must resolve inside it.
DEV_OUTSIDE = ("../mailbox-operator/README.md", "../transport-relay/README.md")
# Guides committed outside studio/ that the snapshot carries at the same path. The Transport network kit carries
# those guides too, in another layout, so they may link to no local file: they name files by kit and path instead.
DEV_SHARED = ("docs/network-kit-quickstart.md", "docs/network-kit-handoff.md",
              "docs/network-kit-field.md")


def read_source(path):
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"Expected ordinary source file without links: {path}")
    return path.read_bytes().replace(b"\r\n", b"\n")


def checksums(files):
    return "".join(f"{sha256(files[k]).hexdigest()}  {k}\n" for k in sorted(files)).encode()


def collect(private=False):
    files = {name: read_source(ROOT / "studio" / name) for name in (*FILES, *DOCS)}
    if private:
        # Private-only guide: README links to it. Keep the historical Alpha 6
        # membership and pins unchanged.
        for extra in ("tests/test_beacon_last.py", "docs/candidate-firmware.md"):
            files[extra] = read_source(ROOT / "studio" / extra)
        revision, count, digest = PRIVATE_REVISION, 53, PRIVATE_DIGEST
        provenance = (
            f"{PRIVATE_NAME} is a private candidate for Studio 1.0.0-rc.16-dev.5.\n"
            "REVISION.txt identifies the Studio source before the packaging patch.\n"
            f"All {count} Studio files and LICENSE match the pinned source after LF normalization.\n"
            "Includes Messenger USB export, lease/status expiry, retained last-known fixes,\n"
            "full decoded firmware digests with explicit Copy, and the private candidate guide.\n"
            "Firmware is separate and unqualified; this package adds no runtime checker pin or hardware claim.\n"
            "Rebuild with the packaging patch applied to that revision using\n"
            "python -IB tools/package_studio.py --private OUTPUT_DIR.\n"
        )
    else:
        revision, count, digest = REVISION, 51, BASE_DIGEST
        provenance = (
            f"{NAME} is the test bundle for Studio 1.0.0-rc.16-dev.5.\n"
            "REVISION.txt identifies the tested Studio source before public packaging.\n"
            "All 51 Studio files, including both guides, match the pinned source after LF normalization.\n"
            "The bundle also includes the project's MIT LICENSE.\n"
        )
    if len(files) != count or sha256(checksums(files)).hexdigest() != digest:
        raise ValueError(f"Studio files differ from pinned revision {revision}.")
    files["LICENSE"] = read_source(ROOT / "LICENSE")
    if sha256(files["LICENSE"]).hexdigest() != LICENSE_DIGEST:
        raise ValueError("LICENSE differs from the pinned source.")
    files["REVISION.txt"] = (revision + "\n").encode()
    provenance += "See THIRD_PARTY_NOTICES.md for bundled components. Firmware is distributed separately.\n"
    if not private:
        provenance += "Rebuild from the release source with python -IB tools/package_studio.py OUTPUT_DIR.\n"
    files["PROVENANCE.txt"] = provenance.encode()
    files["SHA256SUMS.txt"] = checksums(files)
    return files


def git(*args):
    try:
        done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True)
    except OSError:
        raise ValueError("git was not found. The development mode reads one commit from this repository.") from None
    if done.returncode:
        raise ValueError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def collect_development(commit):
    """The files and name of the snapshot of one commit: its Studio files, shared guides and LICENSE as committed."""
    if commit.startswith("-"):
        raise ValueError(f"{commit} is not a commit name.")
    full = git("rev-parse", "--verify", commit + "^{commit}").decode().strip()
    tree = git("rev-parse", full + "^{tree}").decode().strip()
    recipe = Path(__file__).read_bytes().replace(b"\r\n", b"\n")
    try:
        same = git("cat-file", "blob", f"{full}:tools/package_studio.py") == recipe
    except ValueError:
        same = False
    if not same:
        raise ValueError(f"Commit {full} does not hold this copy of tools/package_studio.py. Run the recipe from a "
                         "checkout of the commit to package, with that file unchanged.")
    committed = {}
    for entry in filter(None, git("ls-tree", "-r", "-z", full, "--", "studio", "LICENSE", *DEV_SHARED).split(b"\0")):
        mode, path = entry.decode().split("\t", 1)
        committed[path] = mode.split()[0]
    wanted = {f"studio/{name}": name for name in DEV_FILES}
    wanted |= {name: name for name in ("LICENSE", *DEV_SHARED)}
    # Symbolic links and submodules are not ordinary files. A committed Studio file that is not listed is refused
    # too, so that this list is reviewed before a new file is shipped or left out.
    absent = sorted(path for path in wanted if committed.get(path) not in ("100644", "100755"))
    unlisted = sorted(set(committed) - set(wanted))
    if absent or unlisted:
        raise ValueError(f"Commit {full} does not match the development file list. Not an ordinary file there: "
                         f"{', '.join(absent) or 'none'}. Committed but not listed: {', '.join(unlisted) or 'none'}.")
    files = {name: git("cat-file", "blob", f"{full}:{path}") for path, name in wanted.items()}
    fingerprint = sha256(checksums({name: files[name] for name in DEV_FILES})).hexdigest()
    outside = set()
    for name in sorted(files):
        for target in re.findall(rb"\]\(([^)#\s]+)", files[name]) if name.endswith(".md") else ():
            found = posixpath.normpath(posixpath.join(posixpath.dirname(name), target.decode()))
            if name in DEV_SHARED and b"://" not in target:
                raise ValueError(f"{name} is shared with the network kit and links to the local file "
                                 f"{target.decode()}. Name the kit and the path in its text instead.")
            if b"://" in target or found in files:
                continue
            if found not in DEV_OUTSIDE:
                raise ValueError(f"{name} links to {target.decode()}, which is not in the archive.")
            outside.add(found[3:])
    bundle = DEV_NAME.format(full[:12])
    files["REVISION.txt"] = (full + "\n").encode()
    files["PROVENANCE.txt"] = (
        f"{bundle}\n"
        "Current-development Studio snapshot of one source commit. Private, and not a public release.\n"
        "It is not the Alpha 6 bundle or the 06ed8e1 private candidate, and it carries none of their test results.\n"
        f"Source commit: {full}\n"
        f"Source tree: {tree}\n"
        f"The {len(DEV_FILES)} Studio files, the shared guides and LICENSE are the bytes committed there, with no\n"
        "newline conversion.\n"
        f"Shared guides: {', '.join(DEV_SHARED)}, from the same paths at the root of the commit, outside studio/.\n"
        "They link to no local file, so that they read the same from the Transport network kit.\n"
        "REVISION.txt, PROVENANCE.txt and SHA256SUMS.txt are generated.\n"
        f"Studio source fingerprint: {fingerprint}\n"
        "That is the SHA-256 of SHA256SUMS.txt after omitting the lines for LICENSE, PROVENANCE.txt, REVISION.txt\n"
        "and the shared guides.\n"
        "The Studio version in the page title is unchanged. The commit, this name and the index.html digest\n"
        "identify the snapshot.\n"
        f"Guide links that leave this archive for the source repository: {', '.join(sorted(outside)) or 'none'}.\n"
        "Tests that read linux/ or transport-relay/ from a repository checkout skip in this archive.\n"
        "No RNode firmware, profile, identity, backup, log, Python package or signing material is included.\n"
        "Building it is not a hardware qualification, a firmware release or a new test result.\n"
        "Separate attended Windows installed-kit results for the frozen kits from\n"
        "e669de53a66b0ca2b903a7463986f8eb676cbe98 are recorded in\n"
        "docs/validation/installed-kit77-field/RESULTS.md in the source repository, outside this archive.\n"
        "Those results apply only to those exact frozen kits; they do not qualify this build by construction.\n"
        "Native Linux is deferred and not qualified; necessary third-radio and alternate physical route proofs remain open.\n"
        f"Recipe: tools/package_studio.py as committed there, SHA-256 {sha256(recipe).hexdigest()}.\n"
        f"Rebuild from a checkout of that commit with\n"
        f"python -IB tools/package_studio.py --development {full} OUTPUT_DIR.\n"
        "See THIRD_PARTY_NOTICES.md for bundled components. Firmware is distributed separately.\n"
    ).encode()
    files["SHA256SUMS.txt"] = checksums(files)
    return files, bundle


def build(files, bundle=NAME):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        for name in sorted(files):
            entry = ZipInfo(f"{bundle}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, files[name])
    with ZipFile(buffer) as z:
        if (len(z.namelist()) != len(files)
                or any(z.read(f"{bundle}/{n}") != b for n, b in files.items())):
            raise ValueError("ZIP verification failed")
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path, help="Directory for ZIP and .sha256 receipt")
    parser.add_argument("--private", action="store_true", help="Use the 06ed8e1 identity candidate instead of Alpha 6")
    parser.add_argument("--development", metavar="COMMIT",
                        help="Snapshot the Studio files committed in COMMIT instead, under a name that carries it")
    args = parser.parse_args()
    output = args.output
    if args.development is None:
        bundle = PRIVATE_NAME if args.private else NAME
        files = collect(args.private)
    elif args.private:
        parser.error("--development and --private are separate recipes. Choose one.")
    else:
        try:
            files, bundle = collect_development(args.development)
        except ValueError as refusal:
            parser.error(f"{refusal} Nothing was written.")
    data = build(files, bundle)
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"{bundle}.zip"
    receipt = output / (target.name + ".sha256")
    if target.exists() or receipt.exists():
        parser.error("ZIP or receipt already exists. Choose a fresh output directory.")
    with target.open("xb") as f:
        f.write(data)
    if target.read_bytes() != data:
        raise ValueError("Written ZIP verification failed")
    digest = checksums({target.name: data})
    with receipt.open("xb") as f:
        f.write(digest)
    print(digest.decode().strip())


if __name__ == "__main__":
    main()
