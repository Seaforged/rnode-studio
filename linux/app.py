#!/usr/bin/env python3
"""Desktop front end for the shared RNode Messenger engine. MIT."""

from contextlib import contextmanager
from datetime import datetime
from functools import partial
import hashlib
import inspect
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import queue
import re
import signal
import stat
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox
import unicodedata

HERE = Path(__file__).resolve().parent
ENGINE = HERE if (HERE / "messenger.py").is_file() else HERE.parent / "messenger"
sys.path[:0] = dict.fromkeys((str(HERE), str(ENGINE)))  # an isolated interpreter does not add the script's folder
from build_mode import MODE, VERSION
import usb_profile

BUILD = (MODE, VERSION)  # what a window tells its worker it is, and what the worker compares with its own

BG, INK, MUTED = "#eef4f5", "#122c39", "#496672"
ACCENT, AQUA, PALE = "#07675f", "#57dfca", "#dcf4ee"
EDGE, WHITE, ERROR = "#bdd0d3", "#ffffff", "#9d352c"
UI = "DejaVu Sans"
MONO = "DejaVu Sans Mono"
# Closing waits this long for the engine to save history and stop Reticulum, then for the worker to exit
# after its answer, then after each signal. Tk keeps handling events throughout.
STOP_WAIT, EXIT_WAIT, SIGNAL_WAIT = 10, 3, 2
START_WAIT, OFF_WAIT = 45, 1.0  # a USB start before the window ends it, and the radio's answer to an off request
KEPT = "Its text was kept in the message box."
SEND_UNKNOWN = (f"Messenger cannot confirm whether the last message was handed to LXMF. {KEPT} "
                "After reconnecting or restarting, check the conversation before resending. A "
                "second send can create a duplicate.")
REPEAT_WAIT = ("A copy of this text to this address is still queued and may already have arrived. Nothing was sent. "
               "Wait for its outcome in the conversation.")
REPEAT_HELD = ("An earlier copy of this text to this address has no known outcome and may already have arrived. Nothing "
               "was sent. Ask the recipient. A new message needs different text.")
NO_RETRY = ("This engine cannot send a saved message again under its own ID. Ask the recipient whether the earlier "
            "copy arrived. Nothing was sent.")
RADIO_UNKNOWN =("Messenger cannot confirm the state of a radio in your Reticulum profile. "
                 "Check it before using it elsewhere.")
CLEANUP_FAILED = "Messenger could not confirm that its connection closed cleanly."  # the words Android uses
NOT_SENT = f"The last message was not sent. {KEPT}"
STARTUP_EXIT = "Messaging stopped before it connected. Check your connection settings and profile."
CONFIG_CHANGED = ("The Reticulum configuration changed or became unavailable after it was checked. Nothing was "
                  "started. Check reticulum/config and try again.")
PORT_CHANGED = ("The serial port now leads to another device than the one you reviewed. Nothing was started. Check "
                "the RNode and its port, then try again.")
STALE = ("Messenger was updated or replaced while this window was open. Nothing was started. Close this window and "
         "start Messenger again.")
NOT_SERVED = "This build of Messenger does not do that. Nothing was started, sent or requested."
NO_USB_START = ("This engine cannot start a reviewed USB profile: its start_linux_usb entry point is missing. Nothing "
                "was started and no port was opened. Install a Messenger build whose engine matches.")
USB_SILENT = ("The device at the serial port did not answer as an RNode and was not asked to switch a radio on. "
              "Messenger stopped and does not try again by itself.")
USB_UNCONFIRMED = "The radio was asked to switch on once and did not confirm {}. "  # one of these follows
USB_OFF = "Asked to switch off again, it reported that it is off. Messenger stopped and does not try again by itself."
USB_NOT_OFF = "Asked to switch off again, it did not confirm that either. "
USB_NO_OFF = "Then the port was lost or the radio restarted, before an off request. "
USB_MAYBE_ON = "It may still be on: check it on the board or in Studio."
USB_START_LOST = "The radio's serial port was lost or the radio restarted during the start. "  # one of two follows
USB_NOT_ASKED = "The radio had not been asked to switch on. Messenger stopped and does not try again by itself."
USB_ASKED = "It had been asked to switch on, or was being asked, and was not asked to switch off. "  # and USB_MAYBE_ON
USB_LOST = ("The radio's serial port was lost or the radio restarted. Messenger closed the port and does not open "
            "it again by itself, so whatever is at that port now was not set up or switched on. The radio was not "
            "switched off.")
USB_STALLED = (f"The radio did not start within {START_WAIT} seconds, so Messenger ended the attempt. It may have "
               "been switched on: check it on the board or in Studio.")
LOST = threading.Event()  # in the messaging process: the radio's port failed, or a stop could not ask the radio off
USB_WARNING = ("This opens the serial port and can cause radio traffic. Frequency, bandwidth, spreading factor and "
               "coding rate must be the same on the other radio. Disconnect Studio from this RNode first and check "
               "the antenna. A port name does not prove which radio is behind it.\n\n"
               "Messenger sends and announces nothing by itself.\n\nBring this radio online?")
# Every request a worker can serve, with the argument counts it takes. A send's third is the ID of a manual retry.
ARITY = dict(start=(4,), send=(2, 3), status=(0,), announce=(0,), shutdown=(0,), mailbox=(7,), deposit=(8,),
             set_discovery=(1,), request_peer_path=(2,))
PEER_OPS = ("set_discovery", "request_peer_path")  # the listening switch and the one explicit route request
# What Stop writes where the number of a mailbox page goes. No page has that number, and a route request that is
# waiting ends without its request.
HALT = 2 ** 64 - 1
MAIL_GRANT = 60  # seconds from approval, including time queued behind the worker's previous command
DEPOSIT_GRANT = 180


def mail_clock():
    """Match mailbox_sync's clock in both processes. Suspend consumes the grant on Linux."""
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def config_digest(profile):
    """Fingerprint a regular file. Bound memory and never chase a file that keeps growing."""
    def open_file(path, flags):
        return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))

    try:
        with open(Path(profile) / "reticulum" / "config", "rb", opener=open_file) as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            remaining = info.st_size
            digest = hashlib.sha256()
            while remaining:
                chunk = source.read(min(remaining, 65536))
                if not chunk:
                    return None
                digest.update(chunk)
                remaining -= len(chunk)
            return None if source.read(1) else digest.digest()
    except OSError:
        return None


class Grant:
    """One approved mailbox page, as the worker sees it. The engine asks allowed() again and again, also while it
    holds its history lock, so nothing here waits: it reads the number the window last wrote into memory shared
    with this process, the clock and the parent's process id. The window withdraws the page by writing another
    number, without any help from this process. An answer of no is final."""

    def __init__(self, shared, window, token, until):
        self.shared, self.window, self.token, self.until, self.over = shared, window, token, until, False

    def allowed(self):
        if (self.over or self.shared.value != self.token or mail_clock() >= self.until
                or os.getppid() != self.window):
            self.over = True
        return not self.over


def check_mailbox(shared, window, recipient, sender, node, cleanup, more, token, until):
    """One page from a propagation node, through the engine's own entry point and into the inbox it has open."""
    if MODE != "private":
        return failure(NOT_SERVED)
    try:
        if (shared is None or type(token) is not int or token < 1 or type(until) not in (int, float)
                or not 0 < until - mail_clock() <= MAIL_GRANT):
            raise ValueError()
        import mailbox_api
        return mailbox_api.check(recipient, sender, node, cleanup, Grant(shared, window, token, until), more)
    except Exception:  # never a path, an address or message text in what is shown
        return json.dumps(dict(ok=False, status="error"))


def deposit(shared, window, action, own, peer, node, text, marker, token, until):
    """One Private desktop action. A lookup never submits. Clearing a marker never submits either."""
    if MODE != "private":
        return failure(NOT_SERVED)
    try:
        if (shared is None or type(token) is not int or token < 1 or type(until) not in (int, float)
                or not 0 < until - mail_clock() <= DEPOSIT_GRANT
                or not all(type(x) is str for x in (own, peer, node, text, marker))
                or not all(address(x) == x for x in (own, peer, node)) or len({own, peer, node}) != 3):
            raise ValueError()
        import mailbox_submit
        grant = Grant(shared, window, token, until)
        scope = tuple(bytes.fromhex(x) for x in (own, peer, node))
        if not grant.allowed():
            return json.dumps(dict(status="cancelled", handed_over=False))
        if action == "inspect" and not text and not marker:
            prior = mailbox_submit.pending(*scope)
            if prior is not None and not re.fullmatch("[0-9a-f]{64}", prior):
                raise ValueError()
            return json.dumps(dict(status="review", marker=prior))
        if action == "resolve" and not text and re.fullmatch("[0-9a-f]{64}", marker):
            if grant.allowed() and mailbox_submit.resolve(*scope, marker) is True:
                return json.dumps(dict(status="resolved"))
        elif action == "leave" and not marker and text.strip():
            approval = mailbox_submit.approve(*scope, text, grant, seconds=until - mail_clock())
            if approval is None or not grant.allowed():
                return json.dumps(dict(status="unavailable", handed_over=False))
            outcome = mailbox_submit.submit(approval, sender=scope[0], recipient=scope[1], node=scope[2], text=text)
            return json.dumps(dict(status=outcome.status, handed_over=outcome.handed_over))
    except Exception:
        pass  # Never return an exception, address, profile or text. An interrupted write may have taken effect.
    return json.dumps(dict(status="unknown"))


def served(op):
    """Whether this build does this at all. The mode is the shipped constant: a mailbox module that happens to be
    importable changes nothing."""
    return type(op) is str and op in ARITY and (op not in ("mailbox", "deposit") or MODE == "private")


def retries(send, args):
    """Whether the engine's send() takes these arguments: with a third, the saved message's ID, a manual retry as
    DIRECT50-CONTRACT has it. An engine without it is never asked, so it cannot make a new message of a retry."""
    try:
        inspect.signature(send).bind(*args)
    except (TypeError, ValueError):
        return False
    return True


def well_formed(op, args, started):
    """The two peer requests reach the engine only as this window sends them, in a session that has started:
    a switch that is exactly true or false, or one complete lower-case address with a refresh that is exactly
    true or false. Anything else is refused here and never repaired."""
    if op == "set_discovery":
        return started and type(args[0]) is bool
    if op == "request_peer_path":
        return (started and type(args[0]) is str and bool(re.fullmatch("[0-9a-f]{32}", args[0]))
                and type(args[1]) is bool)
    return True


def route(engine, shared, args):
    """One route request, on this thread like every other engine call. A refresh can wait up to five seconds
    for the old route to go, and the pipe carries one command at a time: a Stop asked meanwhile would wait
    behind it while the engine went on to send its request. So a second thread reads the number the window
    writes at Stop and then asks the engine to stop, which is how the engine ends that wait without a request.
    Returns this request's answer and the engine's answer to that stop, or None. Without shared memory there is
    no such thread, and a Stop waits for the request to return."""
    if shared is not None and shared.value == HALT:  # Stop came first: nothing is asked of the engine
        return failure("Session is closing. No route request sent."), None
    done, early = threading.Event(), []

    def watch():
        while not done.wait(0.05):
            if shared.value == HALT:
                early.append(engine.shutdown())
                return

    watcher = None if shared is None else threading.Thread(target=watch, daemon=True)
    if watcher:
        watcher.start()
    try:
        answer = engine.request_peer_path(*args)
    finally:
        done.set()
        if watcher:
            watcher.join()
    return answer, (early[0] if early else None)


def untouched(answer):
    """A failed start that left every radio as it was: refused by the worker before it opened a port, or by the
    engine before Reticulum began (started false, exactly)."""
    return answer.get("untouched") is True or answer.get("started") is False


def failure(text, untouched=False):
    # untouched: refused before this process called the engine or opened any port
    return json.dumps(dict(ok=False, error=text, **({"untouched": True} if untouched else {})))


def closed():
    raise OSError("Messenger stopped this radio.")


def unconfirmed(radio):
    """The settings the radio was given whose readback differs, by the driver's own comparison, as words."""
    asked = (("frequency", radio.r_frequency is None or abs(radio.frequency - int(radio.r_frequency)) > 100),
             ("bandwidth", radio.bandwidth != radio.r_bandwidth), ("power", radio.txpower != radio.r_txpower),
             ("spreading factor", radio.sf != radio.r_sf), ("that it is on", radio.state != radio.r_state))
    return ", ".join(name for name, differs in asked if differs) or "your settings in time"


@contextmanager
def one_attempt():
    """Around the engine's USB start, which constructs the one reviewed radio. Four things the pinned driver does
    by itself are changed for that radio from before it exists, since its read thread runs inside the constructor.

    Its retry loop: whenever its read thread ends, on a lost port, a board that restarts or its own close after a
    failed attempt, the driver opens the same path again every five seconds for good and sets up and switches on
    whatever answers there, which can be another board. Here the radio stops instead: during the start through
    the driver's class, and afterwards through the radio itself, which is given the same replacement before the
    class is put back.

    Its comparison: the driver closes the port on a readback that differs and leaves the radio as it is, which can
    be on. Here that is followed, on the same open port, by one request to switch off and a wait for the radio's
    own reports.

    Its restart frame: a board that restarts with its port still there says so, and the driver's read thread acts
    on that only for a radio it has set online, which it does half a second after its request to switch on. A
    restart in between would leave a radio that is off shown as online. Here the radio counts as online from that
    request on, so the read thread ends as it does in a session, and no longer than the comparison holds.

    Its packets: its read thread hands each packet the radio heard to Transport, which holds it, and the thread,
    until Reticulum has started. That is after the driver's waits for the answers to detect and to the settings,
    of a fraction of a second each, which the same thread reads. A radio left on, as a killed session leaves it,
    can hear one then. Here such a packet is dropped, as one heard while offline, until Transport is ready.

    A radio that came online also gets stood_by in place of the driver's close."""
    from RNS import Transport
    from RNS.Interfaces.RNodeInterface import RNodeInterface
    compare, reopen, incoming = (RNodeInterface.validateRadioState, RNodeInterface.reconnect_port,
                                 RNodeInterface.process_incoming)

    def heard(radio, data):
        if Transport.ready:
            incoming(radio, data)

    def compared(radio):
        radio.online = True  # the driver calls this right after its request to switch on
        if compare(radio):
            return True
        radio.online = False
        radio.unconfirmed, radio.off = unconfirmed(radio), False
        try:
            radio.r_state = None
            radio.setRadioState(0)  # RADIO_STATE_OFF
            time.sleep(OFF_WAIT)  # all of it: a report of off can be an older one, with a report of on behind it
            radio.off = radio.r_state == 0
        except Exception:
            radio.off = None  # the port failed under the request, which was not written
        return False

    RNodeInterface.validateRadioState, RNodeInterface.reconnect_port = compared, port_lost
    RNodeInterface.process_incoming = heard
    try:
        yield
    finally:
        for radio in list(Transport.interfaces):  # on this radio only, from here on
            radio.reconnect_port = partial(port_lost, radio)
            radio.detach = partial(stood_by, radio, radio.detach, radio.setRadioState)
        RNodeInterface.validateRadioState, RNodeInterface.reconnect_port = compare, reopen
        RNodeInterface.process_incoming = incoming


def stand_down():
    """After a USB start that left no radio online. The driver has made its one attempt and makes no other. Say
    what that attempt shows about the radio, and no more. The worker exits next, so only a new Connect or
    Reconnect, with its question, starts anything again."""
    from RNS import Transport
    said = USB_SILENT
    for radio in list(Transport.interfaces):
        radio.detached = True  # ends whatever of the driver still runs for this radio
        radio.open_port = closed  # so nothing of it can open the port again
        if hasattr(radio, "unconfirmed"):  # the driver sent RADIO_STATE_ON and did not hear its settings back
            said = USB_UNCONFIRMED.format(radio.unconfirmed) + (
                USB_OFF if radio.off else (USB_NO_OFF if radio.off is None else USB_NOT_OFF) + USB_MAYBE_ON)
        elif getattr(radio, "state", 0) == 1:  # the driver had begun that request, and then the port failed
            said = USB_START_LOST + USB_ASKED + USB_MAYBE_ON
        elif getattr(radio, "detected", False):  # it answered as an RNode, and the port failed before that request
            said = USB_START_LOST + USB_NOT_ASKED
    return said


def port_lost(radio):
    """In place of the pinned driver's reconnect_port, which runs when its read thread ends. The driver stops for
    good and can open no port again. A session that was online ends at the window's next request."""
    radio.detached = True
    radio.open_port = closed
    LOST.set()


def stood_by(radio, detach, send):
    """In place of the pinned driver's close of this radio, which Reticulum calls when it stops. That writes to
    the display, asks the radio to switch off, and keeps to itself that the port refused either, so a window
    closing as the port fails would close as after a clean stop. Here a close that did not write the off request
    counts as a lost port."""
    asked = []
    radio.setRadioState = lambda state: (send(state), asked.append(state))
    try:
        detach()
    finally:
        del radio.setRadioState  # the driver's own again
    if asked != [0]:  # RADIO_STATE_OFF
        LOST.set()


def port_gone(answer):
    """Whether an answer from the worker is the one it gives once the radio's port is lost. Any JSON can arrive."""
    return type(answer) is dict and answer.get("lost") is True


def lost(stopped):
    """The answer to any request once the port is lost, after the engine has saved history and stopped."""
    stopped = json.loads(stopped)
    return json.dumps(dict(ok=False, lost=True, error=USB_LOST + ("" if stopped["ok"] else " " + stopped["error"]),
                           **({"cleanup": "failed"} if stopped.get("cleanup") == "failed" else {})))


def begin(engine, approved, profile, host, port, name):
    """Start the engine with what the window reviewed. A local profile starts only while it is still exactly what
    was approved. Nothing approved starts nothing."""
    if not (host == "" and type(port) is int and port == 0):
        return engine.start(profile, host, port, name)  # a TCP server: Messenger writes that configuration itself
    if MODE != "direct":
        # The file can change while Python starts. Check again before starting any interfaces.
        if type(approved) is not bytes or config_digest(profile) != approved:
            return failure(CONFIG_CHANGED, untouched=True)
        return engine.start(profile, host, port, name)
    try:
        found = usb_profile.inspect(profile)  # the file and the device as they are now, by the same rules
    except usb_profile.Refused as refusal:
        return failure(f"Nothing was started. {refusal}", untouched=True)
    if (type(approved) is not tuple or len(approved) != 3 or type(approved[0]) is not bytes or not approved[0]
            or len(approved[0]) > usb_profile.LIMIT or found["config"] != approved[0]
            or type(approved[2]) is not bytes or found["source_digest"] != approved[2]):
        return failure(CONFIG_CHANGED, untouched=True)
    if found["node"] != approved[1]:
        return failure(PORT_CHANGED, untouched=True)
    usb = getattr(engine, "start_linux_usb", None)
    if not callable(usb):
        return failure(NO_USB_START, untouched=True)  # never the raw profile through the older entry point instead
    with one_attempt():
        answer = usb(profile, name, approved[0])
    reply = json.loads(answer)
    if reply["ok"] and reply.get("connected") is not True:
        # Online or not is decided once, here.
        return failure(stand_down())
    return answer


def worker(channel, approved_config=None, grant=None, build=None):
    # Reticulum owns process signal handlers. Start it on this process's main thread.
    window = os.getppid()
    os.setsid()
    os.umask(0o077)
    # A spawned process inherits spawn as its default. RNS and LXMF stamp jobs fork, but take their Event and Queues
    # from the default, so each job's semaphores would be named, and a killed worker would leave them to the window.
    mp.set_start_method("fork", force=True)
    # Stamp jobs must not keep the IPC socket open. If the worker exits partway through
    # a framed reply, poll() can already have succeeded while recv_bytes() still needs EOF.
    os.register_at_fork(after_in_child=channel.close)
    serve(channel, approved_config, grant, build, window)


def serve(channel, approved_config, grant, build, window):
    """Answer one window until shutdown, a start that fails or a lost pipe. A window of another build, and a
    request this build does not serve, get a refusal before the engine is imported or anything is called."""
    started, engine = False, None
    stopped = None  # the engine's answer to a Stop that came under a route request, kept for the stop command
    last_deposit = 0
    try:
        while True:
            try:
                op, args = json.loads(channel.recv_bytes(65536))
            except (ValueError, TypeError):
                op, args = None, None
            if build != BUILD:
                # A spawned worker runs the files on disk now. After an upgrade they are not the window's.
                answer = failure(STALE, untouched=True)
            elif (not served(op) or type(args) is not list or len(args) not in ARITY[op]
                  or (started and op == "start") or not well_formed(op, args, started)):
                answer = failure(NOT_SERVED)
            else:
                if engine is None:
                    import messenger as engine
                if started and LOST.is_set():
                    # Nothing more is handed to the engine. It saves history and stops, and this process ends.
                    answer, started = lost(stopped or engine.shutdown()), False
                elif op == "start":
                    answer = begin(engine, approved_config, *args)
                    started = json.loads(answer)["ok"]
                elif op == "mailbox":
                    answer = check_mailbox(grant, window, *args)
                elif op == "deposit":
                    token = args[-2]
                    if not started or type(token) is not int or token <= last_deposit:
                        answer = failure(NOT_SERVED)
                    else:
                        last_deposit = token  # one command per approval, even on failure
                        answer = deposit(grant, window, *args)
                elif op == "send" and len(args) == 3 and not retries(engine.send, args):
                    answer = failure(NO_RETRY)
                elif op in PEER_OPS and not callable(getattr(engine, op, None)):
                    answer = failure(NOT_SERVED)  # an engine without them is never asked through another entry point
                elif op == "request_peer_path":
                    answer, stopped = route(engine, grant, args)
                else:
                    # A Stop that came under a route request has stopped the engine once. It is not asked twice.
                    answer = stopped if op == "shutdown" and stopped else getattr(engine, op)(*args)
                    if op == "shutdown":
                        started = False
                        if LOST.is_set():  # lost while the engine stopped: its off request was not sent or failed
                            answer = lost(answer)
            channel.send_bytes(answer.encode("utf-8"))
            if not started:
                break
    except (EOFError, OSError):
        pass
    finally:
        if started and not stopped:
            engine.shutdown()
        channel.close()


