"""Makes or checks the network kit's own venv on Windows, from six local wheel files and without a network.

Usage, from any folder, through the launcher beside this file:

    transport-relay\\setup-windows.bat install "WHEELS"
    transport-relay\\setup-windows.bat check

install makes KIT\\venv, where KIT is the folder above this file's folder. It needs Windows, CPython 3.11, 64-bit,
no KIT\\venv yet, and a folder WHEELS whose wheel files are exactly the six that requirements-windows.txt beside
this file pins by SHA-256. It reviews all of that first and makes nothing if any of it is wrong. Then it makes the
venv without the computer's own packages, installs the six files with pip (no index, no dependencies beyond the
lock, hashes required), and checks the result as check does.

check changes nothing. It runs pip check in KIT\\venv and asks that venv's Python which packages it has, where
they load from and which cryptography Reticulum chose.

Neither command downloads, upgrades pip, replaces or deletes a venv, makes a profile or opens a radio. If install
stops after the venv was begun, the partial venv stays where it is and is named: delete it yourself, then install
again. Exit code 0: done and checked. 2: refused, nothing made or changed. 1: stopped or failed a check. MIT."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import sysconfig

HERE = Path(__file__).resolve().parent
LOCK = HERE / "requirements-windows.txt"
VENV = HERE.parent / "venv"  # the venv that relay.bat beside this file uses
# What the lock must pin. The hashes are read from the lock, never from here.
PINS = {"rns": "1.6.2", "lxmf": "0.9.4", "pyserial": "3.5", "cryptography": "46.0.4", "cffi": "2.0.0",
        "pycparser": "3.0"}
MODULES = ("RNS", "LXMF", "serial", "cryptography", "cffi", "pycparser", "_cffi_backend")
PROVIDER = "openssl, PyCA " + PINS["cryptography"]  # what Reticulum answers when it uses that package
PIP = ("-m", "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir")
# Runs in the venv's Python. Importing these packages opens no port and makes no file.
PROBE = r'''
import importlib, importlib.metadata, json, site, sys, sysconfig
from pathlib import Path
venv, base = Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()
expected = Path(sys.argv[1]).resolve()
if (venv != expected or venv == base or site.ENABLE_USER_SITE or
    sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 11) or
    sysconfig.get_platform() != "win-amd64"):
    raise SystemExit("Refused before dependency imports: not this kit's isolated Windows CPython 3.11 venv")
for entry in sys.path:
    location = Path(entry).resolve()
    if not (location.is_relative_to(venv) or location.is_relative_to(base) and
            not any(part.lower() == "site-packages" for part in location.parts)):
        raise SystemExit("Refused before dependency imports: outside import search path")
origins = {}
for name in sys.argv[2:]:
    try:
        origins[name] = str(getattr(importlib.import_module(name), "__file__", None))
    except Exception as error:
        origins[name] = "not importable (" + type(error).__name__ + ")"
rns = sys.modules.get("RNS")
files = {Path(m.__file__).resolve() for m in list(sys.modules.values()) if getattr(m, "__file__", None)}
print(json.dumps(dict(
    python=sys.version_info[:3], implementation=sys.implementation.name, platform=sysconfig.get_platform(),
    executable=sys.executable, prefix=sys.prefix, base=sys.base_prefix, user_site=bool(site.ENABLE_USER_SITE),
    packages={d.metadata["Name"].lower(): d.version for d in importlib.metadata.distributions()},
    origins=origins, provider=rns.Cryptography.backend() if rns else None,
    outside=sorted(str(f) for f in files if not (f.is_relative_to(venv) or
                   f.is_relative_to(base) and "site-packages" not in f.parts)))))
'''


class Refused(Exception):
    """Found before anything was made or changed."""


class Stopped(Exception):
    """A step failed, or the finished venv is not the pinned set."""


def python_problem():
    if (os.name, sys.implementation.name, sys.version_info[:2], struct.calcsize("P"), sysconfig.get_platform()) \
            != ("nt", "cpython", (3, 11), 8, "win-amd64"):
        return (f"This needs Windows with CPython 3.11, 64-bit. This is {sys.implementation.name} "
                f"{sys.version.split()[0]}, {struct.calcsize('P') * 8}-bit, {sysconfig.get_platform()}.")


def read_lock():
    """The SHA-256 of each package's wheel file, if the lock is exactly the six expected pins."""
    path = LOCK
    try:
        text = path.read_text(encoding="ascii")
    except (OSError, UnicodeError) as error:
        raise Refused(f"{path} cannot be read: {error}")
    hashes = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        pin = re.fullmatch(r"([a-z]+)==([0-9.]+) --hash=sha256:([0-9a-f]{64})", line)
        if not pin or pin[1] in hashes or PINS.get(pin[1]) != pin[2]:
            raise Refused(f"{path} is not the lock this setup knows. This line is not expected: {line}")
        hashes[pin[1]] = pin[3]
    if len(hashes) != len(PINS):
        raise Refused(f"{path} is not the lock this setup knows: it pins {len(hashes)} packages, not {len(PINS)}.")
    return hashes


