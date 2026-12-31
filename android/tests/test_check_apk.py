"""Offline checks of check_apk.py against synthetic APKs. No build, signing, device or network is used.

Each archive is assembled in memory from the real application sources and notices, a manifest and a
BuildConfig class encoded here in the compiled formats, and stand-in native libraries. One fault at a
time is then introduced. The compiled formats are also read from real build outputs where Gradle is
available. That check is not part of this file.
"""
import io
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile

HERE = Path(__file__).resolve().parent
ANDROID = HERE.parent
sys.path.insert(0, str(ANDROID))
import check_apk  # noqa: E402

PACKAGE = check_apk.PACKAGE
LAUNCHER = [("action", {"name": "android.intent.action.MAIN"}, []),
            ("category", {"name": "android.intent.category.LAUNCHER"}, [])]
PINS = ("rns-1.6.2", "lxmf-0.9.4", "cryptography-42.0.8", "pyserial-3.5", "pycparser-3.12", "cffi-1.17.1",
        "chaquopy_libffi-3.3")
# One aligned loadable segment, as the checker requires of every native library.
ELF = (b"\x7fELF\x02\x01" + bytes(26) + struct.pack("<Q", 64) + bytes(14) + struct.pack("<HH", 56, 1) + bytes(6)
       + struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 64, 64, 16384))


