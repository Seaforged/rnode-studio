"""Checks of the Transport relay on one computer, with disposable identities and 127.0.0.1 only. No radio, serial
port, real profile or network outside this computer is used.

Review: the interface.config rules and the session length, in this process. Commands: create, check, cancel,
refusals and status in separate processes; check and a cancelled start run under an audit hook that records every
socket, process and file write. Forwarding: one relay started through its own command line and two endpoint
processes (endpoint.py: pinned RNS and LXMF with Messenger's router class) that each have one TCP client to it. Signed LXMF text in both
directions, duplicate ownership, stop, a restart with a second exchange and the end of a one-minute session. Production stamp costs:
the first announcements can take minutes on one CPU core.

    python -IB transport-relay/tests/test_relay.py
Set RELAY_EVIDENCE to a file path to keep the forwarding run's observations as JSON."""
import contextlib
import io
import json
import os
from pathlib import Path
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import transport_relay as relay  # noqa: E402

RELAY = [sys.executable, "-IB", str(HERE.parent / "transport_relay.py")]
ENDPOINT = [sys.executable, "-IB", str(HERE / "endpoint.py")]
# The only socket event before Reticulum starts: platform.uname(), which pinned RNS's netinfo calls at import, reads
# this computer's name. It creates no socket and sends nothing.
LOCAL_NAME = ["socket.gethostname", None]
PATHS_WAIT = 900  # seconds for both endpoints to learn each other: two first stamps at production cost, one core each
AUDITED = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
seen = []
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
def hook(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn")):
        seen.append([event, None])
    elif event == "open" and isinstance(args[2], int) and args[2] & WRITE:
        seen.append([event, os.fspath(args[0]) if not isinstance(args[0], int) else args[0]])
sys.addaudithook(hook)
import transport_relay
code = transport_relay.main(sys.argv[2:])
print("AUDIT " + json.dumps(dict(code=code, seen=seen, serial="serial" in sys.modules,
                                 started=transport_relay.RNS.Reticulum.get_instance() is not None)), file=sys.stderr)
"""


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        return True
    except OSError:
        return False


def until(test, seconds, step=0.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = test()
        if found:
            return found
        time.sleep(step)
    return test()


def config(port, **change):
    text = relay.TEMPLATE.decode().replace("REPLACE-WITH-A-PORT", str(port))
    for old, new in change.items():
        text = text.replace(old.replace("__", " = "), new)
    return text.encode()


class Workspace:
    """A private temporary root with its own home and temporary folder for every process started here."""
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="transport-relay-test-")).resolve()
        for name in ("home", "tmp"):
            (self.root / name).mkdir()
        self.env = dict(os.environ, HOME=str(self.root / "home"), USERPROFILE=str(self.root / "home"),
                        TEMP=str(self.root / "tmp"), TMP=str(self.root / "tmp"), TMPDIR=str(self.root / "tmp"))

    def run(self, *args, answer=None):
        return subprocess.run(RELAY + [str(a) for a in args], input=answer, capture_output=True, text=True,
                              env=self.env, timeout=120)

    def profile(self, name, port=None):
        path = self.root / name
        made = self.run("create", path)
        assert made.returncode == 0, made.stdout
        if port is not None:
            (path / "interface.config").write_bytes(config(port))
        return path, made.stdout.split("Transport identity: ")[1].split()[0]

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


class Review(unittest.TestCase):
    def refused(self, data):
        with self.assertRaises(relay.Refused) as caught:
            relay.review(data)
        return str(caught.exception)

    def test_the_template_with_a_port_becomes_one_canonical_configuration(self):
        found = relay.review(config(4242))
        self.assertEqual((found["name"], found["port"]), ("Local hub", 4242))
        self.assertEqual(found["config"], b"[reticulum]\nshare_instance = no\nenable_transport = yes\n[interfaces]\n"
                         b"[[Local hub]]\ntype = TCPServerInterface\nenabled = yes\nlisten_ip = 127.0.0.1\n"
                         b"listen_port = 4242\n")
        loose = b"# x\r\n[reticulum]\r\n  share_instance = False  # off\r\n  enable_transport = On\r\n[interfaces]\r\n" \
                b"  [[Local hub]]\r\n    type = TCPServerInterface\r\n    enabled = true\r\n    listen_ip = 127.0.0.1\r\n" \
                b"    listen_port = 4242\r\n"
        self.assertEqual(relay.review(loose)["config"], found["config"])
        self.assertIn("on an RNode", self.refused(config(4242).replace(b"TCPServerInterface", b"RNodeInterface")))

    def test_anything_else_is_refused_without_repeating_its_value(self):
        cases = {
            "share_instance = no": [config(4242, share_instance__no="share_instance = yes"),
                                    config(4242, share_instance__no="")],
            "enable_transport = yes": [config(4242, enable_transport__yes="enable_transport = no"),
                                       config(4242, enable_transport__yes="")],
            "may hold only share_instance": [config(4242, enable_transport__yes=f"enable_transport = yes\n{line}")
                                             for line in ("enable_remote_management = yes", "respond_to_probes = yes",
                                                          "discover_interfaces = yes", "rpc_key = 00",
                                                          "shared_instance_type = tcp", "panic_on_interface_error = yes")],
            "only [reticulum] and [interfaces]": [config(4242) + b"[logging]\nloglevel = 7\n",
                                                  config(4242) + b"[stamps]\ndestination_cost = 8\n",
                                                  b"[interfaces]\n" + config(4242).split(b"[interfaces]\n")[1]],
            "exactly one interface": [config(4242) + b"[[Other]]\ntype = TCPServerInterface\n",
                                      config(4242).split(b"[[")[0]],
            "cannot run Transport on an RNode": [config(4242, type__TCPServerInterface="type = RNodeInterface")],
            "must be TCPServerInterface": [config(4242, type__TCPServerInterface=f"type = {kind}")
                                           for kind in ("TCPClientInterface", "AutoInterface", "UDPInterface",
                                                        "BackboneInterface", "I2PInterface", "SerialInterface")],
            "listen_ip must be 127.0.0.1": [config(4242).replace(b"listen_ip = 127.0.0.1", b"listen_ip = " + ip)
                                            for ip in (b"0.0.0.0", b"::1", b"localhost", b"192.168.77.5",
                                                       b"127.0.0.2")],
            "from 1024 to 65535": [config(port) for port in ("80", "0", "1023", "65536", "070000", "4242.0", "-1")],
            "listen_port only": [config(4242, enabled__yes="enabled = yes\nport = 4242")],
            "listens on 127.0.0.1 only": [config(4242, enabled__yes="enabled = yes\ndevice = lo"),
                                          config(4242, enabled__yes="enabled = yes\nprefer_ipv6 = yes")],
            "default mode": [config(4242, enabled__yes="enabled = yes\nmode = gateway")],
            "no interface access codes": [config(4242, enabled__yes="enabled = yes\nnetwork_name = labnet"),
                                          config(4242, enabled__yes="enabled = yes\npassphrase = secret")],
            "never publishes": [config(4242, enabled__yes="enabled = yes\ndiscoverable = yes")],
            "outside the relay's template": [config(4242, enabled__yes="enabled = yes\nbitrate = 9600")],
            "say enabled = yes": [config(4242, enabled__yes="enabled = no")],
            "appears twice": [config(4242, enabled__yes="enabled = yes\nenabled = yes")],
            "% references": [config(4242).replace(b"type = TCPServerInterface", b"type = %(x)s")],
            "without control characters": [config(4242).replace(b"# The", b"# \x07The"), b"\xef\xbb\xbf" + config(4242)],
            "UTF-8": [config(4242).replace(b"# The", b"# \xff")],
            "1 to 16384 bytes": [b"", config(4242) + b"#" * relay.LIMIT],
            "Name the interface": [config(4242).replace(b"[[Local hub]]", b"[[" + b"x" * 49 + b"]]"),
                                   config(4242).replace(b"[[Local hub]]", b"[[hub!]]")],
            "section of its own": [config(4242) + b"[[[sub]]]\nkey = 1\n"],
            "needs a listen_port line": [config(4242).replace(b"listen_port = 4242\n", b"")],
        }
        for phrase, variants in cases.items():
            for data in variants:
                said = self.refused(data)
                self.assertIn(phrase, said, data)
                for secret in ("192.168.77.5", "secret", "labnet", "070000", "9600"):
                    self.assertNotIn(secret, said)

    def test_the_session_is_a_whole_number_of_minutes_from_1_to_1440(self):
        self.assertEqual([relay._minutes(text) for text in ("1", "60", "1440")], [1, 60, 1440])
        for text in ("0", "1441", "-5", "1.5", "60s", "", " 5", "99999"):
            with self.assertRaises(relay.Refused):
                relay._minutes(text)


class Commands(unittest.TestCase):
    def setUp(self):
        self.space = Workspace()
        self.addCleanup(self.space.close)

    def audited(self, *args, answer=None):
        run = subprocess.run([sys.executable, "-IB", "-c", AUDITED, str(HERE.parent)] + [str(a) for a in args],
                             input=answer, capture_output=True, text=True, env=self.space.env, timeout=120)
        line, = [line for line in run.stderr.splitlines() if line.startswith("AUDIT ")]
        return run.stdout, json.loads(line[6:])

    def test_create_makes_one_private_profile_with_its_own_identity_and_never_reuses_a_path(self):
        profile, identity = self.space.profile("relay")
        self.assertEqual(sorted(p.relative_to(profile).as_posix() for p in profile.rglob("*")),
                         ["interface.config", "relay.json", "reticulum", "reticulum/storage",
                          "reticulum/storage/transport_identity"])
        key = profile.joinpath(*relay.IDENTITY).read_bytes()
        self.assertEqual(relay.RNS.Identity.from_bytes(key).hash.hex(), identity)
        again = self.space.run("create", profile)
        self.assertEqual(again.returncode, 1)
        self.assertIn("already exists", again.stdout)
        self.assertEqual(profile.joinpath(*relay.IDENTITY).read_bytes(), key)
        self.assertNotEqual(self.space.profile("other")[1], identity)
        self.assertIn("absolute path", self.space.run("create", "relative").stdout)
        self.assertEqual(list((self.space.root / "home").iterdir()), [])

    def test_check_and_a_cancelled_start_open_nothing(self):
        port = free_port()
        profile, identity = self.space.profile("relay", port)
        before = sorted(p.relative_to(profile).as_posix() for p in profile.rglob("*"))
        said, seen = self.audited("check", profile, "30")
        self.assertIn(f"Transport identity: {identity}", said)
        self.assertIn(f"127.0.0.1 port {port}", said)
        self.assertIn("Nothing was opened or started.", said)
        self.assertEqual(seen, dict(code=0, seen=[LOCAL_NAME], serial=False, started=False))
        locks = [str(profile / "lock")]  # the profile's own lock, as the mailbox operator takes it
        for answer in ("no\n", "", "Yes\n", "y\n"):
            said, seen = self.audited("start", profile, "30", answer=answer)
            self.assertIn("Type yes to run Transport", said)
            self.assertIn("Nothing was started. No interface was opened.", said)
            self.assertEqual((seen["code"], seen["serial"], seen["started"]), (1, False, False))
            self.assertEqual(sorted({path for event, path in seen["seen"] if event == "open"}), locks, seen)
            self.assertEqual([item for item in seen["seen"] if item[0] != "open"], [LOCAL_NAME])
            self.assertFalse(listening(port))
        self.assertEqual(sorted(p.relative_to(profile).as_posix() for p in profile.rglob("*")), sorted(before + ["lock"]))

    def test_invalid_profiles_and_sessions_are_refused_before_the_question(self):
        port = free_port()
        profile, _ = self.space.profile("relay")
        for args in (("start", profile, "30"), ("check", profile, "30")):
            said = self.space.run(*args, answer="yes\n")
            self.assertEqual(said.returncode, 1)
            self.assertIn("listen_port must be a whole number", said.stdout)
        (profile / "interface.config").write_bytes(config(port))
        for minutes in ("0", "1441", "ten"):
            said = self.space.run("start", profile, minutes, answer="yes\n")
            self.assertIn("whole number of minutes", said.stdout)
            self.assertNotIn("Type yes", said.stdout)
        self.assertEqual(self.space.run("start", profile).returncode, 2)  # no session length: usage only
        missing = self.space.run("start", self.space.root / "nowhere", "30", answer="yes\n")
        self.assertIn("is not a relay profile", missing.stdout)
        key = profile.joinpath(*relay.IDENTITY)
        key.write_bytes(b"\0" * 10)
        for command in (("check", profile, "30"), ("start", profile, "30"), ("status", profile)):
            said = self.space.run(*command, answer="yes\n")
            self.assertIn("Transport identity is damaged", said.stdout)
            self.assertNotIn("Type yes", said.stdout)
        self.assertEqual(key.read_bytes(), b"\0" * 10)  # Reticulum never ran to replace it
        self.assertFalse((profile / "reticulum" / "config").exists())
        self.assertFalse(listening(port))

    def test_status_and_stop_of_a_relay_that_is_not_running(self):
        profile, identity = self.space.profile("relay")
        self.assertEqual(self.space.run("status", profile).stdout, f"Relay: stopped\nTransport identity: {identity}\n")
        self.assertEqual(self.space.run("stop", profile).stdout, "The relay is not running.\n")


class Lifecycle(unittest.TestCase):
    """The startup cancellation and cleanup boundaries, without opening an interface."""
    def setUp(self):
        self.space = Workspace()
        self.addCleanup(self.space.close)
        self.profile, _ = self.space.profile("relay", free_port())
        lock = relay._lock

        def tracked_lock(path):
            held = lock(path)
            if held is not None:
                self.addCleanup(held.close)
            return held

        patcher = mock.patch.object(relay, "_lock", side_effect=tracked_lock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stop_received_while_waiting_for_yes_prevents_start(self):
        def answer(_):
            (self.profile / "stop").write_bytes(b"")
            return "yes"

        with mock.patch.object(relay.RNS, "Reticulum") as constructor, \
                mock.patch.object(relay, "_claim", side_effect=AssertionError("must not claim a port")) as claim, \
                mock.patch.object(relay, "_free", side_effect=AssertionError("must not bind a port")) as free, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(relay.start(self.profile, "1", ask=answer), 1)
        constructor.assert_not_called()
        claim.assert_not_called()
        free.assert_not_called()
        self.assertFalse((self.profile / "reticulum" / "config").exists())

    @contextlib.contextmanager
    def running(self):
        server = SimpleNamespace(online=True, spawned_interfaces=[], rxb=0, txb=0)
        events = []

        def exit_process(code):
            raise SystemExit(code)

        with contextlib.ExitStack() as stack:
            constructor = stack.enter_context(mock.patch.object(relay.RNS, "Reticulum"))
            constructor.exit_handler.side_effect = lambda: events.append("reticulum")
            workers = stack.enter_context(mock.patch.object(relay, "_end_workers"))
            workers.side_effect = lambda: events.append("workers")
            stack.enter_context(mock.patch.object(relay, "_effective", return_value=None))
            stack.enter_context(mock.patch.object(relay, "_own_interfaces", return_value=[server]))
            stack.enter_context(mock.patch.object(relay, "_claim", return_value=self.space.root / "port.lock"))
            stack.enter_context(mock.patch.object(relay, "_free", return_value=True))
            stack.enter_context(mock.patch.object(relay, "_own"))
            stack.enter_context(mock.patch.object(relay.signal, "signal"))
            stack.enter_context(mock.patch.object(relay.time, "sleep", side_effect=lambda _:
                                                (self.profile / "stop").write_bytes(b"")))
            stack.enter_context(mock.patch.object(relay.os, "_exit", side_effect=exit_process))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            yield constructor, events

    def test_status_unlink_failure_does_not_skip_orderly_shutdown(self):
        unlink = Path.unlink

        def shared_status(path, *args, **kwargs):
            if path == self.profile / "status" and path.exists():
                raise PermissionError("a status reader still holds the file")
            return unlink(path, *args, **kwargs)

        with self.running() as (_, events), mock.patch.object(Path, "unlink", autospec=True,
                                                            side_effect=shared_status):
            with self.assertRaises(SystemExit) as ended:
                relay.start(self.profile, "1", ask=lambda _: "yes")
        self.assertEqual(ended.exception.code, 0)
        self.assertEqual(events, ["reticulum", "workers"])
        self.assertTrue((self.profile / "status").exists())  # ignored once the profile lock is free

    def test_loop_failure_still_shuts_down_reticulum_and_workers(self):
        with self.running() as (_, events), mock.patch.object(relay._Record, "tick",
                                                             side_effect=RuntimeError("loop failed")):
            with self.assertRaisesRegex(RuntimeError, "loop failed"):
                relay.start(self.profile, "1", ask=lambda _: "yes")
        self.assertEqual(events, ["reticulum", "workers"])

    def test_reticulum_shutdown_failure_still_ends_workers(self):
        with self.running() as (constructor, events):
            constructor.exit_handler.side_effect = RuntimeError("shutdown failed")
            with self.assertRaisesRegex(RuntimeError, "shutdown failed"):
                relay.start(self.profile, "1", ask=lambda _: "yes")
        self.assertEqual(events, ["workers"])


class Line:
    """A child process whose output lines are collected as they arrive."""
    def __init__(self, argv, env, answer=None, log=None):
        self.log = open(log, "wb") if log else None  # keeps a child's own log lines out of its answers
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.log or subprocess.STDOUT, text=True, encoding="utf-8",
                                     errors="replace", env=env)
        self.lines, self.queue = [], queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        if answer is not None:
            self.proc.stdin.write(answer)
            self.proc.stdin.close()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.append(line)
            self.queue.put(line)
        self.queue.put(None)

    def text(self):
        return "".join(self.lines)

    def wait_for(self, phrase, seconds):
        return until(lambda: phrase in self.text(), seconds)

    def end(self, seconds):
        try:
            return self.proc.wait(max(seconds, 1))
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return self.proc.wait(10)
        finally:
            if self.log:
                self.log.close()


class Endpoint(Line):
    def __init__(self, folder, port, env):
        super().__init__(ENDPOINT + [str(folder), str(port)], env, log=f"{folder}.log")
        self.info = self.answer(120)

    def answer(self, seconds):
        while True:
            line = self.queue.get(timeout=seconds)
            assert line is not None, "endpoint exited: see its log"
            return json.loads(line)

    def ask(self, *command, seconds=60):
        self.proc.stdin.write(json.dumps(command) + "\n")
        self.proc.stdin.flush()
        return self.answer(seconds)


class Forwarding(unittest.TestCase):
    """One relay and two endpoints through the whole lifecycle. Each step depends on the one before."""
    def setUp(self):
        self.space = Workspace()
        self.children = []
        self.addCleanup(self.space.close)
        self.addCleanup(lambda: [child.end(5) for child in self.children if child.proc.poll() is None])
        self.evidence = dict(rns=relay.RNS.__version__, python=sys.version.split()[0], platform=sys.platform)

    def start(self, profile, minutes, answer="yes\n"):
        child = Line(RELAY + ["start", str(profile), str(minutes)], self.space.env, answer)
        self.children.append(child)
        return child

    def exchange(self, a, b, label):
        """Signed DIRECT text one way, then the other: each recipient's inbox and each sender's delivery proof. One
        message at a time. RNS 1.6.2 stops a link request's proof of work after 15 s, which here ends about two link
        attempts in five, and LXMF gives up after five. A message LXMF gave up on is sent again, as a person would,
        at most three times. Every send and LXMF attempt is recorded."""
        started, record = time.monotonic(), []
        for sender, receiver, which in ((a, b, "first"), (b, a, "second")):
            text = f"{label}: from the {which} endpoint"
            arrived = lambda: [m for m in receiver.ask("status")["inbox"] if m["text"] == text]
            sends = []
            while not arrived() and len(sends) < 3:
                sends.append(sender.ask("send", receiver.info["address"], text))
                until(lambda: arrived() or sends[-1] in sender.ask("status")["failed"], 240, 1)
            self.assertEqual(arrived(), [dict(source=sender.info["address"], text=text, signed=True, direct=True)],
                             {key: sender.ask("status")[key] for key in ("attempts", "delivered", "failed")})
            self.assertTrue(until(lambda: sends[-1] in sender.ask("status")["delivered"], 60, 1), label)
            attempts = sender.ask("status")["attempts"]
            record.append(dict(sends=len(sends), lxmf_delivery_attempts=[attempts[sent] for sent in sends]))
        return dict(seconds=round(time.monotonic() - started, 1), messages=record)

    def test_two_endpoints_exchange_signed_text_only_through_the_relay(self):
        port, busy = free_port(), socket.socket()
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        profile, identity = self.space.profile("relay", port)
        twin, _ = self.space.profile("twin", port)
        squatted, _ = self.space.profile("squatted", busy.getsockname()[1])

        hub = self.start(profile, 10)
        self.assertTrue(hub.wait_for("Transport relay running until", 60), hub.text())
        self.assertTrue(listening(port))
        again = self.space.run("start", profile, "10", answer="yes\n")
        self.assertEqual((again.returncode, "already running" in again.stdout, "Type yes" in again.stdout),
                         (1, True, False))
        second = self.space.run("start", twin, "10", answer="yes\n")
        self.assertEqual((second.returncode, "Another Transport relay" in second.stdout), (1, True))
        self.assertFalse((twin / "reticulum" / "config").exists())
        foreign = self.space.run("start", squatted, "10", answer="yes\n")
        self.assertEqual((foreign.returncode, "in use by another program" in foreign.stdout), (1, True))
        self.assertFalse((squatted / "reticulum" / "config").exists())
        busy.close()

        a, b = (Endpoint(self.space.root / name, port, self.space.env) for name in ("a", "b"))
        self.children += [a, b]
        for end in (a, b):
            self.assertEqual({k: end.info[k] for k in ("interfaces", "kind", "target", "standalone", "transport")},
                             dict(interfaces=1, kind="TCPClientInterface", target=["127.0.0.1", port], standalone=True,
                                  transport=False))
        self.assertTrue(until(lambda: "Programs connected now: 2" in self.space.run("status", profile).stdout, 30))
        started = time.monotonic()
        a.ask("announce"), b.ask("announce")
        learned = until(lambda: all(x.ask("path", y.info["address"])["known"] for x, y in ((a, b), (b, a))),
                        PATHS_WAIT, 2)
        self.evidence["paths_learned_s"] = round(time.monotonic() - started, 1)
        self.assertTrue(learned, hub.text())
        for x, y in ((a, b), (b, a)):
            self.assertEqual(x.ask("path", y.info["address"]), dict(known=True, hops=2, via=identity))
        before = self.space.run("status", profile).stdout
        self.evidence["exchange"] = self.exchange(a, b, "first session")
        after = self.space.run("status", profile).stdout
        self.evidence["status_after_exchange"] = after.splitlines()[3:8]
        count = lambda text, word: int(text.split("Bytes through the interface: ")[1].split(f" {word}")[0]
                                       .split(", ")[-1])
        self.assertGreater(count(after, "received"), count(before, "received"))
        self.assertGreater(count(after, "sent"), count(before, "sent"))
        self.assertIn("Programs connected now: 2", after)

        stopped = self.space.run("stop", profile)
        self.assertEqual(stopped.returncode, 0)
        self.assertEqual(hub.end(30), 0)
        self.assertIn(f"Stopped with the stop command. 127.0.0.1 port {port} is free again.", hub.text())
        self.assertFalse(listening(port))
        self.assertTrue(until(lambda: not a.ask("status")["online"] and not b.ask("status")["online"], 30))
        self.assertEqual(self.space.run("status", profile).stdout.split("\n")[0], "Relay: stopped")

        again = self.start(profile, 10)
        self.assertTrue(again.wait_for("Transport relay running until", 60), again.text())
        self.assertIn(f"Transport identity: {identity}", self.space.run("status", profile).stdout)
        self.assertTrue(until(lambda: a.ask("status")["online"] and b.ask("status")["online"], 40))
        a.ask("announce"), b.ask("announce")
        self.assertTrue(until(lambda: "Cached path entries: 2" in self.space.run("status", profile).stdout,
                              60, 1))
        self.assertEqual(a.ask("path", b.info["address"])["via"], identity)
        self.evidence["restart_exchange"] = self.exchange(a, b, "after restart")
        self.assertEqual(self.space.run("stop", profile).returncode, 0)
        self.assertEqual(again.end(30), 0)

        # The end of a session, apart from any exchange, so that no transfer can outlast it.
        last = self.start(profile, 1)
        self.assertTrue(last.wait_for("Transport relay running until", 60), last.text())
        began = time.monotonic()
        self.assertTrue(until(lambda: "Programs connected now: 2" in self.space.run("status", profile).stdout, 40))
        self.assertEqual(last.end(60 + 30 - (time.monotonic() - began)), 0)
        self.evidence["session_end_after_start_s"] = round(time.monotonic() - began, 1)
        self.assertIn(f"The session ended. 127.0.0.1 port {port} is free again.", last.text())
        self.assertFalse(listening(port))
        self.assertTrue(until(lambda: not a.ask("status")["online"] and not b.ask("status")["online"], 30))
        self.assertIn(f"Transport identity: {identity}", self.space.run("status", profile).stdout)

        private = {end.info[key] for end in (a, b) for key in ("address", "identity")} | {"from the first", "from the second"}
        shown = hub.text() + again.text() + last.text() + before + after + stopped.stdout
        self.assertEqual([p for p in private if p in shown], [])
        for end in (a, b):
            self.assertTrue(end.ask("stop"))
            self.assertEqual(end.end(30), 0)
        self.assertEqual(list((self.space.root / "home").iterdir()), [])
        self.evidence["relay_output"] = [line.rstrip() for line in hub.lines + again.lines + last.lines
                                         if not line.startswith(("Profile:", "Transport identity:"))][-12:]
        if os.environ.get("RELAY_EVIDENCE"):
            Path(os.environ["RELAY_EVIDENCE"]).write_text(json.dumps(self.evidence, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
