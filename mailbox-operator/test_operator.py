"""Offline checks of the mailbox operator's commands, on Windows and Linux: profile refusals, the recipient list, the
lock, stop, announce, announcement preparation, the Windows port rule, missing prerequisites, the question before any
radio start and the kit recipe. No radio port is ever opened: start is only answered with no, and on Linux its port is a pseudo-terminal. A
running operator is stood in for by this process holding the profile's lock. Preparation runs in the pinned libraries'
own router, queue and worker thread without interfaces; only the proof of work is replaced. The kit check needs a git
checkout.

    python -IB mailbox-operator/test_operator.py"""
import atexit
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit
import mailbox_operator as op
import usb_profile

ADDRESS = "0123456789abcdef" * 2  # a syntactically valid delivery address; no such recipient exists


def config(port):
    return ("[reticulum]\nshare_instance = no\nenable_transport = no\n\n[interfaces]\n[[RNode]]\n"
            f"type = RNodeInterface\nenabled = yes\nport = {port}\nfrequency = 868000000\nbandwidth = 125000\n"
            "txpower = 14\nspreadingfactor = 8\ncodingrate = 5\n").encode()


def quiet(func, *args, **kwargs):
    said = io.StringIO()
    with redirect_stdout(said):
        result = func(*args, **kwargs)
    return result, said.getvalue()


def refusal(func, *args, **kwargs):
    try:
        quiet(func, *args, **kwargs)
    except (op.Refused, usb_profile.Refused) as reason:
        return str(reason)
    raise AssertionError("not refused")


