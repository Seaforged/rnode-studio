"""Offline APK packaging checks. Android Runtime execution is a separate gate."""
import argparse
import hashlib
import io
from pathlib import Path
import struct
import zipfile

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "app" / "src" / "main"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inspect(archive):
    require(archive.testzip() is None, "Archive has invalid CRC")
    libs = 0
    for name in archive.namelist():
        require(not name.lower().endswith((".jks", ".keystore", ".key", ".p12", ".pfx", "/identity",
                                            "/history.json", "/config")), "Private file " + name)
        if name.endswith(".imy"):
            with zipfile.ZipFile(io.BytesIO(archive.read(name))) as child:
                libs += inspect(child)
        elif name.endswith(".so"):
            data = archive.read(name)
            require(data[:6] == b"\x7fELF\x02\x01", "Expected 64-bit ELF " + name)
            offset, = struct.unpack_from("<Q", data, 32)
            step, count = struct.unpack_from("<HH", data, 54)
            loads = 0
            for p in range(offset, offset + step * count, step):
                if struct.unpack_from("<I", data, p)[0] == 1:
                    loads += 1
                    pos, addr = struct.unpack_from("<QQ", data, p + 8)
                    align, = struct.unpack_from("<Q", data, p + 48)
                    require(align >= 16384 and (addr-pos) % 16384 == 0, "Unaligned ELF " + name)
            require(loads, "No loadable segment " + name)
            libs += 1
    return libs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("apk", nargs="?", type=Path,
                        default=ROOT / "app/build/outputs/apk/alpha/app-alpha.apk")
    path = parser.parse_args().apk
    with zipfile.ZipFile(path) as apk:
        count = inspect(apk)
        require(count > 0, "No native libraries")
        require(apk.read("assets/THIRD_PARTY.txt") == (ASSETS / "assets/THIRD_PARTY.txt").read_bytes(),
                "Rebuild for current licenses")
        for abi in ("arm64-v8a", "x86_64"):
            apk.getinfo(f"lib/{abi}/libpython3.13.so")
            apk.getinfo(f"assets/chaquopy/requirements-{abi}.imy")
        with zipfile.ZipFile(io.BytesIO(apk.read("assets/chaquopy/app.imy"))) as source:
            targets = [ROOT.parent / "messenger/messenger.py", ASSETS / "python/android_runtime.py",
                       ASSETS / "python/radio_runtime.py"]
            require(set(source.namelist()) == {f.name for f in targets}, "Unexpected app files")
            for file in targets:
                require(source.read(file.name) == file.read_bytes(), "Rebuild for " + file.name)
        with zipfile.ZipFile(io.BytesIO(apk.read("assets/chaquopy/requirements-common.imy"))) as deps:
            pinned = {"rns-1.6.2", "lxmf-0.9.4", "cryptography-42.0.8", "pyserial-3.5",
                      "pycparser-3.12", "cffi-1.17.1", "chaquopy_libffi-3.3"}
            found = {n.split(".dist-info/")[0] for n in deps.namelist() if n.endswith(".dist-info/METADATA")}
            require(found == pinned, "Bundled Python requirements changed")
    print(f"Checked sources, notices, requirements, CRCs and {count} native libraries.")
    print("SHA256", hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