def admit(folder, hashes):
    """Refuses unless the wheel files in the folder are exactly the six of the lock."""
    wrong = []
    try:
        wheels = sorted(p for p in folder.iterdir() if p.name.lower().endswith(".whl"))
        for name, version in PINS.items():
            found = [p for p in wheels if p.name.lower().startswith(f"{name}-{version}-")]
            if len(found) != 1:
                wrong.append(f"{name} {version}: {'more than one' if found else 'no'} wheel file")
            else:
                with found[0].open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != hashes[name]:
                        wrong.append(f"{found[0].name}: its SHA-256 is not the one in the lock")
            wheels = [p for p in wheels if p not in found]
    except OSError as error:
        raise Refused(f"The wheel folder {folder} cannot be read: {error}")
    wrong += [f"{p.name}: not one of the six files" for p in wheels]
    if wrong:
        raise Refused(f"The wheel files in {folder} are not the six of the lock:\n  " + "\n  ".join(wrong))


def run(argv, capture=False):
    # pip --isolated still reads machine/site configuration and PIP_CONFIG_FILE.
    # The documented setup must never inherit a configured install target.
    environment = dict(os.environ, PIP_CONFIG_FILE=os.devnull)
    return subprocess.run([str(a) for a in argv], cwd=HERE.parent, stdin=subprocess.DEVNULL,
                          capture_output=capture, text=capture, env=environment)


def step(argv):
    code = run(argv).returncode
    if code:
        raise Stopped(f"it ended with exit code {code}")


def judge(report):
    """What is wrong with the venv, from what its own Python reported."""
    def same(one, other):
        return Path(one).resolve() == Path(other).resolve()
    site = (VENV / "Lib" / "site-packages").resolve()
    wrong = []
    if (report["implementation"], report["python"][:2], report["platform"]) != ("cpython", [3, 11], "win-amd64"):
        wrong.append("its Python is not CPython 3.11, 64-bit, for Windows")
    if not (same(report["executable"], VENV / "Scripts" / "python.exe") and same(report["prefix"], VENV)
            and not same(report["base"], VENV)):
        wrong.append(f"its Python runs as {report['executable']} with prefix {report['prefix']}, not as this venv")
    if report["user_site"]:
        wrong.append("it uses per-user packages")
    for name, version in PINS.items():
        if report["packages"].get(name) != version:
            wrong.append(f"{name} is {report['packages'].get(name, 'not installed')}, not {version}")
    extra = sorted(set(report["packages"]) - set(PINS) - {"pip", "setuptools"})
    if extra:
        wrong.append("it has other packages too: " + ", ".join(extra))
    for module, origin in report["origins"].items():
        if not Path(origin).resolve().is_relative_to(site):
            wrong.append(f"{module} is {origin}, not a file under {site}")
    if report["outside"]:
        wrong.append("it loaded code from outside the venv and its Python: " + ", ".join(report["outside"]))
    if report["provider"] != PROVIDER:
        wrong.append(f"Reticulum's cryptography is {report['provider']}, not {PROVIDER}")
    return wrong


