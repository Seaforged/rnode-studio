"""Offline APK packaging checks. Android Runtime execution is a separate gate.

The caller names the build mode it expects. Every check reads the bytes in the APK: the Python
payload, the binary manifest and the compiled BuildConfig constant. Nothing is taken from the builder.
"""
import argparse
import ast
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import struct
import zipfile

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "app" / "src" / "main"
PACKAGE = "org.seaforged.rnode.messenger"
ABIS = ("arm64-v8a", "x86_64")
# Keep in step with app/build.gradle. A Private build must never carry the Direct version.
VERSIONS = {"direct": ("68", "0.1.0-alpha68"), "private": ("78", "0.1.0-alpha78")}
MAILBOX = {"mailbox_api.py", "mailbox_receive.py", "mailbox_store.py", "mailbox_sync.py",
           "mailbox_deposit.py", "mailbox_submit.py", "mailbox_journal.py"}
TRANSPORT = {"INTERNET", "ACCESS_NETWORK_STATE", "BLUETOOTH", "BLUETOOTH_CONNECT"}
BACKGROUND = {"FOREGROUND_SERVICE", "FOREGROUND_SERVICE_CONNECTED_DEVICE", "POST_NOTIFICATIONS",
              "WAKE_LOCK", "CHANGE_NETWORK_STATE"}
CHAQUOPY = {"app.imy", "bootstrap.imy", "build.json", "cacert.pem", "requirements-common.imy", "stdlib-common.imy"} \
    | {f"{kind}-{abi}.imy" for kind in ("requirements", "stdlib") for abi in ABIS}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def source_targets(mode):
    """The explicit flat application payload, never an automatic sibling-module include."""
    targets = [ROOT.parent / "messenger/messenger.py", ASSETS / "python/android_runtime.py",
               ASSETS / "python/radio_runtime.py"]
    if mode == "private":
        targets.extend(ROOT.parent / "messenger" / name for name in sorted(MAILBOX))
    return targets


def audit_local_imports(targets):
    """Refuse statically imported sibling .py modules missing from the selected payload.

    The application source folders share the APK's flat Python namespace. Inspect every selected
    source, including newly selected helpers and imports inside functions/branches. This is a
    static import check only: it does not resolve dependencies or prove dynamic imports complete.
    Siblings are a refusal inventory, not permission to bundle additional files.
    """
    selected = {file.name for file in targets}
    try:
        local = {file.stem for folder in {file.parent for file in targets}
                 for file in folder.glob("*.py") if file.is_file()}
        trees = [ast.parse(file.read_bytes()) for file in targets]
    except (OSError, SyntaxError, ValueError, UnicodeError):
        raise ValueError("Cannot audit static application imports.") from None
    for tree in trees:
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name.split(".", 1)[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = ([node.module.split(".", 1)[0]] if node.module else
                           [alias.name for alias in node.names] if node.level else [])
            for module in modules:
                require(module not in local or module + ".py" in selected,
                        "Unpackaged local application module. Select its source explicitly and rebuild.")


def embedded_zip(data):
    # zipimport.pyc itself contains ZIP markers. is_zipfile alone can
    # accept those constants even though there is no central directory.
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)):
            return True
    except zipfile.BadZipFile:
        return False


def inspect(archive, mode="private", where="APK"):
    """CRCs, private files, duplicate names, native alignment and mailbox code, through nested archives."""
    names = archive.namelist()
    require(len(names) == len({n.removesuffix("/") for n in names}), "Duplicate entry in " + where)
    require(len(names) <= 10000 and sum(i.file_size for i in archive.infolist()) <= 256 * 1024**2,
            "Unexpected archive size in " + where)
    libs = 0
    for name in names:
        info = archive.getinfo(name)
        require(info.orig_filename == name and "\\" not in name
                and not set(name.removesuffix("/").split("/")).intersection((".", "..", "")), "Invalid archive path")
        if info.is_dir():
            require(where != "APK" and info.file_size == 0 and not archive.read(info), "Invalid directory entry")
            continue
        require(not name.lower().endswith((".jks", ".keystore", ".key", ".p12", ".pfx", "/identity",
                                            "/history.json", "/config")), "Private file " + name)
        # Mailbox modules belong in the full-feature app archive only.
        if PurePosixPath(name).name.lower().startswith("mailbox_"):
            require(mode == "private" and where == "assets/chaquopy/app.imy" and name in MAILBOX,
                    f"Mailbox code {name} in {where}")
        data = archive.read(name)  # also verifies each entry's CRC
        if where == "APK" and name.endswith(".imy"):
            require(approved(name), "Unapproved entry " + name)
            with zipfile.ZipFile(io.BytesIO(data)) as child:
                libs += inspect(child, mode, name)
            continue
        # No other compressed application archives belong in either mode.
        require(not embedded_zip(data), "Unexpected archive " + name)
        if name.endswith(".so"):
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