class Operator(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="operator-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.profile = self.root / "operator"

    def made(self):
        self.assertEqual(quiet(op.create, self.profile)[0], 0)
        return self.profile

    def test_a_windows_port_is_a_com_port_and_nothing_else(self):
        self.assertEqual(usb_profile.review(config("COM5"), windows=True)["port"], "COM5")
        self.assertEqual(usb_profile.review(config("COM999"), windows=True)["port"], "COM999")
        for port in ("/dev/ttyUSB0", "COM0", "COM1000", "com5", "\\\\.\\COM5", "COM5:", "tcp://host", "REPLACE"):
            self.assertIn("COM port", refusal(usb_profile.review, config(port), windows=True), port)
        self.assertIn("serial device", refusal(usb_profile.review, config("COM5")))  # Linux still wants /dev

    def test_create_makes_one_new_profile_and_never_reuses_a_path(self):
        self.made()
        self.assertEqual(sorted(p.relative_to(self.profile).as_posix() for p in self.profile.rglob("*")),
                         ["identity", "lxmf", "lxmf/messagestore", "operator.json", "radio.config", "recipients",
                          "reticulum"])
        identity = (self.profile / "identity").read_bytes()
        self.assertIn("already exists", refusal(op.create, self.profile))
        self.assertEqual((self.profile / "identity").read_bytes(), identity)
        self.assertIn("does not exist", refusal(op.create, self.root / "missing" / "operator"))
        self.assertFalse((self.root / "missing").exists())
        self.assertIn("absolute path", refusal(op._profile, "operator"))
        self.assertIn("absolute path", refusal(op._profile, str(self.root / ".." / "operator")))

    def test_only_a_complete_profile_is_used_and_nothing_is_created_for_one_that_is_not(self):
        for command in (op.start, op.status, op.stop):
            self.assertIn("not an operator profile", refusal(command, self.profile))
            self.assertFalse(self.profile.exists())
        self.profile.mkdir(mode=0o700)
        self.assertIn("not an operator profile", refusal(op.status, self.profile))
        self.assertEqual(list(self.profile.iterdir()), [])
        shutil.rmtree(self.profile)
        self.made()
        (self.profile / "operator.json").write_bytes(op.MARKER.replace(b"1}", b"2}"))
        self.assertIn("not an operator profile", refusal(op.status, self.profile))
        (self.profile / "operator.json").write_bytes(op.MARKER)
        (self.profile / "identity").unlink()
        self.assertIn("identity", refusal(op.status, self.profile))
        self.assertFalse((self.profile / "identity").exists())
        (self.profile / "identity").write_bytes(b"\0" * 10)
        self.assertIn("damaged", refusal(op.status, self.profile))

    def test_the_recipient_list_is_explicit_and_bounded(self):
        self.made()
        self.assertIn("lists nobody", refusal(op._recipients, self.profile))
        (self.profile / "recipients").write_text(f"# people\n{ADDRESS}\n{ADDRESS.upper()}  # again\n")
        self.assertEqual(op._recipients(self.profile), {bytes.fromhex(ADDRESS)})
        (self.profile / "recipients").write_text(f"{ADDRESS}\n{ADDRESS[:-1]}\n")
        self.assertIn("line 2", refusal(op._recipients, self.profile))
        (self.profile / "recipients").write_text("".join(f"{n:032x}\n" for n in range(op.MAX_RECIPIENTS + 1)))
        self.assertIn("at most 64", refusal(op._recipients, self.profile))

    def test_one_process_at_a_time_and_stop_when_none_runs(self):
        self.made()
        held = op._lock(self.profile)
        self.assertIsNotNone(held)
        self.addCleanup(held.close)
        self.assertIsNone(op._lock(self.profile))
        (self.profile / "recipients").write_text(ADDRESS + "\n")
        self.assertIn("already running", refusal(op.start, self.profile, ask=lambda _: "yes"))
        self.assertIn("Operator: running", quiet(op.status, self.profile)[1])
        held.close()
        self.assertIn("Operator: stopped", quiet(op.status, self.profile)[1])
        (self.profile / "stop").write_bytes(b"")
        (self.profile / "announce").write_bytes(b"")
        self.assertEqual(quiet(op.stop, self.profile), (0, "The operator is not running.\n"))
        self.assertFalse((self.profile / "stop").exists() or (self.profile / "announce").exists())

    def test_start_asks_first_and_anything_but_yes_starts_nothing(self):
        self.made()
        (self.profile / "recipients").write_text(ADDRESS + "\n")
        self.assertIn("Line 9", refusal(op.start, self.profile, ask=lambda _: "yes"))  # the template's port
        if os.name == "nt":
            port = "COM5"  # never opened: the answer is no
        else:
            master, slave = os.openpty()
            port = os.ttyname(slave)
            os.close(slave)
            self.addCleanup(os.close, master)
        (self.profile / "radio.config").write_bytes(config(port))
        for answer in ("no", "", "YES", "yes please"):
            for name in ("stop", "announce"):  # left by an earlier run: never acted on
                (self.profile / name).write_bytes(b"")
            asked = []
            code, said = quiet(op.start, self.profile, ask=lambda prompt: asked.append(prompt) or answer)
            self.assertEqual((code, asked), (1, ["Type yes to bring this radio online: "]), answer)
            self.assertIn(f"Serial port: {port}", said)
            self.assertTrue(said.endswith("Nothing was started and the port was not opened.\n"), answer)
            self.assertFalse((self.profile / "stop").exists() or (self.profile / "announce").exists())
        self.assertFalse((self.profile / "reticulum" / "config").exists())
        self.assertNotIn("app", sys.modules)  # Linux Messenger's radio start was never imported

    def test_announce_asks_only_a_running_operator_and_one_request_waits_at_a_time(self):
        request = self.profile / "announce"
        self.assertIn("not an operator profile", refusal(op.announce, self.profile))
        self.made()
        self.assertIn("not running", refusal(op.announce, self.profile))
        self.assertFalse(request.exists())
        held = op._lock(self.profile)  # the running operator
        self.addCleanup(held.close)
        with mock.patch.object(op, "REQUEST_WAIT", 2):
            threading.Timer(0.5, request.unlink).start()  # the operator takes it
            code, said = quiet(op.announce, self.profile)
            self.assertEqual(code, 0)
            self.assertTrue(said.startswith("Announcement requested. LXMF sends it about 20 seconds later"), said)
            self.assertFalse(request.exists())
            code, said = quiet(op.announce, self.profile)  # nothing takes this one within the wait
            self.assertEqual(code, 0)
            self.assertTrue(said.startswith("The request is waiting."), said)
            self.assertTrue(request.exists())
            self.assertEqual(quiet(op.announce, self.profile)[1].split(".")[0],
                             "An announcement request is already waiting for this operator")
            request.unlink()
            threading.Timer(0.3, held.close).start()  # the operator stops without taking it
            code, said = quiet(op.announce, self.profile)
            self.assertEqual((code, said), (1, "The operator stopped before it announced. Nothing was announced, "
                                               "and the request was removed.\n"))
            self.assertFalse(request.exists())

    def test_the_running_operator_makes_at_most_one_announcement_per_gap(self):
        self.made()
        router = mock.Mock()
        request = self.profile / "announce"
        request.write_bytes(b"")
        now = time.monotonic()
        self.assertEqual(op._take_request(self.profile, router, now), now)  # too soon after the last
        self.assertTrue(request.exists())
        self.assertEqual(router.announce_propagation_node.call_count, 0)
        made, said = quiet(op._take_request, self.profile, router, now - op.ANNOUNCE_GAP)
        self.assertGreaterEqual(made, now)  # Windows ticks about every 16 ms
        self.assertEqual((said, router.announce_propagation_node.call_count), ("Announcement requested.\n", 1))
        self.assertFalse(request.exists())
        self.assertEqual(op._take_request(self.profile, router, now - op.ANNOUNCE_GAP), now - op.ANNOUNCE_GAP)
        self.assertEqual(router.announce_propagation_node.call_count, 1)  # no request, no announcement

    def test_missing_prerequisites_are_named_before_any_command(self):
        self.assertIsNone(op._lacking("status"))
        with mock.patch.object(op, "MISSING", ImportError("absent", name="RNS")):
            said = op._lacking("status")
            self.assertIn("lacks rns 1.6.2 and lxmf 0.9.4", said)
            self.assertIn("-m pip install --no-deps --require-hashes -r", said)
            self.assertEqual(quiet(op.main, ["create", str(self.profile)]), (2, said + "\n"))
            self.assertFalse(self.profile.exists())
        with mock.patch.object(op, "MISSING", ImportError("absent", name="mailbox_proof")):
            self.assertIn("incomplete: mailbox_proof is missing", op._lacking("status"))
        try:
            import serial
            pinned = serial.__version__ == "3.5"
        except ImportError:
            pinned = False
        with mock.patch.dict(sys.modules, {"tkinter": None}):
            self.assertIn("Tk module" if pinned else "pyserial 3.5", op._lacking("start"))
            self.assertIsNone(op._lacking("status"))  # only start needs them

    def test_the_command_line_names_its_commands(self):
        self.assertEqual(quiet(op.main, [])[0], 2)
        self.assertIn(" announce PROFILE", quiet(op.main, [])[1])
        self.assertEqual(quiet(op.main, ["delete", str(self.profile)])[0], 2)
        self.assertEqual(quiet(op.main, ["status", str(self.profile)]), (
            1, f"Refused: {self.profile} is not an operator profile. Check the path. Make one with: create PROFILE\n"))


    def test_status_reports_preparation_only_for_the_operator_that_runs_now(self):
        self.made()
        record = self.profile / "preparation"
        stopped = quiet(op.status, self.profile)[1]
        self.assertTrue(stopped.endswith("Files set aside: 0\nAnnouncement preparation: none, the operator is stopped.\n"))
        record.write_bytes(b"prepared 0")  # as a killed operator leaves it
        self.assertEqual(quiet(op.status, self.profile)[1], stopped)
        held = op._lock(self.profile)
        self.addCleanup(held.close)
        for state, minutes, words in (("waiting", 0, "waiting to begin"), ("preparing", 0, "for less than a minute"),
                                      ("preparing", 7, "for 7 min"), ("prepared", 0, "not proof"),
                                      ("unavailable", 0, "run announce")):
            record.write_bytes(f"{state} {minutes}".encode())
            said = quiet(op.status, self.profile)[1]
            self.assertTrue(said.startswith("Operator: running\nPropagation address: "), said)
            self.assertIn(words, said.splitlines()[-1])
            self.assertEqual(len(said.splitlines()), 5)
        for damaged in (b"", b"ready 0", b"prepared", b"prepared 0 0", b"prepared 0" * 9, b"\xff"):
            record.write_bytes(damaged)
            self.assertIn("preparation: not reported", quiet(op.status, self.profile)[1])
        record.unlink()  # waiting for its yes, starting or stopping
        self.assertIn("preparation: not reported", quiet(op.status, self.profile)[1])

    def test_a_new_start_and_stop_discard_the_last_runs_preparation(self):
        self.made()
        (self.profile / "recipients").write_text(ADDRESS + "\n")
        for command in (lambda: refusal(op.start, self.profile), lambda: quiet(op.stop, self.profile)):
            (self.profile / "preparation").write_bytes(b"prepared 0")
            command()
            self.assertFalse((self.profile / "preparation").exists())

    @unittest.skipUnless(hasattr(os, "fork"), "stamp workers are forked on Linux only")
    def test_a_forked_stamp_worker_neither_keeps_the_profile_running_nor_outlives_a_stop(self):
        self.made()
        code = (f"import sys, time; sys.path.insert(0, {str(Path(op.__file__).parent)!r})\n"
                "import multiprocessing, os, signal; from pathlib import Path; import mailbox_operator as op\n"
                f"held = op._lock(Path({str(self.profile)!r})); op._own(held)\n"
                "signal.signal(signal.SIGTERM, lambda *_: None)\n"  # the workers inherit the operator's own handler
                "worker = multiprocessing.get_context('fork').Process(target=time.sleep, args=(60,), daemon=True)\n"
                "worker.start(); print(worker.pid, flush=True)\n"
                "if sys.stdin.readline() == 'stop\\n': op._end_workers()\n"
                "os._exit(0)")
        for how in ("stop", "die"):
            run = subprocess.Popen([sys.executable, "-IB", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   text=True)
            worker = int(run.stdout.readline())
            try:
                self.assertIn("Operator: running", quiet(op.status, self.profile)[1])
                run.stdin.write(how + "\n")
                run.stdin.close()
                run.wait(20)  # not communicate(): the worker holds the output open too
                self.assertIn("Operator: stopped", quiet(op.status, self.profile)[1], how)
                if how == "stop":
                    with self.assertRaises(ProcessLookupError):
                        os.kill(worker, 0)
            finally:
                run.stdout.close()
                try:
                    os.kill(worker, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_announce_says_when_preparation_is_not_done(self):
        self.made()
        held = op._lock(self.profile)
        self.addCleanup(held.close)
        for state, words in (("preparing 2", "preparing for 2 min"), ("prepared 0", None)):
            (self.profile / "preparation").write_bytes(state.encode())
            threading.Timer(0.3, (self.profile / "announce").unlink).start()
            lines = quiet(op.announce, self.profile)[1].splitlines()
            self.assertTrue(lines[0].startswith("Announcement requested. LXMF sends it about 20 seconds later"))
            self.assertEqual(len(lines), 2 if words else 1)
            if words:
                self.assertIn(words, lines[1])


class Preparation(unittest.TestCase):
    """The state the running operator reads from the pinned RNS and LXMF."""
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="operator-rns-")).resolve()
        atexit.register(shutil.rmtree, cls.root, True)  # before Reticulum's own exit handler, so it runs after it
        (cls.root / "config").write_text("[reticulum]\nshare_instance = no\nenable_transport = no\n[interfaces]\n")
        op.RNS.Reticulum(configdir=str(cls.root), loglevel=op.RNS.LOG_CRITICAL)

    def setUp(self):
        self.profile = Path(tempfile.mkdtemp(dir=self.root))
        self.work, self.begun, self.finish = [], threading.Event(), threading.Event()
        self.addCleanup(self.finish.set)

        def proof_of_work(*args, **kwargs):
            self.begun.set()
            self.finish.wait(20)
            self.finish.clear()
            return self.work.pop(0)
        for patch in (mock.patch.object(sys.modules["RNS.Destination"], "generate_stamp", proof_of_work),
                      mock.patch.object(op.LXMF.LXMRouter, "NODE_ANNOUNCE_DELAY", 0)):
            patch.start()
            self.addCleanup(patch.stop)
        self.good = (os.urandom(op.RNS.Identity.STAMPLENGTH),
                     op.RNS.Stamps.quantize_cost(op.RNS.Transport.DESTINATION_VALUE))

    def router(self):
        router = op.LXMF.LXMRouter(identity=op.RNS.Identity(), storagepath=str(self.profile), autopeer=False)
        return router, op._Preparation(self.profile, router.propagation_destination)

    def until(self, preparation, since, state):
        end = time.monotonic() + 10
        said = ""
        while preparation.state != state and time.monotonic() < end:
            said += quiet(preparation.tick, since)[1]
            time.sleep(0.01)
        self.assertEqual(preparation.state, state)
        return said

    def record(self):
        return (self.profile / "preparation").read_bytes()

    def test_it_follows_the_librarys_own_work_and_a_stamp_file_alone_is_nothing(self):
        router, preparation = self.router()
        self.work = [self.good]
        address = router.propagation_destination.hash
        op.RNS.Stamps.store_destination_stamp(address, bytes(op.RNS.Identity.STAMPLENGTH), 99)  # stale or foreign
        now = time.monotonic()
        self.assertIn("waiting to begin", quiet(preparation.tick, now)[1])
        self.assertEqual(self.record(), b"waiting 0")
        router.enable_propagation()  # requests the first announcement
        self.assertTrue(self.begun.wait(10))
        self.assertIn("can take minutes", quiet(preparation.tick, now)[1])
        self.assertEqual(self.record(), b"preparing 0")
        self.assertEqual(quiet(preparation.tick, now)[1], "")  # said once
        preparation.since -= 125
        self.assertEqual((quiet(preparation.tick, now)[1], self.record()), ("", b"preparing 2"))
        self.finish.set()
        self.assertIn("not proof", self.until(preparation, now, "prepared"))
        self.assertEqual(self.record(), b"prepared 0")
        preparation.close()
        self.assertFalse((self.profile / "preparation").exists())

    def test_failed_work_is_unavailable_until_a_new_announce_prepares_it(self):
        router, preparation = self.router()
        self.work = [(None, None), self.good]
        router.enable_propagation()
        self.assertTrue(self.begun.wait(10))
        self.finish.set()
        due = time.monotonic() - op.ANNOUNCE_GAP
        self.assertIn("run announce", self.until(preparation, due, "unavailable"))
        self.begun.clear()
        (self.profile / "announce").write_bytes(b"")
        last = quiet(op._take_request, self.profile, router, due)[0]
        self.assertTrue(self.begun.wait(10))
        self.until(preparation, last, "preparing")
        self.finish.set()
        self.until(preparation, last, "prepared")

    def test_a_record_that_cannot_be_written_is_tried_again_and_stops_nothing(self):
        preparation = self.router()[1]
        now = time.monotonic()
        with mock.patch.object(op.os, "replace", side_effect=PermissionError):  # Windows, while status reads it
            self.assertIn("waiting to begin", quiet(preparation.tick, now)[1])
        self.assertFalse((self.profile / "preparation").exists())
        self.assertEqual((quiet(preparation.tick, now)[1], self.record()), ("", b"waiting 0"))
        with mock.patch.object(op.os, "replace") as replace:
            quiet(preparation.tick, now)
        replace.assert_not_called()  # nothing changed, nothing written


class Kit(unittest.TestCase):
    def test_the_kit_holds_the_listed_committed_files_and_a_manifest_and_nothing_else(self):
        try:
            head = kit.git("rev-parse", "HEAD").decode().strip()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout")
        first, second = (Path(tempfile.mkdtemp(prefix="kit-test-")) for _ in range(2))
        for folder in (first, second):
            self.addCleanup(shutil.rmtree, folder, True)
        made = quiet(kit.build, first)[0]
        name = f"rnode-mailbox-operator-dev-{head[:12]}"
        self.assertEqual(made.name, name + ".zip")
        self.assertEqual(quiet(kit.build, second)[0].read_bytes(), made.read_bytes())  # the same commit, the same bytes
        with self.assertRaises(SystemExit):
            quiet(kit.build, first)  # never overwritten
        self.assertEqual((first / (name + ".zip.sha256")).read_text(),
                         f"{hashlib.sha256(made.read_bytes()).hexdigest()}  {name}.zip\n")
        with zipfile.ZipFile(made) as archive:
            self.assertEqual(sorted(archive.namelist()), sorted(f"{name}/{p}" for p in kit.FILES + ("MANIFEST.txt",)))
            manifest = archive.read(f"{name}/MANIFEST.txt").decode()
            self.assertIn(f"Source commit: {head}", manifest)
            self.assertIn("Not validated on radio hardware", manifest)
            for path in kit.FILES:
                data = archive.read(f"{name}/{path}")
                committed = kit.git("cat-file", "blob", f"{head}:{path}")
                self.assertEqual(data, committed.replace(b"\n", b"\r\n") if path.endswith(".bat") else committed, path)
                self.assertIn(f"{hashlib.sha256(data).hexdigest()}  {len(data):>7}  {path}\n", manifest)
            self.assertEqual(archive.getinfo(f"{name}/mailbox-operator/operator.sh").external_attr >> 16, 0o100755)


if __name__ == "__main__":
    unittest.main()