class Backend:
    """Keep IPC off Tk's thread and serialize all operations in submission order."""

    def __init__(self, approved_config=None):
        context = mp.get_context("spawn")
        self.pipe, child = context.Pipe()
        # RNS stamp generation itself starts child processes on Linux.
        try:
            # The token of the one mailbox page the window stands behind now, or 0, or HALT once Stop was asked
            # under a route request. The worker only reads it. Direct has no mailbox: there it serves that Stop.
            self.grant = context.RawValue("Q", 0)
        except OSError:
            # No shared memory here: no mailbox checks, and a Stop waits for a route request to return.
            self.grant = None
        self.proc = context.Process(target=worker, args=(child, approved_config, self.grant, BUILD), daemon=False)
        self.proc.start()
        self.session = True
        child.close()
        self.commands = queue.Queue(maxsize=4)
        self.events = queue.Queue(maxsize=4)
        threading.Thread(target=self.exchange, daemon=True).start()

    def exchange(self):
        started = False
        try:
            while True:
                op, args = self.commands.get()
                # A second start can queue before the first reply. A refusal must never
                # look to the window like a failed launch or a completed shutdown.
                if started and (op == "start" or (op == "shutdown" and args not in ((), []))):
                    self.events.put(("refused", dict(ok=False, error=NOT_SERVED)))
                    continue
                self.pipe.send_bytes(json.dumps([op, args], ensure_ascii=False).encode())
                answer = json.loads(self.pipe.recv_bytes(4 * 1024 * 1024), object_pairs_hook=unique)
                self.events.put((op, answer))
                if op == "start":
                    started = answer["ok"]
                if op == "shutdown" or not started or port_gone(answer):
                    return
        except (OSError, EOFError, ValueError):
            self.events.put(("exit", {"error": "Messaging stopped. Check your profile and restart."}))
        finally:
            self.pipe.close()

    def call(self, op, *args):
        if not served(op) or len(args) not in ARITY[op]:
            return False
        self.commands.put_nowait((op, args))

    def running(self):
        """The worker, or anything left in its private session. Stamp jobs it forked can outlive it and keep
        the profile lock."""
        if self.proc.is_alive():
            return True
        if not self.session:
            return False
        try:
            os.killpg(self.proc.pid, 0)
            # Our original leader has been reaped. Any process now using that PID
            # belongs to a newer session, even if its group has the same number.
            try:
                os.getpgid(self.proc.pid)
            except ProcessLookupError:
                return True  # orphaned jobs still hold this group
            self.session = False
        except ProcessLookupError:
            self.session = False
        except PermissionError:
            return True  # no proof of exit, so do not unlock Connect
        return self.session

    def end(self, step):
        # A hung stamp worker can inherit the profile lock. Limit cleanup to our private
        # session and only after graceful shutdown has failed: SIGTERM, then SIGKILL. Never waits.
        if not self.running():
            return
        sig = (signal.SIGTERM, signal.SIGKILL)[step]
        try:
            # The session can outlive its worker while forked stamp jobs still run.
            if not self.proc.is_alive() or os.getpgid(self.proc.pid) == self.proc.pid:
                os.killpg(self.proc.pid, sig)
            else:
                os.kill(self.proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def label(parent, text, size=10, fg=INK, bold=False, **kw):
    return tk.Label(parent, text=text, font=(UI, size, "bold" if bold else "normal"),
                    bg=parent["bg"], fg=fg, anchor="w", justify="left", **kw)


STATES = {"queued": "Queued · awaiting confirmation", "delivered": "LXMF acknowledged · inbox unconfirmed",
          "received": "Received", "failed": "Delivery failed", "unconfirmed": "Delivery unconfirmed"}


# What closing can take with it while the engine that holds them runs. A save that reports an error can still have
# reached the disk, so no loss is ever called certain.
HELD_IN_MEMORY = ("Messages marked Not saved are held only in memory. Closing tries once more to save them. If that "
                  "fails, they may be lost. Read them first.")
OUTDATED_HELD = ("Messages marked Status update not saved have their latest status only in memory. Closing tries once "
                 "more to save it. If that fails, they may show an earlier status after a restart.")
UNSURE_HELD = ("Messages marked Save not confirmed may be held only in memory. Closing tries once more to save them. "
               "If that fails, they may be lost. Read them first.")
# Once their engine has stopped, every mark is Save not confirmed: its last save may have reached the disk.
UNSURE_LOST = ("Messages marked Save not confirmed may not have been saved. Read them before closing, then check message "
               "history after reopening Messenger.")
# Each mark a failed save can leave on a message, with Android's label for it, what it means until a save succeeds,
# and what closing risks while the engine that holds it runs.
MARKS = (("unsaved", "Not saved", "are held only in memory", HELD_IN_MEMORY),
         ("outdated", "Status update not saved", "have their latest status only in memory", OUTDATED_HELD),
         ("unsure", "Save not confirmed", "may be held only in memory", UNSURE_HELD))
STORAGE = {"matched": None, "different": "outdated", "absent": "unsaved", "unknown": "unsure"}  # history_rows tokens
HISTORY_ROWS = 200  # the engine keeps a profile's newest 200 messages


def mark_note(kinds):
    """What the marks on screen mean, after the warning that history cannot be saved."""
    said = [f"Messages marked {label} {meaning}" for kind, label, meaning, *_ in MARKS if kind in kinds]
    return " " + ". ".join(said) + " until a save succeeds. Send and Retry wait until then." if said else ""


UNSAVED_NOTE = mark_note({"unsaved"})


def shown_state(state):
    # The remote LXMF stack can acknowledge before an app filters a message. A state this build does not know is
    # shown as unknown, never as one it does know.
    return STATES.get(state, "Status unknown") if isinstance(state, str) else "Status unknown"


DRAFT_MATCH_LIMIT = 200  # at most one history window of warnings per draft


def draft_match(peer, text):
    """Remember an exact repeat without retaining the text after its history row leaves."""
    return hashlib.sha256(bytes.fromhex(peer) + text.encode()).digest()  # peer is always 16 bytes


def retriable(row):
    """An unconfirmed copy that its engine saved for a manual retry (DIRECT50-CONTRACT): its 64-hex ID and the
    positive time that rebuilds exactly that message. An engine that cannot retry saves no such time."""
    when, ident = row.get("retry_ts"), row.get("id")
    return (row["state"] == "unconfirmed" and isinstance(ident, str) and bool(re.fullmatch("[0-9a-f]{64}", ident))
            and type(when) is float and math.isfinite(when) and when > 0)


def button(parent, text, command, *, light=False):
    return tk.Button(parent, text=text, command=command,
                     bg=PALE if light else ACCENT, fg=ACCENT if light else WHITE,
                     activebackground=AQUA, activeforeground=INK, disabledforeground="#719b95",
                     relief="flat", bd=0, font=(UI, 10, "bold"), cursor="hand2",
                     padx=14, pady=9, highlightthickness=2,
                     highlightbackground=parent["bg"], highlightcolor=INK, takefocus=True)


def review(title, text, parent, *, yes="Yes", no="No"):
    """Yes or No to a text that can be longer than a small screen, where the platform's message box cuts off what
    does not fit. Here every line can be read: the text scrolls and the buttons keep their room. No has the
    keyboard, and Escape or closing the window means No. `yes` and `no` name the two buttons."""
    if parent.state() == "iconic":  # a transient question stays unmapped under a minimized window
        parent.deiconify()
    box = tk.Toplevel(parent, bg=WHITE, padx=18, pady=14, highlightthickness=1, highlightbackground=INK,
                      highlightcolor=INK)
    box.title(title)
    box.transient(parent)
    agreed = []
    row = tk.Frame(box, bg=WHITE)
    row.pack(side="bottom", fill="x", pady=(12, 0))  # packed first: a short screen takes its room from the text
    no = button(row, no, box.destroy, light=True)
    no.pack(side="right")
    button(row, yes, lambda: (agreed.append(True), box.destroy())).pack(side="right", padx=(0, 8))
    bar = tk.Scrollbar(box)
    bar.pack(side="right", fill="y")
    view = tk.Text(box, wrap="word", width=58, height=sum(1 + len(line) // 56 for line in text.split("\n")),
                   font=(UI, 10), bg=WHITE, fg=INK, relief="flat", bd=0, padx=8, pady=6, highlightthickness=1,
                   highlightbackground=EDGE, highlightcolor=ACCENT, yscrollcommand=bar.set)
    bar.configure(command=view.yview)
    view.insert("1.0", text)
    # The default Text paging also moves the insertion mark. In read-only
    # reviews that can pull a clipped last line back out of view.
    def page(event):
        if event.state & 0x0d:  # leave Shift, Control and Alt combinations to Tk
            return
        view.yview_scroll(1 if event.keysym == "Next" else -1, "pages")
        return "break"
    view.bind("<Next>", page)
    view.bind("<Prior>", page)
    view.configure(state="disabled")  # read only. It still takes the keyboard for the arrow and page keys.
    view.pack(side="left", fill="both", expand=True)
    box.bind("<Escape>", lambda _e: box.destroy())
    for key in ("<Return>", "<KP_Enter>"):
        box.bind(key, lambda e: e.widget.invoke() if isinstance(e.widget, tk.Button) else None)
    box.update_idletasks()
    # Never larger than the screen, with room for a title bar, and placed on it.
    width = min(box.winfo_reqwidth(), box.winfo_screenwidth())
    height = min(box.winfo_reqheight(), box.winfo_screenheight() - 60)
    box.geometry(f"{width}x{height}+{max(0, min(parent.winfo_rootx() + 40, box.winfo_screenwidth() - width))}"
                 f"+{max(0, min(parent.winfo_rooty() + 20, box.winfo_screenheight() - height - 30))}")
    box.wait_visibility()
    box.grab_set()
    no.focus_force()
    box.wait_window()
    return bool(agreed)


def entry(parent, width, mono=False):
    return tk.Entry(parent, width=width, bg=WHITE, fg=INK, insertbackground=INK,
                    font=(MONO if mono else UI, 11), relief="flat", bd=8,
                    highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT)


def address(text):
    """The LXMF address in typed or pasted text, in lower case, or None. Same rule as the Android client: drop
    whitespace, including no-break and zero-width spaces, accept one <...> pair as RNS prints it, and reject
    everything else instead of repairing it."""
    if not isinstance(text, str) or len(text) > 256:
        return None
    value = "".join(c for c in text if c not in "\t\n\x0b\x0c\r\u200b\ufeff"
                    and unicodedata.category(c) not in ("Zs", "Zl", "Zp"))
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    return value.lower() if re.fullmatch("[0-9a-fA-F]{32}", value) else None


def count(data, key):
    """An optional non-negative integer field of an engine snapshot. Absent or malformed counts as 0."""
    value = data.get(key, 0)
    return value if type(value) is int and value >= 0 else 0


def verification_notice(pending, expired):
    """Banner text for messages the engine holds or discarded unverified. Never names a sender."""
    parts = []
    if pending:
        parts.append(f"{pending} incoming message{'s' if pending != 1 else ''} waiting for sender verification, "
                     "kept in memory only. Ask the person messaging you to choose Announce.")
    if expired:
        parts.append(f"{expired} unverified message{'s' if expired != 1 else ''} discarded this session without "
                     "reaching your inbox. The sender is unknown and may have seen an LXMF acknowledgement; "
                     "ask contacts to announce and send again.")
    return "\n".join(parts)


def first_contact(peer, messages, announced):
    # Use verified incoming history for the reminder only. Paths can still expire.
    if not peer or any(not m["outgoing"] and m["peer"] == peer for m in messages):
        return ""
    if not announced:
        return "First contact — choose Announce before sending. Ask them to announce too."
    return "First contact — ask them to announce and confirm they can see your message."


# What a newer engine says about the route to the address a refused Send was for. It keeps saying it in its
# status for up to 30 seconds. A cached route says nothing about whether the other person is online.
ROUTE_SECONDS = 30
ROUTE_REPEAT_SECONDS = 2  # fallback for an engine that tags a route without its deadline
NO_ROUTE = "Not sent: no route to this address yet. Ask them to choose Announce. Your text is kept."
ROUTE_NOTICES = {  # short enough for two lines of larger text in the smallest window
    "missing_path": NO_ROUTE, "missing_identity": NO_ROUTE,
    "offline": "Not sent: the interface is offline. Your text is kept.",
    "invalid": "Not sent: this is not an LXMF delivery address. Your text is kept.",
    "unknown": "Not sent: the route cannot be checked right now. Your text is kept."}
ROUTE_KNOWN = "A route is known now. Nothing was sent: check the address, then choose Send again."
RETRY_KNOWN = "Route found. Nothing sent. Choose Retry unconfirmed… and review the address and message."

# The addresses the engine heard in LXMF announcements while asked to listen, and its one explicit route request
# (set_discovery and request_peer_path). A snapshot's word on them is read whole, as the engine writes it, or not
# at all. An announcement shows that its sender holds the address. It shows no trust, nearness or delivery.
PEER_ROUTES = {"known": "route stored", "missing_path": "no route stored", "missing_identity": "identity not stored",
               "offline": "route not checked while offline", "invalid": "not a delivery address",
               "unknown": "route unknown"}
LOOKUPS = ("waiting", "known", "expired", "offline", "blocked")
PEERS_ABOUT = ("Addresses heard in LXMF announcements while listening is on. Names are unverified. A row does not "
               "show that its sender can receive now. Choosing a row only fills the recipient.")
ROUTE_ABOUT = "One request, only when you choose it. A route is not delivery."
PEER_GONE = "That address is no longer in the list. Choose Refresh list and select again, or type the address."
PEER_CHANGED = ("The list, the address or the session changed while the question was open. Nothing was changed, "
                "requested or sent.")
PEER_PARTIAL = ("The answer was incomplete, so nothing here was changed. The next status check shows what "
                "Messenger holds.")
PEER_BUSY = "Messaging is not connected and idle right now."


def span(seconds):
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min" if seconds < 3600 else f"{seconds // 3600} h"


def whole(value, most=None):
    """A count as the engine writes one: an integer that is not negative, never true or false."""
    return type(value) is int and value >= 0 and (most is None or value <= most)


def heard_name(value):
    """The sender's own words, or None when there are none fit for one line beside an address: no line break
    that would forge a second row, and no direction mark that could reorder the address."""
    return value if type(value) is str and len(value) <= 48 and value.strip() and value.isprintable() else None


def heard_peers(data, own):
    """The rows a snapshot lists while its engine says it listens, in the engine's order, or None: listening is
    off, or the list is not exactly what the engine writes. All or none: a row that cannot be read may be the
    one that was meant."""
    rows = data.get("nearby_peers") if type(data) is dict and data.get("discovery_enabled") is True else None
    if type(rows) is not list or len(rows) > 32:
        return None
    found = []
    for row in rows:
        if type(row) is not dict:
            return None
        peer, name, state, hops = (row.get(key) for key in ("address", "display_name", "path_state", "hops"))
        if (type(peer) is not str or not re.fullmatch("[0-9a-f]{32}", peer) or peer == own
                or any(peer == seen["address"] for seen in found) or not (name is None or type(name) is str)
                or not whole(row.get("age_seconds")) or type(state) is not str or state not in PEER_ROUTES
                or not (hops is None or whole(hops)) or type(row.get("is_path_response")) is not bool):
            return None
        found.append(dict(address=peer, name=heard_name(name), age=row["age_seconds"], state=state, hops=hops,
                          response=row["is_path_response"]))
    return found


def peer_lookup(data):
    """The one explicit route request a snapshot reports: None for none, its fields exactly as the engine writes
    them, or False for anything else."""
    seen = data.get("peer_lookup") if type(data) is dict else False
    if seen is None:
        return None
    if (type(seen) is not dict or type(seen.get("address")) is not str
            or not re.fullmatch("[0-9a-f]{32}", seen["address"]) or type(seen.get("status")) is not str
            or seen["status"] not in LOOKUPS or not whole(seen.get("remaining_seconds"), ROUTE_SECONDS)
            or type(seen.get("request_sent")) is not bool or type(seen.get("refreshed")) is not bool):
        return False
    return seen


def peer_words(row):
    """One row of the list. The complete address comes first, so it is in view whatever follows it."""
    route = PEER_ROUTES[row["state"]]
    if row["state"] == "known" and row["hops"] is not None:
        route += f", {row['hops']} hop{'' if row['hops'] == 1 else 's'}"
    return (f"{row['address']}   {'in a route answer' if row['response'] else 'heard'} {span(row['age'])} ago · "
            f"{route} · " + (f"unverified name: {row['name']}" if row["name"] else "no name shown"))


def lookup_words(seen, peer):
    """What the last explicit route request observed, if it was for this address: this computer's route table,
    for up to 30 seconds. It is no delivery state, it says nothing of who can receive, and it starts nothing."""
    if seen is False:
        return "The status of the route request could not be read."
    if not seen or seen["address"] != peer:
        return ""
    status, dropped = seen["status"], "The stored route was dropped. " if seen["refreshed"] else ""
    if status == "waiting":
        return (dropped + ("One route request was sent. " if seen["request_sent"] else "No new request was sent. ")
                + f"Waiting up to {seen['remaining_seconds']} s for an answer. No message was sent.")
    if status == "known":
        return (dropped + ("A route arrived and is stored here. " if seen["request_sent"] else
                           "A route is stored here, so no request was sent. ")
                + "That is not delivery and does not show that the recipient can receive now. No message was "
                "sent.")
    if status == "expired":
        return (dropped + "No route arrived in 30 seconds. Nothing is asked again by itself. Ask the recipient "
                "to choose Announce, then request once more.")
    if status == "offline":
        return dropped + "The interface is offline, so no route can be seen. Nothing is asked again by itself."
    return ("Nothing was requested: the stored route had not gone after 5 seconds. Choose Refresh route again "
            "later.")


def route_question(peer, refresh):
    return (f"Ask the network once for a route to\n\n{peer}\n\n"
            + ("The route stored on this computer for this address is dropped first. If it has not gone within "
               "5 seconds, nothing is requested. " if refresh else
               "If a route to it is already stored here, nothing is requested. ")
            + "Otherwise one route request goes out over your interface, which can cause radio traffic. No "
            "message is sent, nothing is announced, your draft stays as it is and nothing is repeated by "
            "itself. For up to 30 seconds this window shows whether a route arrived. A route is not delivery "
            "and does not show that the recipient can receive now.")


DEPOSIT_UNKNOWN = ("A copy may have reached the node. Check with the recipient before sending again. "
                   "Keep the earlier attempt on file until you know what happened.")
DEPOSIT_REVIEW = ("Check all three addresses and the exact text. The operator can see the recipient, time and "
                  "size. Stay in this window for up to three minutes. A transfer cannot confirm storage or delivery.")
DEPOSIT_PRIOR = ("An earlier attempt to this recipient and node is unresolved. Check with the recipient first. "
                 "Clearing this local warning allows a new send and cannot recall a copy. This sends nothing.")
DEPOSIT_BLOCKED = ("Verify the recipient and ask the operator to announce the node. Check the connection, "
                   "then open a fresh review.")


def deposit_summary(data):
    """Only describe the event the transport observed. No mailbox result proves delivery to a recipient."""
    status, handed = data.get("status"), data.get("handed_over")
    if handed is True and status == "accepted":
        return "The node acknowledged the packet. Storage and recipient delivery are unconfirmed.", False
    if handed is True and status == "transferred":
        return "Transfer completed. Storage and recipient delivery are unconfirmed. " + DEPOSIT_UNKNOWN, False
    if handed is True and status == "no_receipt":
        return "No acknowledgment from the node. " + DEPOSIT_UNKNOWN, True
    if handed is not False:
        return DEPOSIT_UNKNOWN, True
    reason = {
        "unresolved": "Check the earlier attempt or unconfirmed direct message with the recipient first.",
        "unsupported_cost": "The node or recipient requests a stamp cost outside the supported range.",
        "too_large": "The message is too large for this node.",
        "stamp_failed": "Could not prepare the message stamp.",
        "insufficient_time": "Too little time left to wait for an acknowledgment. Open a fresh review.",
        "storage_failed": "Check the private profile and free space.",
        "busy": "A different operation is still active.",
        "expired": "The approval expired.",
        "cancelled": "The approval ended.",
    }.get(status, DEPOSIT_BLOCKED)
    return "Nothing submitted. " + reason, True


# One manual check of a private propagation node for what one sender left there. These lines promise no more
# than the engine reports. It never confirms that a node deleted anything.
MAIL_INTRO = ("Fetch messages that a sender left for you on an LXMF propagation node. Use only a private node you "
              "trust, and compare both addresses through another channel. Nothing is requested until you approve "
              "one page. Direct sends never go to this mailbox.")
MAIL_REVIEW = ("The node sees your address, timing and traffic size. Messenger lists your mailbox and downloads "
               "up to three envelopes from any sender. It decrypts them here and saves only verified text from "
               "the approved sender. Keep this window in front for up to 60 seconds.")
MAIL_KEEP = "Messenger will not request removal."
MAIL_REMOVE = ("After saving and reading back verified texts, Messenger asks the node to remove those copies. "
               "The request cannot be recalled. The node does not confirm deletion.")
MAIL_CHECKING = ("Cancel withdraws approval. The worker stops at its next check. Messages already saved stay in "
                 "your inbox.")
MAIL_WAIT = "Messaging is not connected and idle right now, so no page can be approved."
MAIL_FRONT = ("This window does not have the keyboard, so nothing was requested. Click in it, then choose the "
              "button again.")
MAIL_MORE = ("The node lists more for this recipient. The next page needs your approval again, for the same "
             "recipient, sender and node.")
MAIL_ENDED = "Approval ended. Requests already sent cannot be recalled. Check your inbox for saved messages."
MAIL_UNKNOWN = " You selected removal. Whether a request reached the node is unknown, and deletion is unconfirmed."
MAIL_RESULTS = {
    "empty": "The node listed no messages for this recipient.",
    "end_of_list": "No more items on this list.",
    "unavailable": "The sender's identity, the node's identity or a route to the node is not known here. Compare "
                   "both addresses and ask the sender and the node to announce. Nothing was requested from the node.",
    "invalid_list": "The node's list was invalid or longer than 64 items. Contact the node's operator.",
    "expired": "The time limit passed before the check ended. Look at the conversation before trying again.",
    "save_unconfirmed": "Messenger could not confirm that a message was saved. Check storage, then close and "
                        "reopen Messenger before trying again.",
    "readback_failed": "Messenger could not read back the saved messages.",
    "busy": "Another check has not ended yet. Nothing was requested.",
    "unsupported_version": "Mailbox checks need Reticulum 1.6.2 and LXMF 0.9.4. Nothing was requested.",
    **dict.fromkeys(("cancelled", "link_lost", "invalid_page", "profile_unavailable", "request_failed", "stopped",
                     "close_failed"),
                    "The check was interrupted. Look at the connection and both addresses before trying again.")}


def valid_mail_result(data, cleanup):
    """Reject incomplete and contradictory page reports before showing counts or offering another page."""
    if not isinstance(data, dict) or type(data.get("status")) is not str or type(data.get("more")) is not bool:
        return False
    status, more = data["status"], data["more"]
    success = status in ("verified", "partial", "empty", "end_of_list")
    if data.get("ok") is not success or (more and status != "partial"):
        return False
    counts = [data.get(k) for k in ("listed", "requested", "verified", "cleanup_attempted")]
    if any(type(n) is not int for n in counts):
        return False
    listed, asked, saved, removal = counts
    if not 0 <= removal <= saved <= asked <= listed <= 64 or asked > 3:
        return False
    if removal and (not cleanup or removal != saved):
        return False
    if success and cleanup and removal != saved:
        return False
    if status == "verified":
        return asked > 0 and saved == asked
    if status == "partial":
        return asked == 3 and listed > asked if more else saved < asked
    if status == "empty":
        return listed == 0
    if status == "end_of_list":
        return listed > 0 and asked == 0
    if status in ("busy", "invalid_grant", "invalid_page", "unsupported_version", "unavailable", "invalid_list",
                  "stopped"):
        return listed == 0
    # Keep counts consistent with the phase that could return this failure.
    if status == "save_unconfirmed":
        return removal == 0 and (listed == 0 or saved < asked)
    if status == "readback_failed":
        return cleanup and removal == 0 and saved > 0
    if status in ("request_failed", "invalid_response"):
        return saved == removal
    return status in MAIL_RESULTS or status == "error"


def mail_summary(data, cleanup):
    """What one page brought, in the engine's own counts. They count envelopes, which can be ones saved before."""
    if not valid_mail_result(data, cleanup):
        return "The check returned an incomplete result. Check your inbox." + (MAIL_UNKNOWN if cleanup else "")
    status = data["status"]
    asked, saved, removal = data["requested"], data["verified"], data["cleanup_attempted"]
    if status in ("verified", "partial"):
        text = f"Verified and saved {saved} of {asked} requested. The count includes previously saved copies."
        if saved < asked and removal:
            text += " No removal requested for the others."
    else:
        text = MAIL_RESULTS.get(status, "The check is incomplete. Check storage and the connection.")
        if saved:
            text += f" {saved} message{'s were' if saved != 1 else ' was'} verified and saved first."
    if removal:
        # The engine counts the attempt before link.request can fail.
        return text + f" Removal attempted for {removal}. Deletion is unconfirmed."
    if cleanup and status == "error":  # the bridge can lose the counts on an exception
        return text + MAIL_UNKNOWN
    if saved or cleanup:
        return text + " No removal was requested."
    return text


def when(timestamp):
    try:
        return datetime.fromtimestamp(timestamp).strftime("%b %d  %H:%M")
    except (OSError, OverflowError, ValueError):
        return "Unknown date"


def read_saved(profile):
    """The conversation a profile has on disk, as (rows, "") or (None, reason). The engine's own reader: no
    profile, key, lock file or history is created or changed, and nothing of Reticulum is loaded or started."""
    try:
        import messenger
        data = json.loads(messenger.saved_messages(profile))
        if data["ok"] is not True:
            return None, str(data["error"])
        rows = data["messages"]
        if not isinstance(rows, list) or any(
                type(m["outgoing"]) is not bool or type(m["timestamp"]) is not int or not address(m["peer"])
                or not all(isinstance(m[key], str) for key in ("text", "state")) for m in rows):
            raise ValueError()
        return rows, ""
    except Exception:  # never a path, a name or message text in what is shown
        return None, "Could not load saved messages."


def visible(rows):
    """Incoming rows only once the engine marks them received, so held or unverified data never shows."""
    return [m for m in rows if m["outgoing"] or m["state"] == "received"]


def facts(row):
    """What makes a row one message in one state. The same ID with another sender, text or time is another message."""
    return tuple(row.get(key) for key in ("peer", "text", "outgoing", "timestamp", "retry_ts", "state"))


def memory_rows(data, own):
    """The rows of a failed status check whose history is only unsaved, as the engine holds them in memory: every one
    well formed and of this address, or None. Unverified history, an older engine and anything malformed give None."""
    rows = data.get("messages")
    if (data.get("history") != "unsaved" or not own or data.get("address", own) != own
            or not isinstance(rows, list) or len(rows) > HISTORY_ROWS):
        return None
    ids = set()
    for m in rows:
        if (type(m) is not dict or not isinstance(m.get("id"), str) or not re.fullmatch("[0-9a-f]{64}", m["id"])
                or m["id"] in ids or not m.get("peer") or address(m["peer"]) != m["peer"]
                or type(m.get("outgoing")) is not bool
                or type(m.get("timestamp")) is not int or not 0 <= m["timestamp"] <= 253402300799
                or ("retry_ts" in m and (not m["outgoing"] or type(m["retry_ts"]) is not float
                                         or not 0 < m["retry_ts"] <= 253402300799))
                or not isinstance(m.get("text"), str) or not m["text"].strip() or "\0" in m["text"]
                or m.get("state") not in (("queued", "delivered", "failed", "unconfirmed") if m["outgoing"]
                                          else ("received",))):
            return None
        try:
            if len(m["text"].encode("utf-8")) > 2048:
                return None
        except UnicodeError:
            return None
        ids.add(m["id"])
    return rows


def row_evidence(data, rows):
    """The optional history_rows of a reply whose history is only unsaved: the storage token the engine read back
    for each of these rows, by ID. Anything not exactly as its version 1 writes it gives no evidence at all."""
    found, states = data.get("history_rows"), {m["id"]: m["state"] for m in rows}
    if (type(data) is not dict or type(found) is not dict or set(found) != {"version", "by_id"}
            or type(found["version"]) is not int or found["version"] != 1
            or type(found["by_id"]) is not dict or len(found["by_id"]) > HISTORY_ROWS
            or any(key not in states or type(value) is not dict or set(value) != {"state", "storage"}
                   or value["state"] != states[key] or type(value["storage"]) is not str
                   or value["storage"] not in STORAGE for key, value in found["by_id"].items())):
        return {}
    return {key: value["storage"] for key, value in found["by_id"].items()}


class Repeated(dict):
    """A JSON object that names a key more than once. It keeps the last value, as json does, and is no evidence."""


def unique(pairs):
    found = dict(pairs)
    return found if len(found) == len(pairs) else Repeated(found)


def private_profile():
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local" / "share"
    return data / "rnode-messenger"


class Desktop:
    def __init__(self, root):
        self.root = root
        self.profile = private_profile()
        self.backend = None
        self.session_args = None  # exactly what Connect submitted. Reconnect reuses it and never reads the form.
        self.config_seen = None  # the custom Reticulum configuration as it was when submitted
        self.session_custom = False
        self.recover = False  # the engine ended unasked after connecting, so Reconnect is offered
        self.reconnecting = False  # the start in progress came from Reconnect
        self.lingering = None  # a stopped session whose worker or jobs are not confirmed gone
        self.uncertain = False  # the text in the message box may already have been handed to LXMF
        self.retried = set()  # draft match digests, cleared only when this draft ends
        self.radio = False  # a custom profile ended without a confirmed stop
        self.doubt = False  # a failed start in this window may have changed a radio
        self.foreign = ""  # the address a kept draft was written under, once the profile reports another
        self.mixed_draft = False  # an edit under a different address cannot be safely attributed to either
        self.setup_error = ""
        self.problem_mode = None
        self.connected = False
        self.address = ""
        self.messages = []
        self.durable = {}  # facts of each row as the last answer from saved history had it, by ID
        self.unsaved = set()  # IDs the engine read back as missing from saved history after a failed save
        self.outdated = set()  # IDs it read back saved with an earlier status
        self.unsure = set()  # IDs new or changed since saved history whose save nothing confirmed
        self.unsaved_by = None  # the worker whose engine holds them: only it can still save them
        self.unsent = ""  # the engine's refusal of the draft in the message box. A storage warning says so too.
        self.sent_text = None  # what Send last took from the message box, while a refusal or no answer leaves it there
        self.kept = None  # the text the words of a stop say was kept in the message box
        self.polling = False
        self.pending = None
        self.saved_retry = None  # the pending send came from history, not the editor
        self.selected = ""
        self.draft_peer = ""
        self.contacts = []
        self.unread = set()
        self.last_view = None
        self.next_status = 0
        self.announced = False
        self.stamp_wait = None
        self.held = 0  # unverified incoming messages the engine keeps in memory
        self.history_error = ""  # the last failed status check
        self.prompt = None  # the close question while it is open
        self.return_focus = None
        self.stopping = False
        self.answer = None  # the engine's reply to shutdown, or how the exchange ended
        self.deadline = self.signals = 0
        self.start_by = 0  # when a USB start that has not answered is ended
        self.start_said = ""  # why a USB start failed, for a close that supersedes returning to Setup
        self.late_warning = ""  # a send answered with an uncertain status after closing began
        self.discard_draft = False
        self.asking = False  # an Announce or Recipient changed confirmation is open
        self.tight = False  # the window is too small for the recovery notice, so lesser things make room
        self.fold = False  # the window is too small for a bottom line of several lines: the notice shows its text
        self.notice = []  # what the recovery notice says: each part with the colour tag it is drawn in
        self.stopped = ""  # what the bottom line said when the session ended. The notice keeps it for later.
        self.shown = None  # whose conversation is drawn: this address with that peer
        self.heads = {}  # the line each drawn message starts at, with its id
        self.following = True  # the view stays with the newest message, until its reader scrolls to older ones
        self.unseen = set()  # ids of messages that arrived out of view in an open conversation, each until seen
        self.route = None  # after a Send refused for a missing route: that address, its route state and a deadline
        self.route_began = ("", 0)  # estimated watch start for older engines only
        self.ready = True  # Setup may use the profile: no worker was started, or a failed one is confirmed gone
        self.offline = ""  # "reading" the saved messages from disk, then "viewing" them, until back at Setup
        self.saved_reply = None
        self.mailbox = None  # the window for one manual check of a propagation node, while it is open
        self.deposit_body = None  # separate composer for a new delayed text, never filled from a direct draft
        self.deposit_marker = None
        self.mail_stage = ""  # form, review, checking or result
        self.mail_scope = None  # the recipient, sender and node that were reviewed, exactly as they are used
        self.mail_chain = None  # for a next page: whether the page before it was approved with removal
        self.mail_more = False  # the last answer offers a next page for the same scope
        self.mail_problem = ""  # what the form, or an approval, could not accept
        self.mail_lost = ""  # a page that ended with the session: said once, when the stop is explained
        self.grant = None  # the one approved page that is with the worker: its token, session, deadline and choice
        self.listening = False  # the engine's own word, in this worker's last snapshot, that it lists what it hears
        self.heard = None  # the rows of that snapshot, or None: off, or not what the engine writes
        self.heard_for = 0  # how many seconds the engine says it keeps a row, or 0
        self.lookup = None  # its one explicit route request: None, the engine's fields, or False where unreadable
        self.peers = None  # the window with the Recently heard list and the route request, while it is open
        self.peer_rows = []  # the rows drawn there, as they were when the list was last refreshed
        self.peer_owner = None  # the worker whose snapshot they came from
        self.peer_note = ""  # why the last press there did nothing
        self.asked = None  # the listening switch or route request that is with the worker, and which worker
        self.tokens = 0
        self.closed = False
        root.title("RNode Messenger")
        root.configure(bg=BG)
        # 760x540 holds every view with text at 96 pixels per inch. Larger text needs more, as far as the screen
        # allows.
        scale = max(1.0, round(root.winfo_fpixels("1i") / 4.8) / 20)  # steps of 5%: Tk counts whole millimetres
        wide, high = root.winfo_screenwidth() - 24, root.winfo_screenheight() - 80
        root.minsize(max(760, min(round(760 * scale), wide)), max(540, min(round(540 * scale), high)))
        root.geometry(f"{min(wide, 1024)}x{min(high, 710)}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        # The platform's question wraps at 3 inches, which breaks a 32-digit address in two. Give it a whole line.
        root.option_add("*Dialog.msg.wrapLength",
                        int(min(root.winfo_fpixels("4.5i"), root.winfo_screenwidth() - 160)))
        head = self.head = tk.Frame(root, bg=INK, padx=22, pady=14)
        head.pack(fill="x")
        mark = self.mark = tk.Canvas(head, bg=INK, width=36, height=34, highlightthickness=0)
        mark.pack(side="left", padx=(0, 8))
        mark.create_line(5, 21, 17, 10, 29, 21, fill=AQUA, width=2)
        for x, y in [(5, 21), (17, 10), (29, 21)]:
            mark.create_oval(x-4, y-4, x+4, y+4, fill=AQUA, outline="")
        self.brand = label(head, "RNode Messenger", 14, WHITE, True)
        self.brand.pack(side="left")
        self.status = label(head, "Setup", 10, AQUA, True)
        self.status.pack(side="right")
        for widget in (head, self.status):  # a new width of the window, or a status of another length
            widget.bind("<Configure>", self.fit_head, add="+")
        self.hint = label(root, "", fg=ERROR, wraplength=700)
        self.place_hint()
        self.setup()
        self.history_view()
        self.chat()
        self.update_actions()
        self.timer = self.root.after(120, self.respond)

    def setup(self):
        self.landing = tk.Frame(self.root, bg=BG)
        self.landing.pack(fill="both", expand=True)
        card = tk.Frame(self.landing, bg=WHITE, padx=20, pady=12)
        card.place(relx=0.5, rely=0.5, anchor="center")
        label(card, "Connect to Reticulum", 16, bold=True).pack(fill="x", pady=(0, 8))
        label(card, "Display name", bold=True).pack(fill="x")
        self.name = entry(card, 48)
        self.name.pack(fill="x", pady=(4, 10))
        row = self.tcp_settings = tk.Frame(card, bg=WHITE)
        row.columnconfigure(0, weight=1)
        label(row, "Reticulum TCP host", bold=True).grid(row=0, column=0, sticky="w")
        label(row, "Port", bold=True).grid(row=0, column=1, sticky="w")
        self.host, self.port = entry(row, 30), entry(row, 8)
        self.host.grid(row=1, column=0, sticky="ew", pady=4, padx=(0, 8))
        self.port.grid(row=1, column=1, pady=4)
        self.port.insert(0, "4242")
        self.custom = tk.BooleanVar()
        choice = "Use my RNode on USB" if MODE == "direct" else "Use my local Reticulum profile"
        self.local_switch = tk.Checkbutton(card, text=choice, variable=self.custom, command=self.toggle_mode,
                                           font=(UI, 10), bg=WHITE, fg=INK, anchor="w", activebackground=WHITE)
        self.local_switch.pack(fill="x", pady=(4, 2))
        self.explain = label(card, "", 9, MUTED, wraplength=560)
        self.explain.pack(fill="x", pady=(0, 10))
        actions = tk.Frame(card, bg=WHITE)
        actions.pack(fill="x")
        self.connect = button(actions, "Connect", self.start)
        # Beside Connect, so the form is no taller with larger text. Tab reaches it after Connect.
        self.saved_button = button(actions, "Saved messages", self.read_history, light=True)
        self.saved_button.pack(side="right", padx=(10, 0))
        self.connect.pack(side="left", fill="x", expand=True)
        self.name.focus_set()
        self.toggle_mode()

    def reader(self, pane, scrolled):
        """Read-only conversation text that can be selected and copied."""
        view = tk.Text(pane, state="disabled", width=12, height=3, relief="flat", wrap="word", padx=8, pady=6,
                       fg=INK, font=(UI, 11), bg=BG, yscrollcommand=scrolled)
        for tag, color in (("me", ACCENT), ("peer", INK)):
            view.tag_configure(tag, foreground=color, font=(UI, 9, "bold"), spacing1=7)
        view.tag_configure("text", spacing1=3, spacing3=7)
        view.tag_configure("empty", foreground=MUTED, spacing1=10)
        return view

    def history_view(self):
        """Saved messages before any connection. A snapshot to read: no recipient, message box, Send or retry."""
        self.saved = tk.Frame(self.root, bg=BG, padx=16, pady=10)
        pane = tk.Frame(self.saved, bg=WHITE, padx=14, pady=12)
        pane.pack(fill="both", expand=True)
        top = tk.Frame(pane, bg=WHITE)
        top.pack(fill="x")
        self.back = button(top, "Back to setup", self.close_history, light=True)
        self.back.pack(side="right", padx=(10, 0))
        label(top, "Saved messages", 13, bold=True).pack(side="left")
        self.snapshot_line = label(pane, "", 9, MUTED, wraplength=520)
        self.snapshot_line.pack(fill="x", pady=(4, 8))
        scroll = tk.Scrollbar(pane, orient="vertical")  # Tab reaches it after Back to setup, for the arrow keys
        self.history = self.reader(pane, scroll.set)
        scroll.configure(command=self.history.yview)
        scroll.pack(side="right", fill="y")
        self.history.pack(fill="both", expand=True)

    def can_setup(self):
        # Never beside a worker that is starting, running, reconnecting or not confirmed gone, or a second read.
        return self.ready and not self.offline and self.backend is None and not self.address and not self.stopping

    def setup_actions(self):
        state = "normal" if self.can_setup() else "disabled"
        self.connect.configure(state=state)
        self.saved_button.configure(state=state)

    def read_history(self):
        """Read the profile Connect would use, off Tk's thread. Viewing starts, creates and changes nothing."""
        if not self.can_setup():
            return
        self.offline, self.saved_reply = "reading", queue.SimpleQueue()
        self.setup_actions()
        self.note("Reading saved messages…")
        try:
            threading.Thread(target=lambda reply=self.saved_reply: reply.put(read_saved(str(self.profile))),
                             daemon=True).start()
        except RuntimeError:
            self.show_history(None, "Could not load saved messages.")

    def show_history(self, rows, error):
        self.offline = "" if rows is None else "viewing"
        self.setup_actions()
        if rows is None:  # stay at Setup with the form as it is. Nothing of an earlier snapshot is shown.
            self.note(error, True)
            return
        rows, view = visible(rows), self.history
        self.snapshot_line.configure(text=(
            f"Offline snapshot of this profile, read at {datetime.now().strftime('%H:%M:%S')}. Read only. "
            f"{len(rows)} message{'' if len(rows) == 1 else 's'}. A profile keeps its newest 200. Messenger started "
            "nothing and sent nothing. To send or receive, go back and choose Connect."))
        view.configure(state="normal")
        if not rows:
            view.insert("end", "No saved messages yet. Messages you send or receive will appear here.", "empty")
        for msg in rows:
            # Nothing is delivering now. A message saved as queued has no confirmed outcome.
            state = shown_state("unconfirmed" if msg["state"] == "queued" else msg["state"])
            view.insert("end", f"{'To' if msg['outgoing'] else 'From'} {msg['peer']}    {when(msg['timestamp'])}    "
                        f"{state if msg['outgoing'] else shown_state('received')}\n",
                        "me" if msg["outgoing"] else "peer")
            view.insert("end", msg["text"] + "\n", "text")
        view.configure(state="disabled")
        view.see("end")
        self.landing.pack_forget()
        self.saved.pack(fill="both", expand=True)
        self.status.configure(text="Offline snapshot")
        self.note()
        self.back.focus_set()

    def close_history(self):
        """Back to Setup with the form as it was left. The snapshot is dropped."""
        if self.offline != "viewing":
            return
        self.offline = ""
        self.history.configure(state="normal")
        self.history.delete("1.0", "end")
        self.history.configure(state="disabled")
        self.saved.pack_forget()
        self.landing.pack(fill="both", expand=True)
        self.status.configure(text="Setup")
        self.setup_actions()
        self.saved_button.focus_set()

    def toggle_mode(self):
        custom = self.custom.get()
        if self.problem_mode is not None and self.problem_mode != custom:
            self.note()
        # Keep room for profile paths, errors and both actions at large text
        # sizes. Switching back restores the fields and their current values.
        if custom:
            self.tcp_settings.pack_forget()
        else:
            self.tcp_settings.pack(fill="x", before=self.local_switch)
        self.host.configure(state="disabled" if custom else "normal")
        self.port.configure(state="disabled" if custom else "normal")
        if custom and MODE == "direct":
            self.explain.configure(text=f"Set up one RNode on USB in\n{self.profile / 'reticulum/config'}")
        elif custom:
            self.explain.configure(text=f"Configure your RNode interface in\n{self.profile / 'reticulum/config'}")
        else:
            self.explain.configure(text="Enter a Reticulum server you trust. Your identity and message history stay in this account's profile.")

    def chat(self):
        self.inbox = tk.Frame(self.root, bg=BG, padx=16, pady=10)
        top = tk.Frame(self.inbox, bg=BG)
        top.pack(fill="x", pady=(0, 8))
        # Where larger text leaves the row too narrow, the caption takes a second line. All of it stays readable,
        # and so do the address and both buttons.
        self.caption = label(top, "My LXMF address", 9, MUTED, True)
        self.caption.grid(row=0, column=0, sticky="w", padx=(0, 7))
        self.caption_width = self.caption.winfo_reqwidth()
        # A read-only field as wide as an address, so all of it can be selected and copied by pointer or keyboard
        # as well as with Copy. Tab reaches it before Copy and selects it whole.
        self.own = tk.StringVar(master=top)
        self.my_id = tk.Entry(top, textvariable=self.own, state="readonly", width=32, font=(MONO, 10), fg=INK,
                              readonlybackground=BG, selectbackground=ACCENT, selectforeground=WHITE, relief="flat",
                              bd=0, highlightthickness=1, highlightbackground=BG, highlightcolor=INK)
        self.my_id.grid(row=0, column=1)
        self.copy = button(top, "Copy", self.copy_id, light=True)
        self.copy.grid(row=0, column=2, padx=7)
        self.share = button(top, "Announce", self.announce, light=True)
        self.share.grid(row=0, column=4)
        top.columnconfigure(0, weight=1)
        top.columnconfigure(3, weight=1000)
        self.toolbar = top
        top.bind("<Configure>", lambda _e: self.fit_caption())
        # Shown only while the engine reports held or discarded unverified messages.
        self.verify = tk.Label(self.inbox, text="", font=(UI, 10), bg=PALE, fg=INK, anchor="w",
                               justify="left", wraplength=700, padx=10, pady=6)
        # What an unexpected stop left unknown. It outlasts every note and error in the hint line, and it is the
        # only place that offers Reconnect.
        self.recovery = tk.Frame(self.inbox, bg=PALE, padx=10, pady=6)
        self.again = button(self.recovery, "Reconnect", self.reconnect)
        # Read-only text that can be selected and copied. In a window too small for all of it, it scrolls, so
        # the conversation below stays readable.
        self.recovery_scroll = tk.Scrollbar(self.recovery, orient="vertical")
        self.recovery_text = tk.Text(self.recovery, state="disabled", height=1, width=12, wrap="word", bd=0,
                                     font=(UI, 10), bg=PALE, fg=INK, relief="flat", cursor="arrow", takefocus=False,
                                     highlightthickness=1, highlightbackground=PALE, highlightcolor=INK,
                                     yscrollcommand=self.recovery_scroll.set)
        self.recovery_scroll.configure(command=self.recovery_text.yview)
        self.recovery_text.tag_configure("error", foreground=ERROR)
        self.recovery_text.tag_configure("note", foreground=ACCENT)
        self.recovery_text.pack(side="left", fill="x", expand=True)
        left = tk.Frame(self.inbox, bg=WHITE, width=196, padx=12, pady=12)
        left.pack(side="left", fill="y", padx=(0, 12))
        label(left, "Conversations", 11, bold=True).pack(fill="x")
        label(left, "Recent addresses", 9, MUTED).pack(fill="x", pady=(3, 8))
        # Two rows at the least, where it was four: that pays for the mailbox button below, so this column still
        # asks for less height than the conversation does and a stop notice keeps the room it had.
        self.recent = tk.Listbox(left, width=18, height=2, font=(MONO, 10), bg=WHITE, fg=INK,
                                 selectbackground=PALE, selectforeground=ACCENT,
                                 relief="flat", highlightcolor=ACCENT, activestyle="none",
                                 exportselection=False)
        # Packed first, so a short window shortens the list and not this reminder.
        label(left, "History is stored locally.\nKeep your profile private.", 9, MUTED).pack(side="bottom", pady=(12, 0))
        # Opens the form for one manual check of a private propagation node. Pressing it requests nothing, and a
        # direct send that fails never points here. Tab reaches it after the list.
        self.mail_button = button(left, "Check mailbox…", self.open_mailbox, light=True)
        if MODE == "private":  # the Direct build has no mailbox check, so it offers none
            self.mail_button.pack(side="bottom", fill="x", pady=(10, 0))
            self.leave_button = button(left, "Leave a message…", partial(self.open_mailbox, leaving=True), light=True)
            self.leave_button.pack(side="bottom", fill="x", pady=(6, 0))
        self.recent.pack(fill="both", expand=True)
        self.recent.bind("<<ListboxSelect>>", self.select)
        pane = tk.Frame(self.inbox, bg=WHITE, padx=14, pady=12)
        pane.pack(fill="both", expand=True)
        self.heading = label(pane, "Recipient LXMF address", 10, bold=True)
        self.heading.pack(fill="x")
        self.recipient = entry(pane, 32, mono=True)
        self.recipient.pack(fill="x", pady=(4, 8))
        self.to_address = tk.StringVar(master=pane)
        self.recipient.configure(textvariable=self.to_address)
        self.guide = label(pane, "", 9, MUTED, wraplength=520)
        self.guide.pack(fill="x", pady=(0, 6))
        # Larger text in a small window: wrap at the width there is, so that no word is cut off at the right.
        self.guide.bind("<Configure>", lambda e: self.guide.configure(wraplength=max(1, min(520, e.width - 4))))
        self.keys = label(pane, "Ctrl + Enter sends. Enter adds a line.", 9, MUTED)
        self.keys.pack(side="bottom", fill="x", pady=(5, 0))
        compose = self.compose = tk.Frame(pane, bg=WHITE)
        compose.pack(side="bottom", fill="x", pady=(9, 0))
        # Created before Send, so Tab goes on from Send to the rest of the window and not back here.
        self.body = tk.Text(compose, font=(UI, 11), height=3, width=12, wrap="word",
                            bg=BG, fg=INK, relief="flat", padx=8, pady=6,
                            highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT)
        self.send_button = button(compose, "Send", self.send)
        self.send_button.pack(side="right", padx=(10, 0))
        # Shown while this conversation holds a message from you that its engine can send again under its own
        # ID. It reviews that message in full, without typing it again. Tab reaches it after Send.
        self.retry_button = button(compose, "Retry unconfirmed…", self.retry_saved, light=True)
        # At 800 x 600 with large text the single-line label leaves only a few characters for a draft.
        width = self.retry_button.tk.call("font", "measure", self.retry_button["font"], "unconfirmed…")
        self.retry_button.configure(wraplength=int(width) + 2, padx=7, pady=3)
        self.body.pack(side="left", fill="x", expand=True)
        self.body.bind("<Control-Return>", self.send)
        self.body.bind("<<Modified>>", self.draft_changed)
        self.body.bind("<Tab>", lambda _e: self.focus_send())
        scroll = self.scroll = tk.Scrollbar(pane, orient="vertical")
        # Three lines are the least it is given: one message with its heading and state.
        self.transcript = self.reader(pane, self.scrolled)
        scroll.configure(command=self.transcript.yview)
        # Lies in the free room right of the recipient heading's words: it covers no message and moves nothing.
        # Tab reaches it after the scrollbar.
        self.reveal = button(pane, "", self.show_unseen, light=True)
        self.reveal.configure(padx=8, pady=0)
        # Opens the Recently heard list and the one route request, in both builds. It lies in the free room right
        # of the words under the message box and is as low as they are: it moves nothing, so the window asks for
        # the room it did. A button in the column of recent addresses made that column ask for more height than
        # the conversation, and one in the top row left no room for the address at larger text. Pressing it reads
        # what the last status check said and asks the engine for nothing. Tab reaches it after New messages.
        self.peers_button = button(pane, "Peers…", self.open_peers, light=True)
        self.peers_button.configure(font=(UI, 9, "bold"), padx=8, pady=0)
        self.peers_button.place(in_=self.keys, relx=1, rely=1, anchor="se")
        scroll.pack(side="right", fill="y")
        self.transcript.pack(fill="both", expand=True)
        self.transcript.bind("<Configure>", self.conversation_resized)
        self.heading.bind("<Configure>", lambda _e: self.offer_unseen())  # the room beside its words changed
        # Include mouse selection paste, cutting and changes from assistive tools.
        self.to_address.trace_add("write", self.recipient_changed)

    def fit_caption(self):
        # The row less the address, both buttons and the 21 pixels of padding between the four.
        room = self.toolbar.winfo_width() - 21 - sum(w.winfo_reqwidth() for w in (self.my_id, self.copy, self.share))
        self.caption.configure(wraplength=0 if room >= self.caption_width else max(1, room))

    def recipient_changed(self, *_):
        if self.route and address(self.to_address.get()) != self.route["peer"]:
            self.route = None  # the notice was about the address Send was refused for, and no other
        # A paste can clear the field before inserting a new address. Retain the
        # original peer through intermediate empty or invalid values.
        if not self.body.get("1.0", "end-1c").strip():
            self.draft_peer = ""
        elif not self.draft_peer:
            self.draft_peer = self.selected
        self.view()
        self.show_peers()  # the route request there is for the recipient shown here

    def draft_changed(self, event=None):
        if self.body.edit_modified():
            self.body.edit_modified(False)
            if not self.body.get("1.0", "end-1c").strip():
                self.draft_peer = ""
                if self.stopping and self.pending == "send":
                    # An unexpected exit unlocks the draft before cleanup ends. Its replacement
                    # does not own the interrupted send, even if it is typed before finish().
                    self.pending = None
                    self.late_warning = ("Messenger cannot confirm whether the earlier message was handed to "
                                         "LXMF. Check the conversation before resending.")
                self.settle()
            else:
                self.unsend(False)  # the text is no longer what the engine refused, though it can be sent again
                if self.foreign and not self.mixed_draft:
                    self.mixed_draft = True
                    self.show_recovery()
            self.restate()

    def restate(self):
        """After a stop, the words that the last message's text was kept in the message box go once the box holds
        anything else. Everything else said about the stop stays."""
        if self.kept is None or self.body.get("1.0", "end-1c").strip() == self.kept:
            return
        said, self.kept = self.stopped, None
        self.stopped = self.stopped.replace(" " + KEPT, "")
        if said and self.hint["text"] == said:
            self.say(self.stopped, True)
        self.show_recovery()

    def unsend(self, cleared):
        """The refused text was changed, or cleared. The words about that text go, and an error about anything
        else stays. A cleared draft also takes the refusal itself, with its advice to retry, off the bottom line."""
        refusal, warned, self.unsent = self.unsent, self.history_warning(), ""
        if refusal and warned and self.hint["text"] == warned:
            self.say(self.history_warning(), True)  # so a successful next check can retire the storage warning
        elif refusal and cleared and self.hint["text"] == refusal:
            self.note()  # what is still known: the storage warning of a failed check, or nothing

    def settle(self):
        # The text that an uncertain send or an earlier address was bound to is gone, by a send or by the user.
        self.retried.clear()
        self.sent_text = None  # the next text in the box is a new message
        self.unsend(True)
        if self.uncertain or self.foreign:
            self.uncertain, self.foreign, self.mixed_draft = False, "", False
            self.show_recovery()

    def focus_send(self):
        self.send_button.focus_set()
        return "break"

    def note(self, text="", error=False):
        if error:
            self.clear_route()  # another error is the one to read now
        elif not text and self.history_error:
            text, error = self.history_warning(), True  # nothing newer to say, and history is still not saved
        self.say(text, error)

    def history_warning(self):
        """The one warning while history cannot be saved, naming messages shown only from memory, if any, and a
        refused draft that is still in the message box."""
        return self.history_error and (self.history_error + mark_note(self.marked()) +
                                       (" " + NOT_SENT if self.unsent else ""))

    def marked(self):
        """The marks of a failed save on any message now."""
        return {kind for kind, *_ in MARKS if getattr(self, kind)}

    def flag(self, key):
        """The label a failed save left on this message, or nothing."""
        return next((" · " + label for kind, label, *_ in MARKS if key in getattr(self, kind)), "")

    def say(self, text, error):
        self.problem_mode = None
        self.hint.configure(text=text, fg=ERROR if error else ACCENT)
        if self.fold or self.stopped:
            self.show_recovery()  # the notice shows what the bottom line does not

    def fit_head(self, event=None):
        """The whole status, and the name beside it only where both fit. With larger text on a small screen the
        name gives way: the window's own title still shows it, and the status says what messaging is doing."""
        if self.head.winfo_width() <= 1:
            return  # not laid out yet
        room = self.head.winfo_width() - 2 * int(self.head["padx"]) - self.mark.winfo_reqwidth() - 8
        fits = self.brand.winfo_reqwidth() + 16 + self.status.winfo_reqwidth() <= room
        if fits and not self.brand.winfo_manager():
            self.brand.pack(side="left", after=self.mark)
        elif not fits and self.brand.winfo_manager():
            self.brand.pack_forget()

    def place_hint(self):
        if self.fold:
            self.hint.pack_forget()
        elif not self.hint.winfo_manager():
            # Next after the title bar, as at the start: what is packed first is given its room first.
            self.hint.pack(side="bottom", fill="x", padx=20, pady=8, after=self.head)

    def hint_lines(self):
        if not self.hint["text"] or not self.root.winfo_viewable():
            return 0  # nothing to read, or a window that is not on screen and has no size to run short of
        line = int(self.root.tk.call("font", "metrics", self.hint["font"], "-linespace"))
        return self.hint.winfo_reqheight() // line

    def clear_route(self):
        if self.route:
            self.route = None
            self.show_guide()

    def show_guide(self):
        """The line under the recipient: the route notice for exactly this address, else the first-contact
        reminder. It only informs. Send and Announce follow the interface status, as before."""
        peer = address(self.to_address.get()) or ""
        notice = ""
        if self.route and self.route["peer"] == peer:
            state = self.route["state"]
            notice = ROUTE_KNOWN if state == "known" and self.connected else ROUTE_NOTICES.get(
                state, ROUTE_NOTICES["unknown"])
            if self.route.get("retry_id"):
                # A late proof can hide the action or make it refer to a different message, whatever the route.
                if (self.retry_candidate() or {}).get("id") != self.route["retry_id"]:
                    notice = "Nothing sent. The retry choice changed. Check the conversation."
                elif notice == ROUTE_KNOWN:
                    notice = RETRY_KNOWN
                else:
                    notice = notice.removesuffix(" Your text is kept.")
        guidance = notice or first_contact(peer, self.messages, self.announced)
        if not notice and guidance and self.stamp_wait is not None:
            guidance = "First contact — wait for both local stamps. This can take several minutes."
        colour = ACCENT if notice in (ROUTE_KNOWN, RETRY_KNOWN) else ERROR
        self.guide.configure(text=guidance, fg=colour if notice else MUTED)
        self.place_guide()

    def show_verification(self, text):
        # A separate banner, so status polling never replaces an error or a note in the hint line.
        if text == self.verify["text"]:
            return
        self.verify.configure(text=text)
        if text:
            self.verify.pack(fill="x", pady=(0, 8), after=self.toolbar)
        else:
            self.verify.pack_forget()

    def show_recovery(self):
        live = self.recover or self.backend is not None  # otherwise finish() has put these in the hint line
        parts = []
        if self.uncertain and live:
            parts.append(SEND_UNKNOWN if self.kept is not None else SEND_UNKNOWN.replace(" " + KEPT, ""))
        if self.foreign and live:
            why = ("This draft was edited under more than one LXMF address." if self.mixed_draft else
                   f"This profile now reports a different LXMF address. The draft was written as {self.foreign}.")
            parts.append(why + " Copy what you need, then clear the message box to write a new message.")
        # What was said when the session ended stays here once the bottom line says something else. In a window
        # too short for it, the bottom line itself is read here, in its own colour, and returns to the bottom
        # when there is room again. Both come after what concerns the draft and before the details of Reconnect.
        now = self.hint["text"]
        middle = [(self.stopped, "error")] if self.stopped and (self.fold or now != self.stopped) else []
        if self.fold and now != self.stopped:
            middle.append((now, "error" if str(self.hint["fg"]) == ERROR else "note"))
        lead = " ".join(parts)
        parts = []
        if self.recover:
            if self.radio:
                parts.append(RADIO_UNKNOWN)
            _, host, port, name = self.session_args
            if self.lingering:
                parts.append(f"Reconnect waits until the messaging process ({self.lingering.proc.pid}) and its "
                             "jobs have exited. The profile may still be locked. Check them before restarting.")
            elif not self.session_custom:  # a custom profile is described by the question Reconnect asks
                parts.append(f"Reconnect uses what you submitted: {name}, TCP host {host}, port {port}. It sends "
                             "and announces nothing.")
            self.again.configure(state="normal" if self.can_reconnect() else "disabled")
            # Packed before the text so it is never clipped, and before the scrollbar so that stays by its text.
            self.again.pack(side="right", padx=(10, 0), before=self.recovery_scroll
                            if self.recovery_scroll.winfo_manager() else self.recovery_text)
        else:
            self.again.pack_forget()
        pieces = [(lead, ""), *middle, (" ".join(parts), "")]
        pieces = [piece for piece in pieces if piece[0]]
        if pieces != self.notice:
            self.notice = pieces
            self.recovery_text.configure(state="normal")
            self.recovery_text.delete("1.0", "end")
            for n, (words, tag) in enumerate(pieces):
                self.recovery_text.insert("end", " " * bool(n) + words, tag)
            self.recovery_text.configure(state="disabled")
        self.place_hint()
        if pieces:
            self.recovery.pack(fill="x", pady=(0, 8), after=self.toolbar)
            self.root.update_idletasks()  # the text needs its width before its lines can be counted
            self.fit_recovery()
        else:
            self.recovery.pack_forget()

    def fit_recovery(self):
        """Keep the newest message and its state readable under the recovery notice, or under a route notice.
        A window too small for both first gives up the keyboard reminder, an empty first-contact line and one
        line of the message box. If that is not enough, the recovery notice scrolls, and a bottom line of
        several lines is read in the notice, where it scrolls with it."""
        text = self.recovery_text
        if not self.recovery.winfo_manager():
            short = self.root.winfo_height() < self.root.winfo_reqheight()
            # No notice yet, and a bottom line of several lines leaves the conversation too little: a notice
            # shows it. Without a notice nothing is folded, so a line that was emptied there is placed again.
            if self.fold != bool(short and self.inbox.winfo_manager() and self.hint_lines() > 1):
                self.fold = not self.fold
                self.show_recovery()
                return
            # Make room for the route notice or the unconfirmed message while the retry action is visible.
            self.tighten(bool(self.route or self.retry_button.winfo_manager()) and (self.tight or short))
            return
        if text.winfo_width() <= 1 or not text.dlineinfo("@0,0"):
            return  # not drawn yet. The next tick measures it.
        line, shown = text.dlineinfo("@0,0")[3], int(text["height"])
        lines = int(text.tk.call(text, "count", "-displaylines", "1.0", "end"))

        def room():  # lines the notice can have while everything else keeps its smallest size
            self.root.update_idletasks()
            return (self.root.winfo_height() - self.root.winfo_reqheight()) // line + shown
        was = self.tight
        # Five lines is more than tightening frees, so a window near the limit cannot flip back and forth.
        if (not was and room() < lines) or (was and room() >= lines + 5):
            self.tighten(not was)
        # Still no room for two lines of the notice: the conversation is left with less than a message. A bottom
        # line of several lines then moves into the notice. It moves back when it is short again, or when the
        # window has room for it and two lines more, so that a window near the limit cannot flip back and forth.
        long = self.hint_lines() > 1
        if self.fold != (long and (self.fold or (self.tight and room() < 2))) or (
                self.fold and not self.tight and (room() - lines - 2) * line >= self.hint.winfo_reqheight()):
            self.fold = not self.fold
            self.show_recovery()
            return
        fit = min(lines, max(2, room()))  # at least two lines of a longer notice, however small the window
        scrolls = lines > fit
        if fit == shown and scrolls == bool(self.recovery_scroll.winfo_manager()) and was == self.tight:
            return
        text.configure(height=fit, takefocus=scrolls)  # the keyboard reaches it only when there is more to read
        if scrolls:
            self.recovery_scroll.pack(side="right", fill="y", padx=(6, 0), before=text)
        else:
            self.recovery_scroll.pack_forget()

    def conversation_resized(self, event):
        # A notice, a longer hint or another window size changes the room. Tk keeps the top line, which is what
        # a reader of older messages needs. Whoever follows the conversation needs its end. The scrollbar is
        # told of the new view only after this, so the flag still describes the view before the change.
        if self.following:
            self.show_newest()

    def scrolled(self, first, last):
        self.scroll.set(first, last)
        self.following = self.at_newest()
        self.offer_unseen()

    def at_newest(self):
        view = self.transcript  # at its end, or at the heading of a newest message that is longer than the view
        # After a change of width Tk estimates the scroll position until it has measured every line again. The
        # last line on screen is the end whatever the estimate says.
        return (view.yview()[1] >= 1 or bool(view.dlineinfo("end-1c"))
                or view.index("@0,0").split(".")[0] == str(max(self.heads, default=0)))

    def show_newest(self):
        """Follow the conversation: its end and, before anything else, the newest heading with its state."""
        view = self.transcript
        view.see("end")
        if self.heads:
            head = f"{max(self.heads)}.0"
            if view.dlineinfo(head):
                view.see(head)  # in view. Uncover it if the top edge cuts it.
            else:
                view.yview(head)  # a message longer than the view starts at its heading
        self.following = True
        self.offer_unseen()

    def offer_unseen(self):
        """Offer the messages that arrived out of view, each until the first line of its text has been in view."""
        view = self.transcript

        def hidden(line):
            box = view.dlineinfo(f"{line + 1}.0")
            return not box or box[1] < 0 or box[1] + box[3] > view.winfo_height()
        self.unseen -= {ident for line, ident in self.heads.items() if ident in self.unseen and not hidden(line)}
        count = sum(ident in self.unseen for ident in self.heads.values())
        if not count:
            if self.reveal.winfo_manager():
                try:
                    held = self.root.focus_get() is self.reveal
                except (KeyError, tk.TclError):
                    held = False
                self.reveal.place_forget()
                if held:
                    self.focus(self.body)  # the keyboard never stays on a control that is no longer there
            return
        # Never over the heading's words: the short form where larger text leaves less room, and no wider than
        # the room in any case.
        room = max(1, self.heading.winfo_width() - self.heading.winfo_reqwidth())
        for text in (f"New messages · {count}", f"New · {count}"):
            if text != self.reveal["text"]:
                self.reveal.configure(text=text)
            if self.reveal.winfo_reqwidth() <= room:
                break
        self.reveal.place(in_=self.heading, relx=1, rely=0.5, anchor="e",
                          width=min(room, self.reveal.winfo_reqwidth()))

    def show_unseen(self):
        """Bring the first message that arrived out of view to the top. Later ones follow it or stay offered."""
        lines = [line for line, ident in self.heads.items() if ident in self.unseen]
        if lines:
            self.transcript.yview(f"{lines[0]}.0")
            self.following = self.at_newest()
            self.offer_unseen()
        if not self.reveal.winfo_manager():
            self.focus(self.body)  # the control is gone now, and a reply is the likely next step

    def spot(self, index):
        """A place in the drawn conversation as message id, line within that message and column."""
        line, column = map(int, self.transcript.index(index).split("."))
        start = max((n for n in self.heads if n <= line), default=0)
        return self.heads.get(start), line - start, column

    def find(self, spot):
        """The same place after the rows were drawn again, or None when its message is no longer shown."""
        ident, lines, column = spot
        return next((f"{start + lines}.{column}" for start, drawn in self.heads.items() if drawn == ident), None)

    def selection(self):
        """What is selected in the conversation: both ends as places, the text, and the ids of its messages."""
        view = self.transcript
        ends = [str(index) for index in view.tag_ranges("sel")]
        if len(ends) != 2:
            return None
        first, last = (int(view.index(index).split(".")[0]) for index in (ends[0], ends[1] + " - 1 chars"))
        first = max((line for line in self.heads if line <= first), default=0)
        return ([self.spot(end) for end in ends], view.get(*ends),
                [ident for line, ident in self.heads.items() if first <= line <= last])

    def tighten(self, tight):
        if tight == self.tight:
            return
        self.tight = tight
        self.body.configure(height=2 if tight else 3)
        if tight:
            self.keys.pack_forget()
        else:
            self.keys.pack(side="bottom", fill="x", pady=(5, 0), before=self.compose)
        self.place_guide()

    def place_guide(self):
        if self.tight and not self.guide["text"]:
            self.guide.pack_forget()
        elif not self.guide.winfo_manager():
            self.guide.pack(fill="x", pady=(0, 6), after=self.recipient)

    def launch(self, status, approved_config=None):
        try:
            self.backend = Backend(approved_config)
        except OSError:
            self.note("Could not start the messaging process.", True)
            return False
        self.status.configure(text=status)
        self.note()
        self.backend.call("start", *self.session_args)
        self.start_by = time.monotonic() + START_WAIT if MODE == "direct" and self.session_custom else 0
        return True

    def can_reconnect(self):
        # Only after an unexpected stop, with every process of that session confirmed gone and no question open.
        return self.recover and self.backend is None and not self.lingering and not self.asking

    def reconnect(self):
        """Start the engine again after an unexpected stop: only when asked, and only with what Connect
        submitted. Sends, announces and retries nothing."""
        if not self.can_reconnect():
            return
        reviewed = None
        if self.session_custom:
            reviewed, settings = self.local_profile(self.session_args[0], "Reconnect")
            if reviewed is None:
                return
            same = reviewed == self.config_seen
            state = (f"{settings}\n\nThese settings {'are unchanged' if same else 'have changed'} since you "
                     f"connected. {USB_WARNING}" if settings else
                     f"That file {'is unchanged' if same else 'has changed'} since you connected. It can bring a "
                     "radio online and cause radio traffic. Messenger cannot confirm the state the radio was left "
                     "in. Check the radio, its settings and its antenna first.\n\nMessenger sends and announces "
                     "nothing by itself.\n\nBring these interfaces online?")
            # The platform's message box cuts off a text as long as the USB settings on a small screen.
            agreed = self.ask("review" if settings else "askyesno", "Reconnect with your Reticulum profile",
                              f"Reconnect starts Reticulum again as {self.session_args[3]} with\n"
                              f"{self.profile / 'reticulum/config'}\n\n{state}",
                              parent=self.root, **({} if settings else dict(icon="warning", default="no")))
            # Tk keeps delivering events while the question is open.
            if not agreed or not self.can_reconnect():
                self.show_recovery()
                return
            if not self.unchanged(self.session_args[0], reviewed, "Reconnect"):
                return
        self.reconnecting = self.launch("Reconnecting…", reviewed)
        if self.reconnecting:
            self.stopped = ""  # answered. A Reconnect that fails says so itself.
        self.show_recovery()

    def setup_problem(self, text, custom):
        """Clear a form error only when the user switches away from its transport."""
        self.note(text, True)
        self.problem_mode = custom

    def local_profile(self, profile, action):
        """The local profile as it is now, as (what the worker will compare, the settings to show). Direct checks
        the USB profile and its device and lists every setting the radio will use. Private fingerprints the file
        and lists nothing. A file that cannot be read, or that Direct does not accept, gives None and says why."""
        if MODE != "direct":
            seen = config_digest(profile)
            if seen is None:
                self.setup_problem(f"Cannot read reticulum/config. Check the file and choose {action} again.", True)
            return seen, ""
        try:
            found = usb_profile.inspect(profile)
        except usb_profile.Refused as refusal:
            self.setup_problem(f"Nothing was started. {refusal}", True)
            return None, ""
        return (found["config"], found["node"], found["source_digest"]), usb_profile.summary(found)

    def unchanged(self, profile, seen, action):
        """After its question: whether the profile, and in Direct its device, are still what was answered. If not,
        says why. A device that went or moved while the question was open is named, not the file."""
        now = self.local_profile(profile, action)[0]  # a refusal has already said why
        if now is not None and now != seen:
            moved = MODE == "direct" and now[0] == seen[0] and now[2] == seen[2]  # the same file, another node
            self.setup_problem(PORT_CHANGED if moved else CONFIG_CHANGED, True)
        return now == seen

    def start(self):
        if not self.can_setup():  # once connected, the hidden form never starts anything again
            return
        host = self.host.get().strip()
        port = self.port.get().strip()
        if self.custom.get():
            host, port = "", 0
        elif not host or len(host) > 253 or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            self.setup_problem("Enter a TCP host and a port from 1 to 65535.", False)
            return
        name = self.name.get().strip()
        if not name or len(name.encode()) > 48:
            self.note("Enter a display name up to 48 UTF-8 bytes.", True)
            return
        seen = None
        if port == 0:
            # A local profile starts only as it was read here. One that cannot be read starts nothing.
            seen, settings = self.local_profile(str(self.profile), "Connect")
            if seen is None:
                return
            if settings:  # Direct: every setting the radio will use, before anything is started
                agreed = self.ask("review", "Connect to this RNode",
                                  f"Connect starts Reticulum as {name} with these settings from\n"
                                  f"{self.profile / 'reticulum/config'}\n\n{settings}\n\n{USB_WARNING}",
                                  parent=self.root)
                if not agreed or not self.can_setup():  # Tk keeps delivering events while the question is open
                    self.note("Not connected. Nothing was started.")
                    return
                if not self.unchanged(str(self.profile), seen, "Connect"):
                    return
        # The form stays editable during startup and exists, hidden, afterwards. Only this snapshot is used.
        self.session_args = (str(self.profile), host, int(port), name)
        self.session_custom = port == 0
        self.config_seen = seen
        if self.launch("Connecting…", self.config_seen):
            self.ready = False
            self.setup_actions()

    def copy_id(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.address)
        self.note("LXMF address copied.")

    def can_submit(self):
        return self.backend is not None and self.connected and not self.pending and not self.stopping

    def update_actions(self):
        state = "normal" if self.can_submit() else "disabled"
        self.share.configure(state=state)
        self.send_button.configure(state=state)
        self.retry_button.configure(state=state)
        self.mail_button.configure(state="normal" if self.can_mail() and not self.mailbox else "disabled")
        if MODE == "private":
            self.leave_button.configure(state=self.mail_button["state"])
        self.mail_actions()
        self.peers_button.configure(state="normal" if self.can_list() and not self.peers else "disabled")
        self.show_peers()

    def announce(self):
        if self.can_submit() and self.ask("askokcancel", "Announce identity",
                "Share your LXMF address and display name with the connected Reticulum network?",
                parent=self.root):
            # Tk can deliver status updates while a confirmation is open.
            if self.can_submit():
                self.submit("announce")

    def ask(self, kind, *args, **kw):
        # A close request waits until this confirmation is answered.
        self.asking = True
        try:
            return (review if kind == "review" else getattr(messagebox, kind))(*args, **kw)
        finally:
            self.asking = False
            self.show_recovery()  # messaging may have stopped under the question, which kept Reconnect disabled

    def submit(self, op, *args, saved_retry=None):
        if op not in ("send", "announce") or len(args) not in ARITY[op]:
            return
        if op == "send":
            self.clear_route()  # a new attempt. Its own answer says what is known then.
            self.saved_retry, self.unsent = saved_retry, ""
        self.pending = op
        self.update_actions()
        self.note("Sending…" if op == "send" else "Announcing…")
        self.backend.call(op, *args)

    def send(self, event=None):
        if not self.can_submit():
            return "break"
        peer = address(self.recipient.get())
        text = self.body.get("1.0", "end-1c")
        if not peer:
            self.note("Enter a 32-digit hexadecimal LXMF address.", True)
            self.recipient.focus_set()
        elif not text.strip() or len(text.encode()) > 2048:
            self.note("Enter a message up to 2,048 UTF-8 bytes.", True)
            self.body.focus_set()
        elif self.foreign:
            self.note("Clear the message box, then write the message again to send it from the address shown "
                      "above.", True)
            self.body.focus_set()
        else:
            repeat, copy = self.repeat_of(peer, text)
            # A single arrival can evict a declined retry from a full history. Retain the
            # warning across recipient changes. At capacity, ask before any fresh send.
            match = draft_match(peer, text)
            if repeat and len(self.retried) < DRAFT_MATCH_LIMIT:
                self.retried.add(match)
            if repeat in ("wait", "held"):  # never a new message beside a copy that may have arrived
                self.note(REPEAT_WAIT if repeat == "wait" else REPEAT_HELD, True)
                self.body.focus_set()
                return "break"
            newest = self.newest_copy(peer, text)
            stopped = ("Messenger could not confirm whether this text was already handed to LXMF before messaging "
                       "stopped. " if self.uncertain else "")
            questions = []
            if self.draft_peer and peer != self.draft_peer:
                questions.append(("askyesno", self.recipient, "Recipient changed",
                                  f"This draft was written for\n{self.draft_peer}\n\nSend it instead to\n{peer}?"))
            if repeat == "retry":
                questions.append(("askretrycancel", self.body, "Retry same message?", stopped +
                                  f"This text to this address is marked {shown_state('unconfirmed')} and may already "
                                  "have arrived. You can ask the recipient first.\n\nRetry sends that message again "
                                  "under its original ID instead of making a new one. The recipient can still receive "
                                  f"it twice.\n\nRecipient:\n{peer}"))
            elif self.uncertain or match in self.retried or len(self.retried) >= DRAFT_MATCH_LIMIT:
                # A row the engine saved before it stopped says more than the warning can.
                questions.append(("askyesno", self.body, "Possible duplicate", stopped +
                                  (f"This conversation shows the same text as a message from you, marked "
                                   f"{shown_state(newest)}. Messenger cannot tell whether the recipient has "
                                   "it. Ask them first." if newest else "Check the conversation first.") +
                                  f"\n\nSend it again to\n{peer}?"))
            for kind, widget, title, question in questions:
                if not self.ask(kind, title, question, parent=self.root, icon="warning",
                                default="cancel" if kind == "askretrycancel" else "no"):
                    self.note()  # an earlier line, such as a repeat refused for another text, is not about this one
                    widget.focus_set()
                    return "break"
                if address(self.recipient.get()) != peer or self.body.get("1.0", "end-1c") != text:
                    return "break"
                # A late answer: messaging stopped, or what the question said or which copy a retry would send changed.
                if (not self.can_submit() or self.repeat_of(peer, text) != (repeat, copy)
                        or self.newest_copy(peer, text) != newest):
                    self.note("Send status changed while the question was open. Check the conversation before "
                              "sending again.", True)
                    return "break"
            self.draft_peer = peer
            if self.recipient.get() != peer:
                self.to_address.set(peer)  # show exactly the address that is used
            self.body.configure(state="disabled")
            self.recipient.configure(state="disabled")
            self.recent.configure(state="disabled")
            self.sent_text = text.strip()
            self.submit("send", peer, text, *([copy["id"]] if repeat == "retry" else []))
        return "break"

    def repeat_of(self, peer, text):
        """Check every retained outgoing match, as the engine does. Acknowledging
        one ID cannot settle a different ID. The latest acknowledgment bounds
        only the warning for known failures. Unrecognized states also block a
        fresh send."""
        same = [m for m in self.messages if m["outgoing"] and m["peer"] == peer and m["text"] == text]
        if any(m["state"] == "queued" for m in same):
            return "wait", None
        acknowledged = max((i for i, m in enumerate(same) if m["state"] == "delivered"), default=-1)
        since = same[acknowledged + 1:]
        unsettled = [m for m in same if m["state"] not in ("delivered", "failed")]
        if len(unsettled) == 1 and retriable(unsettled[0]):
            return "retry", unsettled[0]
        return ("held" if unsettled else "failed" if since else None), None

    def retry_candidate(self):
        """The newest message from you in the open conversation that Retry same message? would send again under its
        own ID, or None."""
        peer = self.selected
        return next((m for m in reversed(self.messages) if m["outgoing"] and m["peer"] == peer
                     and self.repeat_of(peer, m["text"]) == ("retry", m)), None)

    def retry_saved(self):
        """Retry same message? for that message, reviewed in full without typing it again. It never touches a
        draft: with one in the message box it sends and asks nothing. Cancel is the default."""
        row = self.retry_candidate()
        if not self.can_submit() or row is None:
            return
        if self.body.get("1.0", "end-1c"):
            self.note("Clear the message box to retry a message from the conversation. Your draft was not changed "
                      "and nothing was sent.", True)
            self.body.focus_set()
            return
        peer, text = row["peer"], row["text"]
        self.note()  # a line from before, such as the one about a draft, is not about this question
        if not self.ask("review", "Retry same message?",
                        f"This message to this address is marked {shown_state('unconfirmed')} and may already have "
                        "arrived. You can ask the recipient first.\n\nRetry sends it again under its original ID "
                        "instead of making a new one. The recipient can still receive it twice.\n\nRecipient:\n"
                        f"{peer}\n\nMessage:\n{text}", parent=self.root, yes="Retry", no="Cancel"):
            self.note()
            self.retry_button.focus_set()
            return
        # The answer can come after a receipt, a stop or another draft. Only the same message goes, unchanged.
        if (not self.can_submit() or self.selected != peer or address(self.recipient.get()) != peer
                or self.body.get("1.0", "end-1c") or self.repeat_of(peer, text) != ("retry", row)):
            self.note("Send status changed while the question was open. Check the conversation before sending "
                      "again.", True)
            return
        for widget in (self.body, self.recipient, self.recent):
            widget.configure(state="disabled")
        self.submit("send", peer, text, row["id"], saved_retry=row)

    def newest_copy(self, peer, text):
        """The state of the newest message from you with exactly this text to this address, or None."""
        return next((m["state"] for m in reversed(self.messages)
                     if m["outgoing"] and m["peer"] == peer and m["text"] == text), None)

    def can_mail(self):
        # A connected, idle session with saved history, whose worker can see a page withdrawn without being asked.
        return (MODE == "private" and self.can_submit() and not self.history_error and bool(self.address)
                and getattr(self.backend, "grant", None) is not None)

    def open_mailbox(self, *, leaving=False):
        """Separate entry points for a new deposit and a fetch. Opening either requests nothing."""
        if self.mailbox or not self.can_mail():
            return
        box = self.mailbox = tk.Toplevel(self.root, bg=WHITE, padx=22, pady=16, highlightthickness=1,
                                         highlightbackground=INK, highlightcolor=INK)  # an edge on a white window
        box.title("Leave a message" if leaving else "Delayed messages")
        box.transient(self.root)
        box.resizable(False, False)
        box.protocol("WM_DELETE_WINDOW", self.close_mailbox)
        # As wide as 520 pixels are at ordinary text size, and never wider than the screen.
        wrap = max(360, min(int(self.root.winfo_fpixels("390p")), self.root.winfo_screenwidth() - 120))
        self.mail_title = label(box, "", 13, bold=True)
        self.mail_title.pack(fill="x")
        self.mail_text = label(box, "", wraplength=wrap)
        self.mail_text.pack(fill="x", pady=(6, 10))
        rows = tk.Frame(box, bg=WHITE)
        rows.pack(fill="x")
        rows.columnconfigure(1, weight=1)
        fields = []
        roles = ("Sender (this profile)", "Recipient") if leaving else ("Recipient (this profile)", "Approved sender")
        for n, caption in enumerate((*roles, "Propagation node")):
            label(rows, caption, 9, MUTED, True).grid(row=n, column=0, sticky="w", padx=(0, 10))
            fields.append(entry(rows, 32, mono=True))
            fields[n].configure(readonlybackground=BG)
            fields[n].grid(row=n, column=1, sticky="ew", pady=2)
        own, self.mail_sender, self.mail_node = fields
        own.configure(textvariable=self.own, state="readonly")  # the address shown in the main window, in full
        if leaving:
            label(box, "New delayed text", 9, MUTED, True).pack(fill="x", pady=(6, 0))
            editor = tk.Frame(box, bg=WHITE)
            editor.pack(fill="both", expand=True)
            scroll = tk.Scrollbar(editor, orient="vertical")
            self.deposit_body = tk.Text(editor, font=(UI, 10), height=3, width=16, wrap="word",
                                        bg=BG, fg=INK, padx=6, pady=4, yscrollcommand=scroll.set)
            scroll.configure(command=self.deposit_body.yview)
            scroll.pack(side="right", fill="y")
            self.deposit_body.pack(side="left", fill="both", expand=True)
            self.deposit_body.bind("<Tab>", lambda _e: (self.mail_go.focus_set(), "break")[1])
        self.mail_remove = tk.BooleanVar(master=box)
        self.mail_check = tk.Checkbutton(box, text="Also ask the node to remove the copies saved from this page",
                                         variable=self.mail_remove, command=self.mail_actions, font=(UI, 10),
                                         bg=WHITE, fg=INK, anchor="w", activebackground=WHITE)
        self.mail_check.pack(fill="x", pady=(8, 0))
        self.mail_effect = label(box, "", 9, MUTED, wraplength=wrap)
        self.mail_effect.pack(fill="x", pady=(2, 12))
        row = tk.Frame(box, bg=WHITE)
        row.pack(fill="x")
        # Tab goes from the addresses and the choice to the step forward, then Back, then the way out.
        self.mail_go = button(row, "", self.mail_next)
        self.mail_back = button(row, "Back", self.mail_form, light=True)
        self.mail_end = button(row, "Cancel", self.close_mailbox, light=True)
        self.mail_end.pack(side="left")
        box.bind("<Escape>", lambda _e: self.close_mailbox())
        if not leaving:  # Enter in the deposit editor adds a line. A deposit requires a deliberate button press.
            box.bind("<Return>", self.mail_press)
            box.bind("<KP_Enter>", self.mail_press)
        box.bind("<Map>", self.hold, add="+")
        box.bind("<FocusOut>", self.mail_focus_out, add="+")
        self.mail_form()
        box.update_idletasks()
        self.mail_place(self.root.winfo_rootx() + 40, self.root.winfo_rooty() + 40)
        self.mail_sender.focus_force()  # opened by a press in this window, and a page needs the keyboard here
        self.hold()
        self.update_actions()

    def mail_place(self, x, y):
        box = self.mailbox
        box.geometry(f"+{max(0, min(x, box.winfo_screenwidth() - box.winfo_reqwidth()))}"
                     f"+{max(0, min(y, box.winfo_screenheight() - box.winfo_reqheight()))}")

    def mail_press(self, event):
        # Enter presses the button the keyboard is on. In the form it goes on to the review, which requests nothing.
        if event.widget in (self.mail_go, self.mail_back, self.mail_end):
            event.widget.invoke()
        elif self.mail_stage == "form":
            self.mail_next()
        return "break"

    def mail_show(self, stage, text="", error=False):
        """One window from the form to the result, so the three addresses stay in view throughout."""
        self.mail_stage = stage
        if stage != "form":
            self.mail_problem = ""
        if self.deposit_body is not None:
            self.deposit_show(stage, text, error)
            return
        title, said = {"form": ("Delayed messages", MAIL_INTRO),
                       "review": ("Approve one page" if self.mail_chain is None else "Approve the next page",
                                  MAIL_REVIEW),
                       "checking": ("Checking this page…", text),
                       "result": ("Result of this check", text)}[stage]
        self.mail_title.configure(text=title)
        self.mail_text.configure(text=said, fg=ERROR if error else INK)
        for field in (self.mail_sender, self.mail_node):
            field.configure(state="normal" if stage == "form" else "readonly")
        if stage in ("form", "review"):
            self.mail_remove.set(False)  # every page starts with the copies kept
        self.mail_go.pack_forget()
        self.mail_back.pack_forget()
        if stage in ("form", "review") or (stage == "result" and self.mail_more):
            self.mail_go.pack(side="right")
        if stage == "review":
            self.mail_back.pack(side="right", padx=(0, 10))
        self.mail_end.configure(text="Close" if stage == "result" else "Cancel")
        self.mail_actions()
        # The review opens on the way out, so approving a page takes a deliberate step.
        (self.mail_sender if stage == "form" else self.mail_end).focus_set()
        box = self.mailbox
        box.update_idletasks()
        if (box.winfo_x() + box.winfo_reqwidth() > box.winfo_screenwidth()
                or box.winfo_y() + box.winfo_reqheight() > box.winfo_screenheight()):
            self.mail_place(box.winfo_x(), box.winfo_y())  # a longer text must not push the buttons off the screen

    def mail_actions(self):
        """What the mailbox window offers now. A page can be approved only while messaging is connected and idle,
        and removal only by a tick made for that page."""
        if not self.mailbox:
            return
        if self.grant and not self.connected:
            self.revoke("The interface went offline.")  # a status that was asked before the page was approved
            return
        if self.deposit_body is not None:
            ready = self.can_mail() and (self.mail_stage == "form" or self.mail_remove.get())
            self.mail_go.configure(state="normal" if ready and self.mail_stage in ("form", "review") else "disabled")
            return
        stage, ready = self.mail_stage, self.can_mail()
        chosen, chain = bool(self.mail_remove.get()), self.mail_chain
        go, state, effect, error = "Review", "normal", self.mail_problem, True
        if stage == "review":
            go = "Check this page, request removal" if chosen else "Check this page, no removal"
            effect, error = MAIL_REMOVE if chosen else MAIL_KEEP, False
            if chain is False:  # the engine continues a list only with the choice it began with
                effect += " Removal cannot be added to a continued check. To request it, go back and start a new one."
            elif chain and not chosen:
                go, state, effect = "Check this page, request removal", "disabled", ("This page continues a check you approved with removal. Tick the box "
                                             "to approve removal for this page too. To keep these copies, go "
                                             "back and start a new check.")
        elif stage == "result":
            go, effect, error = "Review next page", MAIL_MORE if self.mail_more else "", False
        elif stage == "checking":
            effect = ""
        if (stage == "review" or (stage == "result" and self.mail_more)) and not ready:
            state, effect, error = "disabled", MAIL_WAIT, True
        elif stage == "review" and state == "normal" and self.mail_problem:
            effect, error = self.mail_problem, True
        self.mail_go.configure(text=go, state=state)
        self.mail_check.configure(state="normal" if stage == "review" and chain is not False else "disabled")
        self.mail_effect.configure(text=effect, fg=ERROR if error else MUTED)

    def mail_form(self):
        """The two addresses can be edited again. An offer of a next page is dropped with the scope it was for."""
        self.mail_scope, self.mail_chain, self.mail_more, self.mail_problem = None, None, False, ""
        self.deposit_marker = None
        self.mail_show("form")

    def mail_next(self):
        if self.deposit_body is not None:
            self.deposit_next()
            return
        if self.mail_stage == "form":
            sender, node = (address(field.get()) for field in (self.mail_sender, self.mail_node))
            wrong = (self.mail_sender if not sender or sender == self.address else
                     self.mail_node if not node or node in (sender, self.address) else None)
            if wrong:
                self.mail_problem = ("Enter two different 32-digit hexadecimal LXMF addresses: the sender's "
                                     "delivery address and the node's propagation address. Neither is your own.")
                self.mail_actions()
                wrong.focus_set()
                return
            for field, value in ((self.mail_sender, sender), (self.mail_node, node)):
                field.delete(0, "end")
                field.insert(0, value)  # show exactly the addresses that are used
            self.mail_scope, self.mail_problem = (self.address, sender, node), ""
            self.mail_show("review")
        elif self.mail_stage == "review":
            self.mail_approve()
        elif self.mail_stage == "result" and self.mail_more:
            self.mail_more = False  # the offer is used: the same scope is reviewed and approved again
            self.mail_show("review")

    def deposit_show(self, stage, text, error):
        """Keep the exact sender, peer, node and new draft visible while reviewing a single action."""
        form, review = stage == "form", stage == "review"
        prior = self.deposit_marker is not None
        if form:
            title = "Leave a test message"
            text = ("Use only an agreed private node. Enter both LXMF addresses to check for an earlier attempt. "
                    "Use synthetic text. Closing discards this draft.")
        elif review:
            title = "Earlier attempt" if prior else "Review delayed message"
            text = DEPOSIT_PRIOR if prior else DEPOSIT_REVIEW
        else:
            title = "Working…" if stage == "checking" else "Mailbox result"
        self.mail_title.configure(text=title)
        self.mail_text.configure(text=text, fg=ERROR if error else INK)
        for field in (self.mail_sender, self.mail_node):
            field.configure(state="normal" if form else "readonly")
        self.deposit_body.configure(state="normal" if form else "disabled")
        self.mail_go.pack_forget()
        self.mail_back.pack_forget()
        self.mail_remove.set(False)
        self.mail_effect.configure(text="", fg=ERROR)
        self.mail_check.configure(state="normal" if review else "disabled",
                                  wraplength=self.mail_text["wraplength"], justify="left",
                                  text=("I checked the earlier attempt with the recipient and accept the duplicate risk."
                                        if prior else "The recipient agreed to this private node. I verified both addresses."))
        if form or review:
            self.mail_go.configure(text="Review" if form else "Clear warning" if prior else "Submit once")
            self.mail_go.pack(side="right")
        if review:
            self.mail_back.pack(side="right", padx=(0, 10))
            self.deposit_body.yview_moveto(0)
        self.mail_end.configure(text="Cancel operation" if stage == "checking" else "Close")
        self.mail_actions()
        (self.mail_sender if form else self.mail_end).focus_set()
        self.mailbox.update_idletasks()
        self.mail_place(self.mailbox.winfo_x(), self.mailbox.winfo_y())

    def deposit_next(self):
        if (self.grant or not self.can_mail() or self.mail_stage not in ("form", "review")
                or not self.in_front()):
            return
        peer, node = (address(field.get()) for field in (self.mail_sender, self.mail_node))
        if not peer or not node or len({self.address, peer, node}) != 3:
            self.mail_effect.configure(text="Enter distinct 32-digit recipient and propagation addresses.")
            return
        body = self.deposit_body.get("1.0", "end-1c")
        try:
            valid = "\x00" not in body and len(body.encode("utf8")) <= 2048
        except UnicodeError:
            valid = False
        if not valid:
            self.mail_effect.configure(text="Use at most 2048 bytes of valid UTF-8 text.")
            return
        scope = (self.address, peer, node, body)
        if self.mail_stage == "form":
            for field, value in ((self.mail_sender, peer), (self.mail_node, node)):
                field.delete(0, "end")
                field.insert(0, value)
            self.mail_scope = scope
            action = "inspect"
            notice = "Checking this profile for an earlier attempt. Nothing is sent."
        else:
            if not self.mail_remove.get() or scope != self.mail_scope:
                self.mail_effect.configure(text="Check the addresses and text again before approving.")
                return
            action = "resolve" if self.deposit_marker else "leave"
            notice = ("Clearing the earlier local warning. Nothing is sent." if action == "resolve" else
                      "Preparing and submitting once. Stay here. Cancellation cannot recall a transfer already started.")
        self.tokens += 1
        until = mail_clock() + DEPOSIT_GRANT
        self.grant = dict(token=self.tokens, backend=self.backend, until=until, action=action)
        self.backend.grant.value = self.tokens
        self.pending = "deposit"
        self.mail_show("checking", notice)
        self.update_actions()
        self.mail_watch()
        if not self.grant:
            self.pending = None
            self.update_actions()
            return
        try:
            self.backend.call("deposit", action, self.address, peer, node, body if action == "leave" else "",
                              self.deposit_marker or "", self.tokens, until)
        except queue.Full:
            self.pending = None
            self.revoke("The request could not start.")
            self.update_actions()

    def deposit_answer(self, data):
        if self.pending != "deposit":
            return
        self.mail_watch()
        grant, self.grant = self.grant, None
        self.pending = None
        self.update_actions()
        if not grant or grant["backend"] is not self.backend or self.deposit_body is None:
            return
        self.backend.grant.value = 0
        if grant["action"] == "inspect":
            marker = data.get("marker", False)
            if data.get("status") != "review" or (marker is not None and
                    (not isinstance(marker, str) or not re.fullmatch("[0-9a-f]{64}", marker))):
                self.mail_show("result", "Cannot check earlier attempts. Nothing submitted. Check profile access.", True)
            elif marker is None and not self.mail_scope[3].strip():
                self.mail_form()
                self.mail_effect.configure(text="No pending attempt here. Enter a new message for review.")
                self.deposit_body.focus_set()
            else:
                self.deposit_marker = marker
                self.mail_show("review")
        elif grant["action"] == "resolve":
            cleared = data.get("status") == "resolved"
            self.mail_show("result", ("Local warning cleared. Nothing submitted." if cleared else
                                      "Could not confirm the warning was cleared. Check again. Nothing submitted."),
                           not cleared)
        else:
            self.mail_show("result", *deposit_summary(data))

    def in_front(self):
        """The keyboard is in the mailbox window: in no other window of Messenger and in no other program."""
        try:
            owner = self.mailbox.focus_displayof()
        except (KeyError, tk.TclError):  # Tk can name a focus window it cannot map back to a widget
            return False
        while owner is not None and owner is not self.mailbox:
            owner = getattr(owner, "master", None)
        return owner is not None

    def mail_focus_out(self, event):
        # Latch the toplevel's loss immediately, even if focus returns before the next idle callback.
        # A child can lose focus to another control in this very dialog.
        if self.grant and event.widget is self.mailbox:
            self.revoke("The mailbox window was no longer in front.")
        elif self.grant:
            self.root.after_idle(self.mail_watch)

    def mail_watch(self):
        # An approved page lasts while its window keeps the keyboard, and no longer than its time.
        if self.grant and mail_clock() >= self.grant["until"]:
            self.revoke("The time limit passed without an answer.")
        elif self.grant and not self.in_front():
            self.revoke("The mailbox window was no longer in front.")

    def mail_approve(self):
        """The explicit approval of one page: this recipient, sender and node, with removal only if ticked for
        this page. It is used once, by the session that is connected now."""
        if not self.mailbox:  # no window, as in every Direct build: nothing is counted, granted or requested
            return
        own, sender, node = self.mail_scope
        cleanup, more = bool(self.mail_remove.get()), self.mail_chain is not None
        if self.grant or not self.can_mail() or own != self.address or (more and cleanup is not self.mail_chain):
            self.mail_actions()
            return
        if not self.in_front():  # a page belongs to the window that holds the keyboard: say why nothing happened
            self.mail_problem = MAIL_FRONT
            self.mail_actions()
            return
        self.tokens += 1
        until = mail_clock() + MAIL_GRANT
        self.grant = dict(token=self.tokens, backend=self.backend, until=until, cleanup=cleanup)
        self.backend.grant.value = self.tokens
        self.pending = "mailbox"  # the worker does one thing at a time, so Send and Announce wait for the answer
        self.mail_show("checking", MAIL_CHECKING + (
            " A removal request that was already sent cannot be recalled." if cleanup else ""))
        self.update_actions()
        try:
            self.backend.call("mailbox", own, sender, node, cleanup, more, self.tokens, until)
        except queue.Full:
            self.pending = None
            self.revoke("The check could not be started.")
            self.update_actions()

    def revoke(self, why):
        """Withdraw the approved page for good. The worker reads the changed number by itself, also while it waits
        for the node, so this never depends on its answer. What it had already sent cannot be recalled."""
        grant, self.grant = self.grant, None
        if not grant:
            return
        shared = getattr(grant["backend"], "grant", None)
        if shared is not None:
            shared.value = 0
        self.mail_more, self.mail_chain = False, None
        if self.mailbox:
            if "action" in grant:
                self.mail_show("result", why + " " + self.deposit_interrupted(grant["action"]), True)
            else:
                self.mail_show("result", f"{why} {MAIL_ENDED}{MAIL_UNKNOWN if grant['cleanup'] else ''}", True)

    @staticmethod
    def deposit_interrupted(action):
        if action == "inspect":
            return "Nothing was submitted."
        if action == "resolve":
            return "Check whether the local warning was cleared. Nothing submitted."
        return DEPOSIT_UNKNOWN

    def mail_answer(self, data):
        """The worker is free again. Only the answer to a page that still stands is shown. One that was cancelled,
        left, timed out or approved in an earlier session changes nothing else."""
        self.mail_watch()  # the reply may have waited in the queue past focus loss or expiry
        grant, self.grant = self.grant, None
        if self.pending == "mailbox":
            self.pending = None
        self.next_status = 0  # the conversation shows what was saved without waiting for the next check
        self.update_actions()
        if not grant or grant["backend"] is not self.backend or not self.mailbox:
            return
        self.backend.grant.value = 0  # used
        valid = valid_mail_result(data, grant["cleanup"])
        self.mail_more = valid and data["more"]
        self.mail_chain = grant["cleanup"] if self.mail_more else None
        self.mail_show("result", mail_summary(data, grant["cleanup"]), not valid or not data["ok"])

    def close_mailbox(self):
        """Cancel, Close, Escape or the window's own close button. A page being checked is withdrawn first, and
        the window stays to say what that leaves unknown."""
        if self.grant:
            self.revoke("You cancelled the operation." if self.deposit_body is not None else "You cancelled the check.")
        elif self.mailbox:
            target = self.leave_button if self.deposit_body is not None else self.mail_button
            self.end_mailbox()
            self.focus(target if self.can_mail() else self.body)

    def end_mailbox(self):
        """Close the mailbox window. Whatever it had approved is over, and so is an offer of a next page."""
        box, self.mailbox = self.mailbox, None
        self.revoke("")
        self.deposit_body, self.deposit_marker = None, None
        self.mail_stage, self.mail_scope, self.mail_chain, self.mail_more = "", None, None, False
        if box:
            box.grab_release()
            box.destroy()
            self.update_actions()

    def can_list(self):
        # A session of this window that is not ending. The list is read from its status and from nowhere else.
        return self.backend is not None and bool(self.address) and not self.stopping

    def open_peers(self):
        """The Recently heard list and the one route request, apart from Recent addresses and from Send. Opening
        it draws what the last status check said and asks the engine for nothing: no scan, announce, lookup or
        send. The window does not take the keyboard from the main one, where an address can still be typed."""
        if self.peers or not self.can_list():
            return
        box = self.peers = tk.Toplevel(self.root, bg=WHITE, padx=18, pady=14, highlightthickness=1,
                                       highlightbackground=INK, highlightcolor=INK)
        box.title("Peers and routes")
        box.transient(self.root)
        box.protocol("WM_DELETE_WINDOW", self.close_peers)
        wrap = max(360, min(int(self.root.winfo_fpixels("450p")), self.root.winfo_screenwidth() - 120))
        # Made from top to bottom, which is the order Tab follows.
        title = label(box, "Recently heard", 11, bold=True)
        about = label(box, PEERS_ABOUT, 9, MUTED, wraplength=wrap)
        switch = tk.Frame(box, bg=WHITE)
        self.listen_button = button(switch, "", self.toggle_listening, light=True)
        self.peer_summary = label(switch, "", 9, wraplength=max(1, wrap - 190))
        pane = tk.Frame(box, bg=WHITE)
        across, down = tk.Scrollbar(pane, orient="horizontal"), tk.Scrollbar(pane, orient="vertical")
        # Every row starts with its complete address. What follows it can be wider than the window, and scrolls.
        self.peer_list = tk.Listbox(pane, width=72, height=4, font=(MONO, 10), bg=WHITE, fg=INK,
                                    selectbackground=PALE, selectforeground=ACCENT, relief="flat",
                                    highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT,
                                    activestyle="none", exportselection=False,
                                    xscrollcommand=across.set, yscrollcommand=down.set)
        across.configure(command=self.peer_list.xview)
        down.configure(command=self.peer_list.yview)
        digit = int(box.tk.call("font", "measure", self.peer_list["font"], "0"))
        self.peer_list.configure(width=max(34, min(72, wrap // max(1, digit))))  # an address at the least
        rows = tk.Frame(box, bg=WHITE)
        self.relist_button = button(rows, "Refresh list", self.refresh_peers, light=True)
        self.pick_button = button(rows, "Use as recipient", self.use_peer, light=True)
        heading = label(box, "Route to the recipient", 11, bold=True)
        limits = label(box, ROUTE_ABOUT, 9, MUTED, wraplength=wrap)
        self.route_to = label(box, "", 10)
        self.route_to.configure(font=(MONO, 10))
        self.route_said = label(box, "", 9, wraplength=wrap)
        routes = tk.Frame(box, bg=WHITE)
        self.route_button = button(routes, "Request route…", partial(self.ask_route, False), light=True)
        self.refresh_button = button(routes, "Refresh route…", partial(self.ask_route, True), light=True)
        done = button(routes, "Close", self.close_peers, light=True)
        self.peer_said = label(box, "", 9, ERROR, wraplength=wrap)
        for control in (self.listen_button, self.relist_button, self.pick_button, self.route_button,
                        self.refresh_button, done):
            control.configure(pady=5)  # lower than in the main window: six of them share a small screen
        title.pack(fill="x")
        about.pack(fill="x", pady=(2, 6))
        switch.pack(fill="x")
        self.listen_button.pack(side="left")
        self.peer_summary.pack(side="left", fill="x", expand=True, padx=(10, 0))
        # Packed from the bottom up, so a short screen takes its room from the list and never from a button.
        self.peer_said.pack(side="bottom", fill="x", pady=(6, 0))
        routes.pack(side="bottom", fill="x", pady=(6, 0))
        self.route_button.pack(side="left")
        self.refresh_button.pack(side="left", padx=(8, 0))
        done.pack(side="right")
        self.route_said.pack(side="bottom", fill="x", pady=(4, 0))
        self.route_to.pack(side="bottom", fill="x")
        limits.pack(side="bottom", fill="x", pady=(2, 4))
        heading.pack(side="bottom", fill="x", pady=(8, 0))
        rows.pack(side="bottom", fill="x", pady=(6, 0))
        self.relist_button.pack(side="left")
        self.pick_button.pack(side="left", padx=(8, 0))
        pane.pack(fill="both", expand=True, pady=(6, 0))
        across.pack(side="bottom", fill="x")
        down.pack(side="right", fill="y")
        self.peer_list.pack(side="left", fill="both", expand=True)
        self.peer_list.bind("<<ListboxSelect>>", lambda _e: self.show_peers())
        box.bind("<Escape>", lambda _e: self.close_peers())
        self.peer_note = ""
        self.list_peers()
        box.update_idletasks()
        # On a screen smaller than all of it, the window ends at the screen and the list above scrolls.
        need = box.winfo_reqwidth(), box.winfo_reqheight()
        wide, high = min(need[0], box.winfo_screenwidth() - 20), min(need[1], box.winfo_screenheight() - 60)
        box.geometry(("" if (wide, high) == need else f"{wide}x{high}")
                     + f"+{max(0, min(self.root.winfo_rootx() + 30, box.winfo_screenwidth() - wide))}"
                     f"+{max(0, min(self.root.winfo_rooty() + 30, box.winfo_screenheight() - high - 30))}")
        self.listen_button.focus_set()
        self.update_actions()

    def close_peers(self):
        """Close, Escape or the window's own button. The rows drawn there are dropped. Whether the engine listens
        is not changed: only Stop listening, or the end of the session, ends that."""
        box, self.peers = self.peers, None
        self.peer_rows, self.peer_owner, self.peer_note = [], None, ""
        if box:
            box.destroy()
            self.update_actions()
            self.focus(self.peers_button if self.can_list() else self.body)

    def end_peers(self):
        """The session ended or is ending. Nothing drawn or learned from it is offered again, and an answer that
        is still to come from its worker changes nothing."""
        self.listening, self.heard, self.heard_for, self.lookup, self.asked = False, None, 0, None, None
        self.close_peers()

    def read_peers(self, data):
        """What this worker's snapshot says of listening, the heard addresses and the route request. Rows that are
        drawn stay as drawn while the engine still lists. Once it says listening is off, or its list cannot be
        read, or they came from another worker, they are taken down: nothing vouches for them any more."""
        self.listening = type(data) is dict and data.get("discovery_enabled") is True
        self.heard = heard_peers(data, self.address)
        kept = data.get("discovery_ttl_seconds") if type(data) is dict else None
        self.heard_for = kept if whole(kept) else 0
        self.lookup = peer_lookup(data)
        if self.peers and self.peer_rows and (self.heard is None or self.peer_owner is not self.backend):
            self.list_peers()

    def list_peers(self):
        """Draw the rows the last snapshot holds: on opening, on Refresh list and when listening is switched. An
        arrival in between never moves another address under a selection. This reads what is already here."""
        self.peer_rows, self.peer_owner = list(self.heard or ()), self.backend
        self.peer_list.delete(0, "end")
        for row in self.peer_rows:
            self.peer_list.insert("end", peer_words(row))
        self.peer_list.selection_clear(0, "end")
        self.show_peers()

    def refresh_peers(self):
        self.peer_note = ""
        self.list_peers()

    def chosen_peer(self):
        """The address of the selected row as it was drawn, while the worker that listed it still does."""
        keys = self.peer_list.curselection() if self.peers else ()
        if len(keys) != 1 or not 0 <= keys[0] < len(self.peer_rows) or self.peer_owner is not self.backend:
            return None
        peer = self.peer_rows[keys[0]]["address"]
        return peer if not self.stopping and any(p["address"] == peer for p in self.heard or ()) else None

    def peer_say(self, text):
        self.peer_note = text
        self.show_peers()

    def show_peers(self):
        """What the peers window says and offers now. It follows every status. The rows do not."""
        if not self.peers:
            return
        idle, peer = self.can_submit(), address(self.to_address.get())
        self.listen_button.configure(text="Stop listening" if self.listening else "Start listening",
                                     state="normal" if idle else "disabled")
        if not self.listening:
            summary = "Listening is off, as at every start. Nothing is listed."
        elif self.heard is None:
            summary = ("Listening is on, but Messenger could not read the list. Choose Refresh list, or type the "
                       "address in the main window.")
        else:
            summary = (f"Listening is on. Nothing is sent. Heard up to now: {len(self.heard)} of at most 32"
                       + (f", each dropped {span(self.heard_for)} after it was last heard." if self.heard_for
                          else "."))
            if sorted(p["address"] for p in self.heard) != sorted(p["address"] for p in self.peer_rows):
                summary += " The list below is older: choose Refresh list."
        self.peer_summary.configure(text=summary)
        self.relist_button.configure(state="normal" if self.can_list() else "disabled")
        self.pick_button.configure(state="normal" if self.chosen_peer() and self.pending != "send" else "disabled")
        self.route_to.configure(text=peer or "No complete recipient address in the main window.")
        ready = self.can_route(peer)
        why = ("" if ready or not peer else "This is your own address." if peer == self.address else PEER_BUSY)
        self.route_said.configure(text=" ".join(filter(None, (lookup_words(self.lookup, peer), why))))
        for control in (self.route_button, self.refresh_button):
            control.configure(state="normal" if ready else "disabled")
        self.peer_said.configure(text="Waiting for Messenger's answer…" if self.pending in PEER_OPS
                                 else self.peer_note, fg=MUTED if self.pending in PEER_OPS else ERROR)

    def use_peer(self):
        """Use as recipient: the selected row's address goes into the recipient field of the main window, and
        nothing else happens. No route is requested, nothing is announced and no text is sent. A draft in the
        message box is asked about first, and stays as it is whatever the answer."""
        peer = self.chosen_peer()
        if not peer or self.pending == "send":
            self.peer_say("A message is being sent. Wait for its answer." if peer else PEER_GONE)
            return
        owner, text = self.backend, self.body.get("1.0", "end-1c")
        if peer != address(self.to_address.get()) and text.strip():
            was = self.draft_peer or address(self.to_address.get())
            agreed = self.ask("askyesno", "Recipient changed",
                              (f"The draft in the message box was written for\n{was}\n\n" if was else
                               "The message box holds a draft.\n\n")
                              + f"Change the recipient to\n{peer}?\n\nNothing is sent now."
                              + (" Send asks again before this text goes to another address." if was else ""),
                              parent=self.peers, icon="warning", default="no")
            if not agreed:
                self.peer_say("The recipient and the draft are unchanged.")
                return
            # Tk keeps delivering events while the question is open.
            if (self.backend is not owner or self.chosen_peer() != peer or self.pending == "send"
                    or self.body.get("1.0", "end-1c") != text):
                self.peer_say(PEER_CHANGED)
                return
        self.to_address.set(peer)
        self.peer_say("")

    def can_route(self, peer):
        """One complete address that is not this profile's own, and a connected, idle session of this window:
        its last status reported a usable interface and nothing else is with its worker."""
        return bool(peer) and peer != self.address and self.can_submit()

    def toggle_listening(self):
        """Start or stop the engine's list of what it hears. Either way it sends, requests and saves nothing."""
        if self.peers and self.can_submit():
            self.ask_engine("set_discovery", not self.listening)

    def ask_route(self, refresh):
        """Request route or Refresh route for the recipient shown, after one question that names the complete
        address. The answer counts only for that address, this worker and a session that is still connected and
        idle. One request at the most, with no text, announce, retry or new message ID."""
        peer = address(self.to_address.get())
        if not self.peers or not self.can_route(peer):
            return
        owner, name = self.backend, "Refresh route" if refresh else "Request route"
        if not self.ask("review", name, route_question(peer, refresh), parent=self.peers, yes=name, no="Cancel"):
            self.peer_say("Nothing was requested.")
            return
        # Tk keeps delivering events while the question is open.
        if (not self.peers or self.backend is not owner or address(self.to_address.get()) != peer
                or not self.can_route(peer)):
            self.peer_say(PEER_CHANGED)
            return
        self.ask_engine("request_peer_path", peer, refresh)

    def ask_engine(self, op, *args):
        # The worker does one thing at a time, so Send, Announce and a second press wait for this answer.
        self.asked, self.pending, self.peer_note = (op, self.backend), op, ""
        self.update_actions()
        try:
            self.backend.call(op, *args)
        except queue.Full:
            self.asked, self.pending = None, None
            self.update_actions()
            self.peer_say("The request could not start. Nothing was asked.")

    def peer_answer(self, op, data):
        """The worker answered a listening switch or a route request. Only a complete snapshot from the worker
        that was asked is taken over. Anything else changes one line in the peers window and nothing more: not
        the connection status, the draft, the bottom line or a notice about Send."""
        asked = self.asked == (op, self.backend)  # an answer nobody here waits for leaves the one that is awaited
        if asked:
            self.asked, self.pending = None, None
        self.next_status = 0  # what the engine holds now is read again without waiting
        if not asked or type(data) is not dict:
            self.update_actions()
            return
        if (data.get("ok") is True and data.get("address") == self.address and type(data.get("messages")) is list
                and type(data.get("connected")) is bool and type(data.get("discovery_enabled")) is bool
                and (heard_peers(data, self.address) is not None or not data["discovery_enabled"])
                and peer_lookup(data) is not False):
            self.snapshot(data)
            if op == "set_discovery" and self.peers:
                self.list_peers()
        elif data.get("ok") is True:
            self.update_actions()
            self.peer_say(PEER_PARTIAL)
        else:
            error = data.get("error")
            self.update_actions()
            # The engine's own words say what it did. A refusal after a dropped route says so itself.
            self.peer_say(("Listening was not confirmed. " if op == "set_discovery" else "No route result. ")
                          + (error if isinstance(error, str) else ""))

    def snapshot(self, data):
        # A send warning carries a pre-dispatch snapshot, not current connectivity.
        connected = data.get("connected") if not data.get("warning") else None
        self.connected = connected is True
        self.read_peers(data)
        self.update_actions()
        status = ("Interface online" if self.connected else
                  "Waiting for interface" if connected is False else "Interface status unknown")
        stamp = data.get("destination_stamp") if self.announced else None
        if stamp == "pending":
            now = time.monotonic()
            if self.stamp_wait is None:
                self.stamp_wait = now
            minutes, seconds = divmod(int(now - self.stamp_wait), 60)
            status += f"  ·  Local stamp pending {minutes}:{seconds:02d}"
        else:
            self.stamp_wait = None
            if stamp == "ready":
                status += "  ·  Local stamp ready"
        self.status.configure(text=status)
        self.held = count(data, "pending_verification")
        self.show_verification(verification_notice(self.held, count(data, "expired_unverified")))
        if (self.route and data.get("path_peer") == self.route["peer"] and isinstance(data.get("path_state"), str)
                and ("path_until_monotonic" not in data
                     or data["path_until_monotonic"] == self.route["until"] > time.monotonic())):
            self.route["state"] = data["path_state"]  # never begun, moved to another address or prolonged here
        else:
            self.route = None  # the engine no longer names this route, so nothing here vouches for it
        if not data.get("warning"):
            # An answer that succeeded comes from saved history.
            self.unsaved, self.outdated, self.unsure, self.unsaved_by = set(), set(), set(), None
            self.take(data["messages"])
            self.durable = {m["id"]: facts(m) for m in self.messages}
        # A send whose own refresh failed vouches for none of its rows being saved. It names history the engine
        # could not save, as a failed check does, and rows of history that is blocked are not shown, as then.
        elif data.get("history") == "unsaved":
            self.held_in_memory(data)
        elif data.get("history") != "unverified":  # an older engine, or a reason other than storage: not known
            self.unsure, self.unsaved, self.outdated = self.doubted(data["messages"]), set(), set()
            self.take(data["messages"])

    def held_in_memory(self, data):
        """A failed check whose history is only unsaved can carry the rows the engine holds in memory. Show them if
        they are this session's. The engine's readback of this answer, when it has one, marks each row. Otherwise
        a failed save says nothing of which row it lost: one new or changed since saved history is Save not
        confirmed, as is one marked before, and any other keeps no mark. Anything else keeps the view."""
        rows = memory_rows(data, self.address)
        # The ID of a previously unsaved arrival also binds its peer, body and retry timestamp.
        known = {m["id"]: facts(m) for m in self.messages}
        known.update(self.durable)
        if rows is None or any(m["id"] in known and known[m["id"]][:-1] != facts(m)[:-1] for m in rows):
            # Retain the last view without claiming a later save attempt had the same outcome.
            if self.unsaved or self.outdated:
                self.unsettle_marks()
                self.view()
            return
        evidence, doubted = row_evidence(data, rows), self.doubted(rows)
        marks = {m["id"]: STORAGE[evidence[m["id"]]] if m["id"] in evidence
                 else "unsure" if m["id"] in doubted else None for m in rows}
        self.unsaved, self.outdated, self.unsure = ({key for key, kind in marks.items() if kind == mark}
                                                    for mark in ("unsaved", "outdated", "unsure"))
        self.unsaved_by = self.backend
        self.take(rows)

    def doubted(self, rows):
        """The rows nothing vouches for when an answer brings no evidence of its own: new or changed since saved
        history, or marked by an earlier answer, whatever that one said. Missing, conflicting and invalid
        evidence all count as none, so they doubt the same rows."""
        marked = self.unsaved | self.outdated | self.unsure
        return {m["id"] for m in rows if m["id"] in marked or self.durable.get(m["id"]) != facts(m)}

    def unsettle_marks(self):
        self.unsure.update(self.unsaved, self.outdated)
        self.unsaved.clear()
        self.outdated.clear()

    def take(self, rows):
        existing = {m["id"] for m in self.messages}
        self.messages = visible(rows)
        # Retain only markers that still have a row in the bounded history.
        self.unseen.intersection_update(m["id"] for m in self.messages)
        self.unread.intersection_update(m["peer"] for m in self.messages)
        for m in self.messages:
            if not m["outgoing"] and m["id"] not in existing and m["peer"] != self.selected:
                self.unread.add(m["peer"])
        self.view()

    def select(self, event):
        keys = self.recent.curselection()
        if not keys or self.pending == "send":
            return
        peer = self.contacts[keys[0]]
        if peer != address(self.recipient.get()) and self.body.get("1.0", "end-1c").strip():
            # The recipient stays, and so does the route notice about it.
            self.say("Clear or send the current draft before switching conversations.", True)
            self.view()
            return
        self.to_address.set(peer)
        self.body.focus_set()

    def view(self):
        peer = address(self.to_address.get()) or ""
        left = self.shown or ("", "")
        if left[0] != self.address:
            self.unseen = set()  # another address can report the very same ids
        elif left[1] != peer and any(m["peer"] == left[1] and m["id"] in self.unseen and not m["outgoing"]
                                    for m in self.messages):
            self.unread.add(left[1])  # left with incoming messages that were never in view
        self.show_guide()
        # Tk ignores even programmatic edits to a disabled Listbox. An earlier status poll can
        # still reorder peers during Send. Update the rows together with their address lookup.
        locked = str(self.recent["state"]) == "disabled"
        if locked:
            self.recent.configure(state="normal")
        if peer not in self.contacts:
            self.recent.selection_clear(0, "end")
        self.unread.discard(peer)
        self.selected = peer
        if bool(self.retry_candidate()) != bool(self.retry_button.winfo_manager()):
            if self.retry_button.winfo_manager():
                self.retry_button.pack_forget()
            else:
                self.retry_button.pack(side="right", padx=(10, 0), after=self.send_button)
        peers = list(dict.fromkeys(m["peer"] for m in reversed(self.messages)))
        labels = [("• " if p in self.unread else "  ") + p[:7] + "…" + p[-6:] for p in peers]
        if tuple(labels) != self.recent.get(0, "end"):
            self.recent.delete(0, "end")
            for s in labels:
                self.recent.insert("end", s)
        self.contacts = peers
        if peer in peers:
            index = peers.index(peer)
            self.recent.selection_clear(0, "end")
            self.recent.selection_set(index)
        if locked:
            self.recent.configure(state="disabled")
        rows = [m for m in self.messages if m["peer"] == peer]
        flags = [self.flag(m["id"]) for m in rows]
        view, shown = self.transcript, (self.address, peer)
        # Only the same conversation of the same address keeps a reader's place and a selection. Another
        # address can report the very same rows, from the same history file.
        same = shown == self.shown
        if same and self.last_view == (peer, rows, flags):
            return
        follow, ended = not same or self.at_newest(), view.yview()[1] >= 1
        top, chosen = (self.spot("@0,0"), self.selection()) if same else (None, None)
        # Where a click or a drag in progress is anchored, and where the arrow keys move from.
        marks = [(mark, self.spot(mark)) for mark in view.mark_names()
                 if mark == "insert" or mark.startswith("tk::anchor")]
        offset, known = (view.dlineinfo("@0,0") or (0, 0))[1], list(self.heads.values())
        self.last_view, self.shown, self.heads = (peer, rows, flags), shown, {}
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        if not rows:
            self.transcript.insert("end", "Select a conversation or paste an LXMF address.\n"
                                   "Ask the recipient to announce their address first." if not peer
                                   else "No recent messages for this address.", "empty")
        for msg, flag in zip(rows, flags):
            self.heads[int(view.index("end-1c").split(".")[0])] = msg["id"]
            sender = "You" if msg["outgoing"] else "Peer"
            state = shown_state(msg["state"]) + flag
            self.transcript.insert("end", f"{sender}    {when(msg['timestamp'])}    {state}\n",
                                   "me" if msg["outgoing"] else "peer")
            self.transcript.insert("end", msg["text"] + "\n", "text")
        self.transcript.configure(state="disabled")
        if same:
            self.unseen |= set(self.heads.values()) - set(known)
        ends = [self.find(spot) for spot in chosen[0]] if chosen else [None]
        if all(ends):
            view.tag_add("sel", *ends)
            # Copy never takes a message that came between the chosen ones, or a state that changed. The
            # selection stays only with the same text of the same messages.
            if self.selection() != chosen:
                view.tag_remove("sel", "1.0", "end")
        for mark, spot in marks:
            index = self.find(spot) if same else None
            if index and (mark == "insert" or not chosen or view.tag_ranges("sel")):
                view.mark_set(mark, index)
            elif mark != "insert":
                view.mark_unset(mark)  # a drag in progress starts again where the pointer is
        place = self.find(top) if same else None
        if place:  # the same message at the top, cut by the top edge as much as before
            view.yview(place)
            view.yview_scroll((view.dlineinfo(place) or (0, offset))[1] - offset, "pixels")
        # Whoever follows goes on to a new newest message and otherwise keeps the end in view. Nobody else is
        # moved. Tk has not measured the new lines yet, so the view cannot be asked here whether it is at its end.
        if follow and (not place or list(self.heads.values())[-1:] != known[-1:]):
            self.show_newest()
            return
        if follow and ended:
            view.see("end")
        self.following = follow
        self.offer_unseen()

    def focus(self, widget):
        # An open close question keeps the keyboard. Keep open then returns to this widget instead.
        if self.prompt:
            self.return_focus = widget
        else:
            widget.focus_set()

    def stopping_receive(self, op, data):
        # While closing, record outcomes only. Status replies must not re-enable any control.
        if port_gone(data):
            # The port was lost before this close. The engine has stopped, and no request after this one reached it.
            self.answer, self.pending, self.polling = data, None, False
            self.deadline = min(self.deadline, time.monotonic() + EXIT_WAIT)
        elif op == "status":
            self.polling = False
        elif op in ("send", "announce"):
            if op == "send" and data["ok"]:
                if not self.saved_retry:
                    self.body.configure(state="normal")
                    self.body.delete("1.0", "end")
                    self.body.configure(state="disabled")
                    self.draft_peer = ""
                    self.settle()
                self.late_warning = data.get("warning", "")
            elif op == "send":
                self.late_warning = (f"The retry was not sent: {data['error']}" if self.saved_retry else
                                     f"The last message was not sent: {data['error']} {KEPT}")
            self.saved_retry = None
            self.pending = None
        elif op in ("mailbox", "deposit") or op in PEER_OPS:
            self.pending = None  # a listening switch or route answer that comes now is shown nowhere
        elif op in ("shutdown", "exit") or (op == "start" and not data["ok"]):
            # A failed start has no history to save, but a custom interface may already be active.
            known = self.answer or {}
            if not (op == "exit" and (known.get("startup_failed") or known.get("lost"))):  # said why already
                self.answer = data if op != "start" else dict(startup_failed=True, untouched=untouched(data))
            if op == "start" and MODE == "direct" and self.session_custom:
                self.start_said = data["error"]
            self.deadline = min(self.deadline, time.monotonic() + EXIT_WAIT)

    def receive(self, op, data):
        if op != "exit" and not served(op):
            return  # an answer to something this build never asks for changes nothing
        if op in ("start", "exit"):
            self.start_by = 0
        if self.stopping:
            self.stopping_receive(op, data)
            return
        gone = port_gone(data)  # the worker lost the radio's port, stopped the engine and is ending
        if op == "exit" or gone:
            # Nobody asked the engine to stop. Its worker or jobs it forked can still hold the profile, so reap
            # them as a close does, without blocking Tk, before Setup or a restart. Never retry by itself.
            self.status.configure(text="Stopping…")
            self.show_verification("")  # held messages ended with the engine process
            self.held = 0
            self.connected = False
            if self.pending == "send":  # what happened to it is reported once the reap ends
                for widget in (self.body, self.recipient, self.recent):
                    widget.configure(state="normal")
            if gone:
                self.pending, self.polling = None, False  # nothing asked since the port was lost reached the engine
            self.keep_open()  # withdraw a close question so the new state is seen first
            if self.grant and "action" in self.grant:
                self.mail_lost = self.deposit_interrupted(self.grant["action"])
            elif self.grant:  # the page ended with the session. The explanation of the stop says so.
                self.mail_lost = ("A mailbox check was interrupted. Messages it had saved stay in your inbox." +
                                  (MAIL_UNKNOWN if self.grant["cleanup"] else ""))
            self.end_mailbox()
            self.end_peers()
            self.stopping, self.signals, self.late_warning = True, 0, ""
            if self.address and not self.reconnecting:
                # A worker that lost its pipe saves history and stops Reticulum by itself.
                self.answer, self.deadline = data, time.monotonic() + STOP_WAIT
                self.recover = True
            else:  # nothing had started, or a Reconnect never connected
                self.setup_error, self.answer = STARTUP_EXIT, dict(startup_failed=True)
                self.deadline = time.monotonic() + EXIT_WAIT
            self.update_actions()
            self.show_recovery()
            self.note((data["error"] if gone else "Messaging stopped unexpectedly.") +
                      " Waiting for its processes to end…", True)
            return
        if op == "deposit":
            self.deposit_answer(data)
            return
        if op == "mailbox":
            self.mail_answer(data)
            return
        if op in PEER_OPS:
            self.peer_answer(op, data)
            return
        if op == "start":
            if not data["ok"]:
                # The worker exits on failure. Poll it as we do on shutdown, keeping
                # Connect disabled until the failed process releases its profile.
                self.setup_error = data["error"]
                self.keep_open()  # as on an unexpected stop: a close question must not act on the ended start
                self.stopping, self.signals = True, 0
                self.answer = dict(startup_failed=True, untouched=untouched(data))
                self.deadline = time.monotonic() + EXIT_WAIT
                self.status.configure(text="Stopping…")
                self.note(self.setup_error, True)
                return
            previous, self.address = self.address, data["address"]
            self.route_began = ("", 0)  # a replacement worker has no earlier path request to suppress
            self.own.set(self.address)
            self.fit_caption()
            if self.reconnecting:
                # The same window, draft and recipient. The new engine has announced nothing, and it polls afresh.
                self.recover = self.reconnecting = self.radio = self.announced = False
                self.stamp_wait, self.next_status = None, 0
                if self.address == previous:
                    self.note("Messaging runs again with the connection you submitted. Nothing was sent or "
                              "announced.")
                else:
                    if self.address == self.foreign and not self.mixed_draft:
                        self.foreign = ""  # back under the address the kept text was written for
                    elif not self.foreign and self.body.get("1.0", "end-1c").strip():
                        self.foreign = previous  # never send it under an address it was not written for
                    self.unread.clear()  # the dots were about the other address's conversations
                    self.note(f"This profile now reports a different LXMF address than {previous}. Check the "
                              "address shown above before you write.", True)
                self.show_recovery()
            else:
                self.landing.pack_forget()
                self.inbox.pack(fill="both", expand=True)
                self.focus(self.recipient)
                self.note("Use Announce when you want others to discover this address.")
        if op in ("send", "announce"):
            self.pending = None
            retry, self.saved_retry = self.saved_retry, None
            if op == "send":
                self.body.configure(state="normal")
                self.recipient.configure(state="normal")
                self.recent.configure(state="normal")
                if data["ok"]:
                    if not retry:
                        self.body.delete("1.0", "end")
                        self.draft_peer = ""
                        self.settle()
                    self.show_newest()  # the sender is back where the new row appears. A rejected send moves nothing.
                self.focus(self.body)
            if op == "send" and data.get("warning"):
                self.note(data["warning"], True)
            else:
                self.note("Check the conversation for LXMF status." if op == "send"
                          else "Announcement requested. Ask the other person to announce too.")
            if op == "announce" and data["ok"]:
                self.announced = True
        if op == "status":
            self.polling = False
            risk = self.at_risk()
            # A failed check can mean the engine could not save history. Its warning stays until a check succeeds.
            warned = self.history_warning()
            self.history_error = "" if data["ok"] else data["error"]
            if data["ok"] and warned and self.hint["text"] == warned:
                self.note()
        if data["ok"]:
            self.snapshot(data)
        else:
            self.connected = False
            if op == "status":
                self.read_peers({})  # a check that failed says nothing of the list, so nothing of it is offered
            self.update_actions()
            self.status.configure(text="Interface status unknown")
            # A newer engine names the address it refused and what it knows of the route. An older one, or an
            # answer about any other address, is an ordinary error.
            peer, state = data.get("path_peer"), data.get("path_state")
            if (op == "send" and peer and peer == (retry["peer"] if retry else self.draft_peer)
                    and peer == address(self.to_address.get())
                    and isinstance(state, str) and (state == "known" or state in ROUTE_NOTICES)):
                now = time.monotonic()
                # The worker and Tk share the host's monotonic clock. Receipt time includes queue delays.
                if "path_until_monotonic" in data:
                    until = data["path_until_monotonic"]
                else:
                    if self.route_began[0] != peer or not 0 <= now - self.route_began[1] < ROUTE_REPEAT_SECONDS:
                        self.route_began = (peer, now)
                    until = self.route_began[1] + ROUTE_SECONDS
                self.note()  # the notice has its own line. A warning that history is not saved keeps this one.
                if type(until) in (int, float) and now < until <= now + ROUTE_SECONDS:
                    self.route = dict(peer=peer, state=state, until=until)
                    if retry:
                        self.route["retry_id"] = retry["id"]
                    self.show_guide()
                elif not self.history_error:  # a delayed or malformed refusal still leaves the draft unsent
                    self.note("Retry not sent. Check the conversation." if retry
                              else "Not sent. Your text is kept.", True)
            elif op == "status":
                self.held_in_memory(data)  # Send and Retry stay disabled whatever it shows
                # Not another error to read instead: the route notice keeps its line, less what status vouched for.
                self.say(self.history_warning(), True)
                self.show_guide()
            else:
                if op == "send" and not retry:
                    self.unsent = data["error"] or NOT_SENT  # a failed check that replaces these words keeps that fact
                self.note(data["error"], True)
        if op == "status" and self.prompt and (self.history_error or self.marked()) and self.at_risk() != risk:
            self.keep_open()  # Close anyway would lose more than the question says: show that, then ask again

    def respond(self):
        if self.backend:
            try:
                self.receive(*self.backend.events.get_nowait())
            except queue.Empty:
                pass
        if self.offline == "reading":
            try:
                self.show_history(*self.saved_reply.get_nowait())
            except queue.Empty:
                pass
        if self.route and time.monotonic() >= self.route["until"]:
            self.clear_route()
        self.mail_watch()
        if self.peers and not self.can_list():
            self.end_peers()  # however the session came to end
        if self.stopping:
            self.reap()
            if self.closed:
                return
        elif self.backend and self.start_by and time.monotonic() >= self.start_by:
            # No answer to the start. End its process as a failed start is ended, by signal, and never retry.
            self.start_by, self.setup_error = 0, USB_STALLED
            self.keep_open()
            self.stopping, self.answer, self.signals = True, dict(startup_failed=True), 0
            self.deadline = time.monotonic()
            self.status.configure(text="Stopping…")
            self.note(self.setup_error, True)
        elif (self.backend and self.address and not self.reconnecting and not self.polling
              and time.monotonic() >= self.next_status):
            self.polling = True
            self.next_status = time.monotonic() + 1.5
            self.backend.call("status")
        if self.lingering and not self.lingering.running():
            self.lingering = None  # the stopped session has now ended, so Reconnect is safe
            self.show_recovery()
        self.fit_recovery()  # follows window resizing and every other text that grows or shrinks
        if self.prompt:
            self.update_prompt()
        self.timer = self.root.after(120, self.respond)

    def losses(self):
        """What closing now would discard or leave unconfirmed. Empty when closing loses nothing."""
        found = []
        if self.pending == "send":
            found.append("A message is still being sent. Closing now can leave its delivery unconfirmed.")
        elif self.body.get("1.0", "end-1c").strip():
            found.append("The draft in the message box will be discarded.")
        if self.backend:
            queued = sum(m["outgoing"] and m["state"] == "queued" for m in self.messages)
            if queued:
                found.append(f"{queued} outgoing message{'s are' if queued != 1 else ' is'} still queued. Closing "
                             f"stops delivery attempts. After a restart, they show as {STATES['unconfirmed']}.")
            if self.held:
                found.append(f"{self.held} unverified incoming message{'s' if self.held != 1 else ''} held in "
                             "memory will be discarded.")
            if self.history_error:
                found.append(f"The last status check failed: {self.history_error} "
                             "History from this session may not be saved.")
        if self.unsaved_by is not None:  # marks of an answer that said history is unsaved, not an older engine's guess
            if self.backend is self.unsaved_by:
                found.extend(risk for kind, _, _, risk in MARKS if getattr(self, kind))
            elif self.unsure:  # its engine has stopped, and finish() left this mark alone
                found.append(UNSURE_LOST)
        return found

    def at_risk(self):
        """The failed check and each message a failed save marked, with its labels: what a close question names."""
        return self.history_error, [(m["id"], m["state"], self.flag(m["id"])) for m in self.messages
                                    if self.flag(m["id"])]

    def close(self):
        """Window close. Ask first if closing would lose data, then stop the engine without blocking Tk."""
        if self.grant:  # a page is being checked: withdraw it, and let the mailbox window say what that leaves
            self.revoke("Closing Messenger was requested, which ended the operation. Close again to exit."
                        if self.deposit_body is not None else
                        "Closing Messenger was requested, which ended the check. Close again to exit.")
            return
        self.end_mailbox()
        if self.asking:  # never destroy the window under another open confirmation
            self.note("Answer the open question first, then close Messenger.")
        elif self.stopping:
            if MODE == "direct" and self.session_custom:  # what is known of the radio stays on the screen
                self.start_said = self.setup_error or self.start_said
            self.setup_error = ""  # A close during failed startup supersedes returning to Setup.
            self.recover = False  # and a close while a lost session ends supersedes offering Reconnect
            left = max(0.0, self.deadline - time.monotonic()) + (2 - self.signals) * SIGNAL_WAIT
            self.note(f"Still closing. Messenger stops waiting within {int(left) + 1} seconds.")
        elif self.prompt:  # a repeated close shows the same question with the safe choice focused
            self.prompt.lift()
            self.prompt_keep.focus_set()
        elif self.losses():
            self.ask_close()
        else:
            self.shut_down()

    def ask_close(self):
        try:
            self.return_focus = self.root.focus_get()
        except (KeyError, tk.TclError):  # Tk can name a focus window it cannot map back to a widget
            self.return_focus = None
        if self.root.state() == "iconic":  # a transient question stays unmapped under a minimized window
            self.root.deiconify()
        box = self.prompt = tk.Toplevel(self.root, bg=WHITE, padx=22, pady=18)
        box.title("Close RNode Messenger?")
        box.transient(self.root)
        box.resizable(False, False)
        box.protocol("WM_DELETE_WINDOW", self.keep_open)
        label(box, "Close RNode Messenger?", 13, bold=True).pack(fill="x")
        self.prompt_text = label(box, "", wraplength=440)
        self.prompt_text.pack(fill="x", pady=(8, 16))
        row = tk.Frame(box, bg=WHITE)
        row.pack(fill="x")
        # The safe choice is first in keyboard order and answers Enter and Escape.
        self.prompt_keep = button(row, "Keep open", self.keep_open)
        self.prompt_close = button(row, "Close anyway", self.confirm_close, light=True)
        self.prompt_keep.pack(side="right")
        self.prompt_close.pack(side="right", padx=(0, 10))
        box.bind("<Escape>", lambda _e: self.keep_open())
        box.bind("<Return>", self.press)
        box.bind("<KP_Enter>", self.press)
        box.bind("<Map>", self.hold, add="+")
        self.update_prompt()
        box.geometry(f"+{self.root.winfo_rootx() + 60}+{self.root.winfo_rooty() + 60}")
        self.prompt_keep.focus_set()
        self.hold()

    def hold(self, event=None):
        # Modal once the window manager maps the question or the mailbox window. Until then a grab fails.
        box = self.prompt or self.mailbox
        if box:
            try:
                box.grab_set()
            except tk.TclError:
                pass

    def press(self, event):
        (self.prompt_close if event.widget is self.prompt_close else self.prompt_keep).invoke()
        return "break"

    def update_prompt(self):
        # Status updates continue while the question is open. Show what is at stake now.
        found = self.losses()
        text = "\n".join("• " + item for item in found) if found else "Nothing unsent or unsaved remains now."
        if text != self.prompt_text["text"]:
            self.prompt_text.configure(text=text)

    def dismiss(self):
        box, self.prompt = self.prompt, None
        if box:
            box.grab_release()
            box.destroy()

    def keep_open(self):
        if not self.prompt:
            return
        self.dismiss()
        target, self.return_focus = self.return_focus, None
        if target:
            try:
                target.focus_set()
            except tk.TclError:
                pass

    def confirm_close(self):
        if not self.prompt:
            return
        # A message still being sent was not offered for discarding. If it is rejected, stay open.
        self.discard_draft = self.pending != "send" and bool(self.body.get("1.0", "end-1c").strip())
        self.dismiss()
        self.shut_down()

    def shut_down(self):
        if not self.backend:
            self.quit()
            return
        self.end_mailbox()
        waiting = self.pending == "request_peer_path"
        self.end_peers()
        if waiting and getattr(self.backend, "grant", None) is not None:
            self.backend.grant.value = HALT  # the worker ends a route request that waits, without its request
        self.stopping, self.answer, self.signals, self.late_warning = True, None, 0, ""
        self.deadline = time.monotonic() + STOP_WAIT
        self.connected = self.recover = False  # closing a Reconnect in progress is a close, not a recovery
        self.clear_route()
        self.update_actions()
        self.show_recovery()
        for widget in (self.body, self.recipient, self.recent, self.connect, self.saved_button):
            widget.configure(state="disabled")
        self.status.configure(text="Closing…")
        self.note("Saving history and stopping Reticulum…")
        try:
            self.backend.call("shutdown")  # after any send already in progress
        except queue.Full:
            pass  # the deadline still ends the worker

    def reap(self):
        # One step of a bounded shutdown. Every check returns at once, so Tk stays responsive.
        now, alive = time.monotonic(), self.backend.running()
        if (self.answer is not None and not alive) or (now >= self.deadline and (not alive or self.signals == 2)):
            self.finish(alive)
        elif now >= self.deadline:
            self.backend.end(self.signals)
            self.signals += 1
            self.deadline = now + SIGNAL_WAIT

    def finish(self, alive):
        """Close after a confirmed stop. Otherwise stay open and say what is unknown and how to recover."""
        old, answer, sending = self.backend, self.answer or {}, self.pending == "send"
        saved, self.saved_retry = self.saved_retry, None
        self.backend, self.stopping, self.pending = None, False, None
        self.polling = self.reconnecting = False  # a status check or a Reconnect that ended with this worker
        # The stop tried a last save. Only the engine's word that history is saved ends the marks: an answer that
        # succeeded, or one whose only failure is its cleanup. Otherwise that save can still have reached the disk
        # though it reported an error, so no mark says more than Save not confirmed.
        saved_history = (answer.get("ok") is True or
                         (answer.get("ok") is False and answer.get("cleanup") == "failed"))
        if (self.unsaved_by is old and saved_history and "history" not in answer and not answer.get("lost")):
            self.unsaved, self.outdated, self.unsure, self.unsaved_by = set(), set(), set(), None
        else:
            self.unsettle_marks()
        if self.address:
            self.view()
        error, self.setup_error = self.setup_error, ""
        said, self.start_said = self.start_said, ""
        if error and not alive and not self.recover:
            # Nothing had started, and the failed worker and every job it forked are gone. Setup is safe again.
            self.ready = True
            self.setup_actions()
            self.status.configure(text="Setup")
            # A refusal before any port was opened says nothing of a radio, unless an earlier start here might have.
            self.doubt = self.doubt or (self.session_custom and not answer.get("untouched"))
            self.note(error + (" " + RADIO_UNKNOWN if self.session_custom and self.doubt else ""), True)
            return
        problems = [error or said] if error or said else []
        draft = self.body.get("1.0", "end-1c").strip()
        # The box holds the last message's text unless it was changed after Send took it.
        kept = bool(draft) and self.sent_text in (None, draft)

        def told(words):
            return words if kept else words.replace(" " + KEPT, "")

        # An exit handler that failed is a fact of its own. The engine then names history it could not save.
        cleanup = answer.get("cleanup") == "failed"
        if answer.get("lost"):
            problems.append(answer["error"])  # history was saved, unless this text itself says otherwise
        elif answer.get("ok") is False:
            problems.append(answer["error"] + ("" if cleanup and "history" not in answer else
                            " Messages or delivery updates from this session may be missing after a restart. Ask "
                            "contacts to resend anything missing."))
        elif answer.get("ok") is not True and not answer.get("startup_failed"):
            # Before the engine reported an address, no session or history existed yet. While saving failed, an
            # arrival is acknowledged to its sender before it is saved or shown: checking cannot find it.
            problems.append("Messaging ended without confirming a clean stop." + (
                f" The last status check failed: {self.history_error} Messages or delivery updates from this "
                "session may be missing after a restart. Ask contacts to resend anything missing."
                if self.history_error else
                f" Recent history may not be saved. {'Reconnect or restart' if self.recover else 'Restart'} "
                "Messenger and check your conversations." if self.address else ""))
            if sending and saved:
                problems.append("Messenger cannot confirm whether LXMF received the retry. Check the conversation "
                                "before retrying again.")
            elif sending and draft:
                self.uncertain = True
            elif sending:  # emptied while the session ended: say it once, tied to no later text
                problems.append(told(SEND_UNKNOWN))
        if cleanup:
            problems.append(CLEANUP_FAILED)
        # A start refused before any port opened says nothing of a radio. While Reconnect is still offered, what the
        # lost session left unknown stays said; a close then adds nothing, as it would without that start.
        self.radio = (self.radio and self.recover) if answer.get("untouched") else (
            self.session_custom and (alive or answer.get("ok") is not True))
        self.lingering = old if alive and self.recover else None
        if not self.recover:  # while Reconnect is offered, the banner keeps these through later notes
            if self.uncertain and not self.discard_draft:
                problems.append(told(SEND_UNKNOWN))
            if self.radio:
                problems.append(RADIO_UNKNOWN)
        if self.mail_lost:
            problems.append(self.mail_lost)
            self.mail_lost = ""
        if self.late_warning:  # a send answered after closing began: uncertain, or rejected with its reason
            problems.append(told(self.late_warning))
        elif draft and not sending and not self.uncertain and not self.discard_draft:
            problems.append(told(NOT_SENT))
        if alive and not self.recover:
            problems.append(f"The messaging process ({old.proc.pid}) or a job it started has not exited. The "
                            "profile may still be locked. Check that these processes have ended before restarting.")
        if not problems:
            self.quit()
            return
        queued = [m for m in self.messages if m["outgoing"] and m["state"] == "queued"]
        if queued:
            for m in queued:
                m["state"] = "unconfirmed"
            self.last_view = None
            self.view()
            one = len(queued) == 1
            activity = "Delivery attempts may still be active." if alive else "Delivery attempts stopped."
            problems.append(f"{len(queued)} queued message{'' if one else 's'} now show{'s' if one else ''} "
                            f"as {STATES['unconfirmed']}. {activity} Check with the recipient before resending.")
        self.discard_draft = False
        for widget in (self.body, self.recipient, self.recent):
            widget.configure(state="normal")
        self.held, self.history_error, self.connected = 0, "", False
        self.update_actions()
        self.show_verification("")
        self.show_recovery()
        self.status.configure(text="Stopped")
        self.stopped = " ".join(problems)
        self.kept = draft if kept else None  # restate() takes the words back once the box holds anything else
        self.note(self.stopped, True)
        if draft:
            self.body.focus_set()

    def quit(self):
        self.dismiss()
        self.closed = True
        self.root.after_cancel(self.timer)
        self.root.destroy()


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        import messenger
        if MODE == "private":
            import mailbox_api
            import mailbox_submit
        usb_profile._parser()  # the pinned configuration parser the USB review reads with
        import RNS
        import LXMF
        import serial
        import cryptography
        print("RNode Messenger", VERSION, MODE, "RNS", RNS.__version__, "LXMF", LXMF.__version__, "pySerial",
              serial.__version__, "cryptography", cryptography.__version__, "Tk", tk.TkVersion)
        if MODE == "direct" and not callable(getattr(messenger, "start_linux_usb", None)):
            print("This engine has no start_linux_usb. A TCP server works. An RNode on USB is refused:", NO_USB_START)
    else:
        window = tk.Tk()
        Desktop(window)
        window.mainloop()