def approved(name):
    """Where the build puts code and data. Anything else in the APK is refused, whatever it holds."""
    if name in ("AndroidManifest.xml", "resources.arsc", "classes.dex", "assets/THIRD_PARTY.txt"):
        return True
    part = name.split("/")
    if part[0] in ("res", "META-INF"):
        return not name.lower().endswith((".dex", ".jar", ".apk", ".so", ".py", ".pyc", ".imy"))
    if part[0] == "lib":
        return len(part) == 3 and part[1] in ABIS and part[2].endswith(".so")
    if part[:2] == ["assets", "chaquopy"]:
        return (len(part) == 3 and part[2] in CHAQUOPY) or (
            len(part) >= 5 and part[2] == "bootstrap-native" and part[3] in ABIS and name.endswith(".so"))
    return False


def manifest(data):
    """Read the compiled manifest: its attributes, permissions and components with their launcher filter."""
    kind, _, size = struct.unpack_from("<HHI", data, 0)
    require(kind == 3 and size == len(data), "Not a compiled manifest")
    strings, found, stack, pos = [], {"permissions": [], "components": []}, [], 8
    while pos < size:
        kind, head, length = struct.unpack_from("<HHI", data, pos)
        require(length >= 8 and pos + length <= size, "Damaged manifest")
        if kind == 1:
            count, _, flags, start = struct.unpack_from("<IIII", data, pos + 8)
            for i in range(count):
                at = pos + start + struct.unpack_from("<I", data, pos + head + 4 * i)[0]
                if flags & 0x100:
                    at += 2 if data[at] & 0x80 else 1
                    n = data[at] & 0x7f
                    if data[at] & 0x80:
                        n, at = n << 8 | data[at + 1], at + 1
                    strings.append(data[at + 1:at + 1 + n].decode("utf-8"))
                else:
                    n, = struct.unpack_from("<H", data, at)
                    if n & 0x8000:
                        n, at = (n & 0x7fff) << 16 | struct.unpack_from("<H", data, at + 2)[0], at + 2
                    strings.append(data[at + 2:at + 2 + 2 * n].decode("utf-16-le"))
        elif kind == 0x0102:
            tag = strings[struct.unpack_from("<I", data, pos + 20)[0]]
            start, each, count = struct.unpack_from("<HHH", data, pos + 24)
            values = {}
            for i in range(count):
                _, key, raw, _, _, form, value = struct.unpack_from("<IIiHBBI", data, pos + 16 + start + each * i)
                values[strings[key]] = strings[value] if form == 3 else bool(value) if form == 0x12 else str(value)
            if tag in ("manifest", "application"):
                found.update((key, values[key]) for key in ("package", "versionCode", "versionName", "debuggable")
                             if key in values)
            elif tag.startswith("uses-permission"):
                cap = "30" if values.get("name") == "android.permission.BLUETOOTH" else None
                require(tag == "uses-permission" and values.get("maxSdkVersion") == cap,
                        "Permissions do not match the required SDK range")
                found["permissions"].append(values.get("name"))
            elif tag in ("activity", "activity-alias", "service", "receiver", "provider"):
                found["components"].append({"tag": tag, "name": values.get("name"),
                                            "exported": values.get("exported"), "filter": set(),
                                            "service_type": values.get("foregroundServiceType")})
            elif tag in ("action", "category") and "intent-filter" in stack and found["components"]:
                found["components"][-1]["filter"].add(values.get("name"))
            stack.append(tag)
        elif kind == 0x0103:
            stack.pop()
        pos += length
    return found


def direct_flag(data):
    """The value of BuildConfig.DIRECT compiled into classes.dex: the choice the Java policy was built with."""
    require(data[:4] == b"dex\n", "Not a dex file")
    string_off, type_count, type_off = struct.unpack_from("<III", data, 0x3c)
    field_off, = struct.unpack_from("<I", data, 0x54)
    class_count, class_off = struct.unpack_from("<II", data, 0x60)

    def uleb(at):
        value = shift = 0
        while True:
            value |= (data[at] & 0x7f) << shift
            at, shift = at + 1, shift + 7
            if not data[at - 1] & 0x80:
                return value, at

    def text(index):
        _, at = uleb(struct.unpack_from("<I", data, string_off + 4 * index)[0])
        return data[at:data.index(b"\0", at)].decode("utf-8", "replace")

    for i in range(class_count):
        cls, _, _, _, _, _, body, initial = struct.unpack_from("<8I", data, class_off + 32 * i)
        if text(struct.unpack_from("<I", data, type_off + 4 * cls)[0]) != "L" + PACKAGE.replace(".", "/") + "/BuildConfig;":
            continue
        require(body, "BuildConfig has no fields")
        statics, at = uleb(body)
        for _ in range(3):
            _, at = uleb(at)
        names, field = [], 0
        for _ in range(statics):
            step, at = uleb(at)
            _, at = uleb(at)
            field += step
            names.append(text(struct.unpack_from("<I", data, field_off + 8 * field + 4)[0]))
        require("DIRECT" in names, "BuildConfig has no DIRECT constant")
        count, at = uleb(initial) if initial else (0, 0)
        # Initial values follow field order. A field past the end of the list holds false.
        for position in range(min(count, names.index("DIRECT") + 1)):
            form, argument = data[at] & 0x1f, data[at] >> 5
            require(form not in (0x1c, 0x1d), "Unexpected BuildConfig value")
            if position == names.index("DIRECT"):
                require(form == 0x1f, "BuildConfig.DIRECT is not a boolean")
                return bool(argument)
            at += 1 + (0 if form in (0x1e, 0x1f) else argument + 1)
        return False
    raise ValueError("No BuildConfig class in classes.dex")