def axml(tree):
    """Encode (tag, attributes, children) as a compiled manifest with UTF-16 strings."""
    strings, body = [], []

    def index(text):
        if text not in strings:
            strings.append(text)
        return strings.index(text)

    def element(tag, values, children):
        fields = b""
        for key, value in values.items():
            form, data = (3, index(value)) if isinstance(value, str) else (0x12, -1 & 0xffffffff if value else 0) \
                if isinstance(value, bool) else (0x10, value)
            fields += struct.pack("<IIiHBBI", 0xffffffff, index(key), data if form == 3 else -1, 8, 0, form, data)
        body.append(struct.pack("<HHIIIIIHHHHHH", 0x0102, 16, 36 + len(fields), 1, 0xffffffff, 0xffffffff,
                                index(tag), 20, 20, len(values), 0, 0, 0) + fields)
        for child in children:
            element(*child)
        body.append(struct.pack("<HHIIIII", 0x0103, 16, 24, 1, 0xffffffff, 0xffffffff, index(tag)))

    element(*tree)
    data = b"".join(struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0" for s in strings)
    offsets, at = [], 0
    for s in strings:
        offsets.append(at)
        at += 4 + 2 * len(s)
    data += bytes(-len(data) % 4)
    pool = struct.pack("<HHIIIIII", 1, 28, 28 + 4 * len(strings) + len(data), len(strings), 0, 0,
                       28 + 4 * len(strings), 0) + struct.pack("<%dI" % len(strings), *offsets) + data
    chunks = pool + b"".join(body)
    return struct.pack("<HHI", 3, 8, 8 + len(chunks)) + chunks


def tree(mode, permissions=None, components=None, code=None, name=None, package=PACKAGE, application=None):
    version = check_apk.VERSIONS[mode]
    if permissions is None:
        permissions = sorted(check_apk.TRANSPORT | (check_apk.BACKGROUND if mode == "private" else set()))
    if components is None:
        components = [("activity", {"name": PACKAGE + ".MainActivity", "exported": True},
                       [("intent-filter", {}, LAUNCHER)])]
        if mode == "private":
            components.append(("service", {"name": PACKAGE + ".SessionService", "exported": False,
                                           "foregroundServiceType": 16}, []))
    return ("manifest", {"package": package, "versionCode": int(code or version[0]), "versionName": name or version[1]},
            [("uses-permission", {"name": "android.permission." + p,
                                  **({"maxSdkVersion": 30} if p == "BLUETOOTH" else {})}, []) for p in permissions]
            + [("application", application or {}, components)])


def dex(direct, explicit=True, owner=PACKAGE + ".BuildConfig", field="DIRECT"):
    """A dex file holding one class with two static constants: an int, then the boolean."""
    strings = ["L" + owner.replace(".", "/") + ";", "VERSION_CODE", field]
    text = [bytes([len(s)]) + s.encode() + b"\0" for s in strings]
    string_ids = 0x70
    type_ids = string_ids + 4 * len(strings)
    field_ids = type_ids + 4
    class_defs = field_ids + 16
    at = class_defs + 32
    offsets = []
    for item in text:
        offsets.append(at)
        at += len(item)
    body, initial = at, at + 8
    # Two static fields. Their initial values follow in the same order. A trailing false may be left out.
    values = bytes([2 if explicit or direct else 1, 0x04, 35]) + (bytes([0x1f | direct << 5]) if explicit or direct else b"")
    out = bytearray(b"dex\n035\0" + bytes(0x68))
    struct.pack_into("<II", out, 0x38, len(strings), string_ids)
    struct.pack_into("<II", out, 0x40, 1, type_ids)
    struct.pack_into("<II", out, 0x50, 2, field_ids)
    struct.pack_into("<II", out, 0x60, 1, class_defs)
    out += struct.pack("<3I", *offsets) + struct.pack("<I", 0)
    out += struct.pack("<HHI", 0, 0, 1) + struct.pack("<HHI", 0, 0, 2)
    out += struct.pack("<8I", 0, 0x11, 0xffffffff, 0, 0xffffffff, 0, body, initial)
    out += b"".join(text) + bytes([2, 0, 0, 0, 0, 0x19, 1, 0x19]) + values
    return bytes(out)


def archive(entries):
    out = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # A duplicate name is written on purpose.
        with zipfile.ZipFile(out, "w") as target:
            for name, data in entries:
                target.writestr(name, data)
    return out.getvalue()


def sources(mode):
    files = [ANDROID.parent / "messenger/messenger.py", ANDROID / "app/src/main/python/android_runtime.py",
             ANDROID / "app/src/main/python/radio_runtime.py"]
    if mode == "private":
        files += [ANDROID.parent / "messenger" / name for name in sorted(check_apk.MAILBOX)]
    return [(f.name, f.read_bytes()) for f in files]


def apk(mode, change=None, **manifest):
    """The entries of a complete synthetic APK of one mode, after an optional change to them."""
    parts = {
        "AndroidManifest.xml": axml(tree(mode, **manifest)),
        "classes.dex": dex(mode == "direct"),
        "resources.arsc": b"",
        "assets/THIRD_PARTY.txt": (ANDROID / "app/src/main/assets/THIRD_PARTY.txt").read_bytes(),
        "assets/chaquopy/app.imy": sources(mode),
        "assets/chaquopy/build.json": b"{}",
        "assets/chaquopy/requirements-common.imy": [(pin + ".dist-info/METADATA", b"") for pin in PINS],
    }
    for abi in check_apk.ABIS:
        parts[f"lib/{abi}/libpython3.13.so"] = ELF
        parts[f"assets/chaquopy/requirements-{abi}.imy"] = [("native.so", ELF)]
    extra = change(parts) if change else None
    entries = [(name, archive(data) if isinstance(data, list) else data) for name, data in parts.items()]
    return archive(entries + (extra or []))


def put(name, data):
    return lambda parts: parts.__setitem__(name, data)


def into(name, entry, data=b""):
    return lambda parts: parts[name].append((entry, data))


def other(mode):
    return "private" if mode == "direct" else "direct"


class CheckApk(unittest.TestCase):
    def verdict(self, data, mode):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.apk"
            path.write_bytes(data)
            try:
                check_apk.check(path, mode)
            except ValueError as refused:
                return str(refused)
            return None

    def test_selected_sources_refuse_unpackaged_static_local_imports(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            main = folder / "entry.py"
            helper = folder / "peer_cache_test.py"
            helper.write_text("VALUE = 1\n", encoding="utf-8")
            imports = ("import peer_cache_test", "import peer_cache_test as cache",
                       "from peer_cache_test import VALUE", "from .peer_cache_test import VALUE",
                       "from . import peer_cache_test", "def later():\n    import peer_cache_test",
                       "if False:\n    from peer_cache_test import VALUE")
            for statement in imports:
                with self.subTest(statement=statement):
                    main.write_text(statement + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "Unpackaged local application module"):
                        check_apk.audit_local_imports([main])
                    check_apk.audit_local_imports([main, helper])

    def test_complete_apk_requires_explicit_local_helpers_and_exact_bytes(self):
        original = {mode: check_apk.source_targets(mode) for mode in ("direct", "private")}
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            main = folder / "messenger.py"
            main.write_bytes(original["direct"][0].read_bytes() + b"\nimport peer_cache_test\n")
            helper, leaf = folder / "peer_cache_test.py", folder / "peer_leaf_test.py"
            helper.write_text("VALUE = 1\n", encoding="utf-8")
            leaf.write_text("VALUE = 2\n", encoding="utf-8")
            for mode in ("direct", "private"):
                with self.subTest(mode=mode):
                    targets = [main] + original[mode][1:]
                    payload = lambda files: put("assets/chaquopy/app.imy",
                                               [(file.name, file.read_bytes()) for file in files])
                    with mock.patch.object(check_apk, "source_targets", return_value=targets) as selection:
                        # The APK is otherwise complete and every selected file matches its source.
                        self.assertIn("Unpackaged local application module",
                                      self.verdict(apk(mode, payload(targets)), mode))
                        selected = targets + [helper]
                        selection.return_value = selected
                        self.assertIn("App files do not match", self.verdict(apk(mode, payload(targets)), mode))
                        complete = apk(mode, payload(selected))
                        self.assertIsNone(self.verdict(complete, mode))
                        helper.write_text("VALUE = 3\n", encoding="utf-8")
                        self.assertIn("Rebuild for peer_cache_test.py", self.verdict(complete, mode))
                        # A selected new helper must not hide its own omitted local import.
                        helper.write_text("from peer_leaf_test import VALUE\n", encoding="utf-8")
                        self.assertIn("Unpackaged local application module",
                                      self.verdict(apk(mode, payload(selected)), mode))
                        selection.return_value = selected + [leaf]
                        self.assertIsNone(self.verdict(apk(mode, payload(selected + [leaf])), mode))
                        helper.write_text("VALUE = 1\n", encoding="utf-8")

    def test_static_local_import_parse_errors_do_not_expose_source(self):
        with tempfile.TemporaryDirectory() as temp:
            broken = Path(temp) / "private_source_name.py"
            broken.write_text("def invalid(private source content\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^Cannot audit static application imports\\.$"):
                check_apk.audit_local_imports([broken])

    def test_each_mode_accepts_only_itself(self):
        for mode in ("direct", "private"):
            with self.subTest(mode=mode):
                self.assertIsNone(self.verdict(apk(mode), mode))
                # The payload is read first: a whole build of the other mode fails on its Python files.
                self.assertIn("App files do not match the private build" if mode == "direct"
                              else "Mailbox code mailbox_api.py in assets/chaquopy/app.imy",
                              self.verdict(apk(mode), other(mode)))

    def test_one_part_of_the_other_mode_is_refused(self):
        """A build in which the three mode-driven parts disagree, one part at a time."""
        for mode in ("direct", "private"):
            cases = {
                "Python payload": (put("assets/chaquopy/app.imy", sources(other(mode))),
                                   "Mailbox code mailbox_api.py" if mode == "direct" else "App files do not match"),
                "manifest permissions": (put("AndroidManifest.xml", axml(tree(mode, permissions=sorted(
                    check_apk.TRANSPORT | (check_apk.BACKGROUND if mode == "direct" else set()))))),
                    "Permissions do not match"),
                "manifest service": (put("AndroidManifest.xml", axml(tree(mode, components=tree(other(mode))[2][-1][2]))),
                                     "Components do not match"),
                "Java policy": (put("classes.dex", dex(mode != "direct")), "Java policy was not compiled"),
                "Java policy with the value left out": (put("classes.dex", dex(mode != "direct", explicit=False)),
                                                        "Java policy was not compiled"),
            }
            for name, (change, message) in cases.items():
                with self.subTest(mode=mode, part=name):
                    self.assertIn(message, self.verdict(apk(mode, change), mode) or "accepted")

    def test_mailbox_code_is_refused_wherever_it_hides(self):
        for name, mode, change, message in (
                ("receiver module in the Direct app archive", "direct",
                 into("assets/chaquopy/app.imy", "mailbox_sync.py"), "Mailbox code mailbox_sync.py"),
                ("compiled copy in the Direct app archive", "direct",
                 into("assets/chaquopy/app.imy", "__pycache__/mailbox_api.cpython-313.pyc"), "Mailbox code"),
                ("module among the Direct requirements", "direct",
                 into("assets/chaquopy/requirements-common.imy", "RNS/mailbox_store.py"), "Mailbox code RNS/mailbox_store.py"),
                ("module loose in the Direct assets", "direct", put("assets/mailbox_receive.py", b""), "Mailbox code"),
                ("sender module in the Direct app archive", "direct",
                 into("assets/chaquopy/app.imy", "mailbox_submit.py"), "Mailbox code mailbox_submit.py"),
                ("sender bridge in the Direct app archive", "direct",
                 into("assets/chaquopy/app.imy", "mailbox_deposit.py"), "Mailbox code mailbox_deposit.py"),
                ("journal in the Direct app archive", "direct",
                 into("assets/chaquopy/app.imy", "mailbox_journal.py"), "Mailbox code mailbox_journal.py"),
                ("operator in the Private app archive", "private",
                 into("assets/chaquopy/app.imy", "mailbox_proof.py"), "Mailbox code mailbox_proof.py"),
                ("receiver module among the Private requirements", "private",
                 into("assets/chaquopy/requirements-common.imy", "mailbox_api.py"), "Mailbox code mailbox_api.py"),
                ("receiver module in a Private subfolder", "private",
                 into("assets/chaquopy/app.imy", "extra/mailbox_api.py"), "Mailbox code extra/mailbox_api.py")):
            with self.subTest(case=name):
                self.assertIn(message, self.verdict(apk(mode, change), mode) or "accepted")

    def test_chaquopy_directories_and_zip_constants(self):
        def valid(parts):
            parts["assets/chaquopy/stdlib-common.imy"] = [
                ("java/", b""), ("zipimport.pyc", b"PK\x05\x06" + b"x" * 28)]
        for mode in ("direct", "private"):
            self.assertIsNone(self.verdict(apk(mode, valid), mode))
            for name, data in (("java/", b"extra"), ("../", b""), ("/", b""), ("bad//", b"")):
                change = into("assets/chaquopy/requirements-common.imy", name, data)
                self.assertIsNotNone(self.verdict(apk(mode, change), mode))

    def test_unexpected_archive_and_permission_variants(self):
        for mode in ("direct", "private"):
            child = archive([("mailbox_api.pyc", b"synthetic")])
            for change in (put("res/raw/extra.zip", child), put("META-INF/note.bin", child),
                           into("assets/chaquopy/requirements-common.imy", "extra.zip", child)):
                with self.subTest(mode=mode, change=change):
                    self.assertIn("Unexpected archive", self.verdict(apk(mode, change), mode) or "accepted")
            for variant in ("extra", "cap", "service"):
                if variant == "service" and mode != "private":
                    continue
                children = tree(mode)
                if variant == "extra":
                    children[2].append(("uses-permission-sdk-23", {"name": "android.permission.POST_NOTIFICATIONS"}, []))
                elif variant == "cap":
                    next(v for _, v, _ in children[2] if "maxSdkVersion" in v).pop("maxSdkVersion")
                else:
                    children[2][-1][2][-1][1].pop("foregroundServiceType")
                with self.subTest(mode=mode, variant=variant):
                    self.assertIsNotNone(self.verdict(apk(mode, put("AndroidManifest.xml", axml(children))), mode))

    def test_duplicates_and_unapproved_entries_are_refused(self):
        for name, change, message in (
                ("duplicate top-level name", lambda parts: [("classes.dex", dex(False))], "Duplicate entry in APK"),
                ("duplicate name in the app archive", into("assets/chaquopy/app.imy", "messenger.py", b"pass\n"),
                 "Duplicate entry in assets/chaquopy/app.imy"),
                ("second dex file", put("classes2.dex", dex(True)), "Unapproved entry classes2.dex"),
                ("loose Python file", put("assets/extra.py", b""), "Unapproved entry assets/extra.py"),
                ("extra Chaquopy archive", put("assets/chaquopy/extra.imy", []), "Unapproved entry assets/chaquopy/extra.imy"),
                ("library for another ABI", put("lib/armeabi-v7a/libextra.so", ELF), "Unapproved entry lib/armeabi-v7a"),
                ("code among the resources", put("res/raw/payload.dex", b""), "Unapproved entry res/raw/payload.dex"),
                ("unknown top-level file", put("payload.bin", b""), "Unapproved entry payload.bin"),
                ("extra file in the app archive", into("assets/chaquopy/app.imy", "extra.py"), "App files do not match"),
                ("changed application source", lambda parts: parts.__setitem__("assets/chaquopy/app.imy",
                    [(n, d + b"\n" if n == "messenger.py" else d) for n, d in parts["assets/chaquopy/app.imy"]]),
                 "Rebuild for messenger.py"),
                ("changed notices", put("assets/THIRD_PARTY.txt", b"changed"), "Rebuild for current licenses"),
                ("changed requirement pin", lambda parts: parts["assets/chaquopy/requirements-common.imy"].append(
                    ("extra-1.0.dist-info/METADATA", b"")), "Bundled Python requirements changed"),
                ("unaligned native library", put("lib/x86_64/libpython3.13.so", ELF[:-8] + struct.pack("<Q", 4096)),
                 "Unaligned ELF"),
                ("private key file", put("META-INF/release.jks", b""), "Private file")):
            for mode in ("direct", "private"):
                with self.subTest(case=name, mode=mode):
                    self.assertIn(message, self.verdict(apk(mode, change), mode) or "accepted")

    def test_the_manifest_exports_only_the_launcher(self):
        main = ("activity", {"name": PACKAGE + ".MainActivity", "exported": True}, [("intent-filter", {}, LAUNCHER)])
        service = ("service", {"name": PACKAGE + ".SessionService", "exported": False}, [])
        for name, mode, manifest, message in (
                ("second exported activity", "direct", {"components": [main, ("activity", {"name": PACKAGE + ".Other",
                                                                                           "exported": True}, [])]},
                 "Components do not match"),
                ("launcher not marked exported", "direct", {"components": [("activity", {"name": PACKAGE + ".MainActivity"},
                                                                            [("intent-filter", {}, LAUNCHER)])]},
                 "Only the launcher Activity may be exported"),
                ("launcher with another action", "direct", {"components": [(main[0], main[1], [("intent-filter", {}, LAUNCHER + [
                    ("action", {"name": "android.intent.action.VIEW"}, [])])])]}, "Unexpected intent filter"),
                ("exported service", "private", {"components": [main, ("service", {"name": service[1]["name"],
                                                                                   "exported": True}, [])]},
                 "Only the launcher Activity may be exported"),
                ("service without an exported attribute", "private", {"components": [main, ("service", {"name": service[1]["name"]}, [])]},
                 "Only the launcher Activity may be exported"),
                ("receiver", "private", {"components": [main, service, ("receiver", {"name": PACKAGE + ".Boot",
                                                                                     "exported": False}, [])]},
                 "Components do not match"),
                ("provider", "direct", {"components": [main, ("provider", {"name": PACKAGE + ".Files", "exported": False}, [])]},
                 "Components do not match"),
                ("one extra permission", "direct", {"permissions": sorted(check_apk.TRANSPORT) + ["WAKE_LOCK"]},
                 "Permissions do not match"),
                ("one missing permission", "private", {"permissions": sorted(check_apk.TRANSPORT | check_apk.BACKGROUND)[1:]},
                 "Permissions do not match"),
                ("permission declared twice", "direct", {"permissions": sorted(check_apk.TRANSPORT) + ["INTERNET"]},
                 "Permissions do not match"),
                ("another application ID", "direct", {"package": PACKAGE + ".other"}, "Unexpected application ID"),
                ("earlier version code", "direct", {"code": 34}, "is not the direct allocation"),
                ("Private name on the Direct code", "direct", {"name": "0.1.0-alpha71"}, "is not the direct allocation"),
                ("debuggable", "private", {"application": {"debuggable": True}}, "Debuggable build")):
            with self.subTest(case=name):
                self.assertIn(message, self.verdict(apk(mode, **manifest), mode) or "accepted")

    def test_the_policy_constant_must_be_present(self):
        for name, data, message in (
                ("no BuildConfig class", dex(True, owner=PACKAGE + ".Other"), "No BuildConfig class"),
                ("no DIRECT constant", dex(True, field="OTHER"), "BuildConfig has no DIRECT constant"),
                ("not a dex file", b"zip\n" + bytes(200), "Not a dex file")):
            with self.subTest(case=name):
                self.assertIn(message, self.verdict(apk("direct", put("classes.dex", data)), "direct") or "accepted")
        self.assertIs(check_apk.direct_flag(dex(True)), True)
        self.assertIs(check_apk.direct_flag(dex(False)), False)
        self.assertIs(check_apk.direct_flag(dex(False, explicit=False)), False)

    def test_the_source_manifests_match_what_the_checker_expects(self):
        """The Direct manifest is the main one. Everything for background running is in the Private overlay."""
        import xml.etree.ElementTree as xml
        name = "{http://schemas.android.com/apk/res/android}name"
        exported = "{http://schemas.android.com/apk/res/android}exported"
        main = xml.parse(ANDROID / "app/src/main/AndroidManifest.xml").getroot()
        added = xml.parse(ANDROID / "app/src/privateMode/AndroidManifest.xml").getroot()
        short = lambda root: sorted(p.get(name).rsplit(".", 1)[1] for p in root.iter("uses-permission"))
        self.assertEqual(short(main), sorted(check_apk.TRANSPORT))
        self.assertEqual(short(added), sorted(check_apk.BACKGROUND))
        self.assertEqual([(part.tag, part.get(name), part.get(exported)) for part in main.find("application")],
                         [("activity", ".MainActivity", "true")])
        self.assertEqual([(part.tag, part.get(name), part.get(exported)) for part in added.find("application")],
                         [("service", ".SessionService", "false")])
        gradle = (ANDROID / "app/build.gradle").read_text(encoding="utf-8")
        for mode, (code, version) in check_apk.VERSIONS.items():
            self.assertIn(code, gradle, mode)
            self.assertIn("'" + version + "'", gradle, mode)

    def test_the_command_requires_an_expected_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.apk"
            path.write_bytes(apk("direct"))
            run = lambda *args: subprocess.run([sys.executable, "-IB", str(ANDROID / "check_apk.py"), *args],
                                               capture_output=True, text=True, timeout=60)
            good = run("--mode", "direct", str(path))
            self.assertEqual(good.returncode, 0, good.stderr)
            self.assertIn("Checked direct mode", good.stdout)
            self.assertEqual(run(str(path)).returncode, 2)
            self.assertEqual(run("--mode", "public", str(path)).returncode, 2)
            self.assertEqual(run("--mode", "Direct", str(path)).returncode, 2)
            wrong = run("--mode", "private", str(path))
            self.assertNotEqual(wrong.returncode, 0)
            self.assertNotIn("Checked", wrong.stdout)


if __name__ == "__main__":
    unittest.main()