def inspect():
    """Reject an unsafe venv before running it, then verify imports and dependencies."""
    python = VENV / "Scripts" / "python.exe"
    try:
        settings = (VENV / "pyvenv.cfg").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        settings = ""
    flags = [line.partition("=")[2].strip().lower() for line in settings.splitlines()
             if line.partition("=")[0].strip().lower() == "include-system-site-packages"]
    if flags != ["false"]:
        raise Stopped("venv\\pyvenv.cfg does not say include-system-site-packages = false exactly once; "
                      "refused before starting its Python")
    # The probe checks its stdlib-only identity/prefix before importing packages.
    # Run it before pip too, so a different interpreter cannot supply global pip.
    probe = run([python, "-IB", "-c", PROBE, VENV, *MODULES], capture=True)
    if probe.returncode:
        raise Stopped("its Python refused the isolated probe: " +
                      (probe.stderr.strip().splitlines() or ["no diagnostic"])[-1])
    try:
        report = json.loads(probe.stdout)
    except ValueError:
        raise Stopped("its Python could not report the pinned environment") from None
    print("Python {}.{}.{}, {}: {}".format(*report["python"], report["platform"], report["executable"]))
    print("Packages: " + ", ".join(f"{name} {version}" for name, version in sorted(report["packages"].items())))
    for module, origin in report["origins"].items():
        print(f"  {module} loads from {origin}")
    print(f"Reticulum's cryptography: {report['provider']}")
    wrong = judge(report)
    if run([python, "-IB", *PIP, "check"]).returncode:
        wrong.append("pip check found a missing or conflicting package (see above)")
    if wrong:
        raise Stopped("this venv is not the pinned set:\n  " + "\n  ".join(wrong))


def main(argv):
    install = len(argv) == 2 and argv[0] == "install"
    if not install and argv != ["check"]:
        print(__doc__)
        return 2
    stage = "the review"
    try:
        if python_problem():
            raise Refused(python_problem())
        hashes = read_lock()
        if not install and not (VENV / "Scripts" / "python.exe").is_file():
            raise Refused(f"There is no venv at {VENV}. Make it with install.")
        if install:
            if os.path.lexists(VENV):
                raise Refused(f"{VENV} exists already. install only makes a new venv and replaces nothing. Look "
                              "at this one with check. To start again, delete it yourself first.")
            wheels = Path(argv[1]).resolve()
            admit(wheels, hashes)
            print(f"The six wheel files in {wheels} are the ones the lock pins. Making {VENV}")
            stage = "making the venv"
            step([sys.executable, "-IB", "-m", "venv", VENV])
            stage = "pip install"
            step([VENV / "Scripts" / "python.exe", "-IB", *PIP, "install", "--no-index", "--find-links", wheels,
                  "--no-deps", "--require-hashes", "-r", LOCK])
        stage = "the check of the venv"
        inspect()
    except Refused as error:
        print(f"Refused: {error}\nNothing was made or changed.")
        return 2
    except (Stopped, OSError, KeyboardInterrupt) as error:
        print(f"Setup stopped at {stage}: {str(error) or type(error).__name__}")
        if not install:
            print("check installs and repairs nothing. Do not run the relay with this venv. To start again, "
                  f"delete {VENV} yourself, then run install.")
        elif os.path.lexists(VENV):
            print(f"A partial venv was left at {VENV}. Setup deletes nothing. Do not run the relay with it. "
                  "When you know the cause, delete that folder yourself, then run install again.")
        else:
            print(f"No folder {VENV} was made.")
        return 1
    print(("Installed and checked: " if install else "Checked, nothing changed: ") + str(VENV))
    return 0


if __name__ == "__main__":
    if not sys.flags.isolated:
        raise SystemExit("Run transport-relay\\setup-windows.bat: it starts this file with python -IB.")
    sys.stdout.reconfigure(errors="backslashreplace", line_buffering=True)  # in step with what pip prints
    raise SystemExit(main(sys.argv[1:]))