def check_manifest(found, mode):
    require(found.get("package") == PACKAGE, "Unexpected application ID")
    require((found.get("versionCode"), found.get("versionName")) == VERSIONS[mode],
            f"Version {found.get('versionCode')} {found.get('versionName')} is not the {mode} allocation")
    require(found.get("debuggable") is not True, "Debuggable build")
    wanted = TRANSPORT | (BACKGROUND if mode == "private" else set())
    require(sorted(found["permissions"]) == sorted("android.permission." + name for name in wanted),
            f"Permissions do not match the {mode} build")
    parts = {(part["tag"], part["name"]): part for part in found["components"]}
    require(len(parts) == len(found["components"]), "Duplicate component")
    wanted = {("activity", PACKAGE + ".MainActivity")}
    if mode == "private":
        wanted.add(("service", PACKAGE + ".SessionService"))
    require(set(parts) == wanted, f"Components do not match the {mode} build")
    for key, part in parts.items():
        launcher = key[0] == "activity"
        # An intent filter exports by default on old platforms. Every component must say so itself.
        require(part["exported"] is launcher, "Only the launcher Activity may be exported")
        if not launcher:
            require(part["service_type"] == "16", "Expected connectedDevice service type")
        require(part["filter"] == ({"android.intent.action.MAIN", "android.intent.category.LAUNCHER"}
                                   if launcher else set()), "Unexpected intent filter")


def check(path, mode):
    """Raise ValueError unless the APK is a complete build of exactly this mode. Returns the native library count."""
    require(mode in VERSIONS, "Mode must be direct or private")
    with zipfile.ZipFile(path) as apk:
        count = inspect(apk, mode)
        require(count > 0, "No native libraries")
        for name in apk.namelist():
            require(approved(name), "Unapproved entry " + name)
        require(apk.read("assets/THIRD_PARTY.txt") == (ASSETS / "assets/THIRD_PARTY.txt").read_bytes(),
                "Rebuild for current licenses")
        for abi in ABIS:
            apk.getinfo(f"lib/{abi}/libpython3.13.so")
            apk.getinfo(f"assets/chaquopy/requirements-{abi}.imy")
        with zipfile.ZipFile(io.BytesIO(apk.read("assets/chaquopy/app.imy"))) as source:
            targets = source_targets(mode)
            require(set(source.namelist()) == {f.name for f in targets}, f"App files do not match the {mode} build")
            for file in targets:
                require(source.read(file.name) == file.read_bytes(), "Rebuild for " + file.name)
            audit_local_imports(targets)
        with zipfile.ZipFile(io.BytesIO(apk.read("assets/chaquopy/requirements-common.imy"))) as deps:
            pinned = {"rns-1.6.2", "lxmf-0.9.4", "cryptography-42.0.8", "pyserial-3.5",
                      "pycparser-3.12", "cffi-1.17.1", "chaquopy_libffi-3.3"}
            found = {n.split(".dist-info/")[0] for n in deps.namelist() if n.endswith(".dist-info/METADATA")}
            require(found == pinned, "Bundled Python requirements changed")
        check_manifest(manifest(apk.read("AndroidManifest.xml")), mode)
        require(direct_flag(apk.read("classes.dex")) is (mode == "direct"),
                f"The Java policy was not compiled for the {mode} build")
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=sorted(VERSIONS), help="the build mode this APK must be")
    parser.add_argument("apk", nargs="?", type=Path)
    args = parser.parse_args()
    path = args.apk or ROOT / "app/build" / args.mode / "outputs/apk/alpha/app-alpha.apk"
    count = check(path, args.mode)
    print(f"Checked {args.mode} mode, manifest, Java policy, sources, notices, requirements, CRCs "
          f"and {count} native libraries.")
    print("SHA256", hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
