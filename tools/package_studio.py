"""Build the public Studio preview with Python 3.11. No Git checkout or network required."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
NAME = "RNode-Studio-0.1.0-alpha1"
REVISION = "059bd8d02de2c58cfd29c986080f5e83af8492d7"
BASE_DIGEST = "00f174ee6af949de72237cbbb5ff4c16393f04c4d4957214ffcfb647bf9831ab"
DOCS = ("README.md", "gps_share.md")
# Explicit membership keeps diagnostic logs, backups, local profiles and keys out of the ZIP.
FILES = """THIRD_PARTY_NOTICES.md docs/r2-recovery.md docs/r2-service.md gps_read.py
gps_share.py index.html pytest.ini r2_device.py r2_recovery.py r2_service.py serve.py
tests/mesh_lab/battery_probe.py tests/mesh_lab/independent_probe/browser_map.py
tests/mesh_lab/independent_probe/probe.py tests/mesh_lab/independent_probe/probe_relay.py""".split()
TESTS = """accessibility backup_integrity beacon_receiver beacon_ui ble_export build_identity
delivery_status first_contact gps gps_read gps_share last_known layout live_ui map_interaction
map_io map_render map_timing network_map privacy r2_recovery r2_device r2_service r2_ui
receiver_prep receiver_recovery relay_ui roster_layer screen sender_order session studio tool_ui""".split()
FILES.extend(f"tests/test_{name}.py" for name in TESTS)


def read_source(path):
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"Expected ordinary source file without links: {path}")
    return path.read_bytes().replace(b"\r\n", b"\n")


def checksums(files):
    return "".join(f"{sha256(files[k]).hexdigest()}  {k}\n" for k in sorted(files)).encode()


def collect():
    files = {name: read_source(ROOT / "studio" / name) for name in FILES}
    if len(files) != 48 or sha256(checksums(files)).hexdigest() != BASE_DIGEST:
        raise ValueError("Studio files differ from the tested revision. Review and update provenance.")
    for name in DOCS:
        files[name] = read_source(ROOT / "studio" / name)
    files["LICENSE"] = read_source(ROOT / "LICENSE")
    files["REVISION.txt"] = (REVISION + "\n").encode()
    files["PROVENANCE.txt"] = (
        f"{NAME} is the public test bundle for Studio 1.0.0-rc.16-dev.3.\n"
        "REVISION.txt identifies the tested Studio source before public packaging.\n"
        "The public bundle updates README.md and gps_share.md and includes the MIT LICENSE.\n"
        "The 48 other Studio files match the original source revision.\n"
        "See THIRD_PARTY_NOTICES.md for bundled components. Firmware is distributed separately.\n"
        "Rebuild from the release source with python -IB tools/package_studio.py OUTPUT_DIR.\n"
    ).encode()
    files["SHA256SUMS.txt"] = checksums(files)
    return files


def build(files):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        for name in sorted(files):
            entry = ZipInfo(f"{NAME}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, files[name])
    with ZipFile(buffer) as z:
        if (len(z.namelist()) != len(files)
                or any(z.read(f"{NAME}/{n}") != b for n, b in files.items())):
            raise ValueError("ZIP verification failed")
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Directory for ZIP and .sha256 receipt")
    output = parser.parse_args().output
    data = build(collect())
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"{NAME}.zip"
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
