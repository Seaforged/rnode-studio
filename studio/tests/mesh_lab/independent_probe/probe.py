"""Independent relay probe for RNode Studio RC8. Shipped tools only at both endpoints.

    S (gps_share.py send) -- leg_a -- B (probe_relay.py) -- leg_c -- C (gps_share.py receive --map-dir)

Unlike tests/mesh_lab this uses no endpoint adapter and never primes the relay: all path requests
come from the single shipped `send --request-path --wait-for-fix` command. Reticulum defaults throughout.
Synthetic coordinates only (open ocean near 48.9 S, 123.4 W). Software test over loopback TCP: not a
physical mesh pass, no radio, no RF.

    python -I probe.py PATH_TO_gps_share.py --out result.json
Exit 0 when every required check passed, 1 otherwise, 3 on the hard time limit.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import queue
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback

PY =[sys.executable, "-I"]
RELAY = Path(__file__).resolve().parent / "probe_relay.py"
FRAME = struct.Struct(">3sBBBBBIiiiHIH")  # written from the gps_share.md table, not imported from the helper
MAX_AGE_S = 5.0
TIMEOUTS = {"receiver_lifetime_s": 1500, "control_send_s": 12, "first_contact_send_s": 180, "first_contact_attempts": 1,
            "direct_mode_send_s": 8, "outage_send_s": 12, "recovery_send_s": 60, "legs_reconnect_s": 40,
            "ack_line_s": 30, "map_record_s": 2.0, "expiry_margin_s": 1.0, "hard_limit_s": 1100}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def user_state():
    state = {}
    for name in ("config", "storage/transport_identity"):  # metadata only, never opened
        with contextlib.suppress(OSError):
            stat = (Path.home() / ".reticulum" / name).stat()
            state[name] = (stat.st_size, stat.st_mtime_ns)
    return state


class Proc:
    def __init__(self, argv, env, log, stdin=True):
        self.log = open(log, "wb")
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=self.log, env=env)
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.p.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def line(self, timeout):
        """One JSON line, or a marker dict. Always bounded."""
        try:
            raw = self.lines.get(timeout=max(timeout, 0.1))
        except queue.Empty:
            return {"_problem": "no_output"}
        if raw is None:
            return {"_problem": "exited"}
        try:
            return json.loads(raw)
        except ValueError:
            return {"_problem": "not_json"}

    def stop(self, kill=False):
        if self.p.poll() is None:
            if not kill and self.p.stdin:
                with contextlib.suppress(OSError, ValueError):
                    self.p.stdin.close()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.p.wait(10)
            if self.p.poll() is None:
                self.p.kill()
                self.p.wait(10)
        self.log.close()


class Probe:
    def __init__(self, helper, keep, browser=False, prepare=0):
        self.prepare = prepare
        self.browser, self.view = browser, None
        self.helper, self.keep = Path(helper).resolve(), keep
        self.before_user = user_state()
        self.root = Path(tempfile.mkdtemp(prefix="relay-probe-"))
        for name in ("home", "tmp", "relay", "keys"):
            (self.root / name).mkdir()
        home, tmp = str(self.root / "home"), str(self.root / "tmp")
        self.env = dict(os.environ, TEMP=tmp, TMP=tmp, TMPDIR=tmp, USERPROFILE=home, HOME=home)
        self.private, self.procs, self.frames = {self.root.name}, [], set()
        self.ports, self.sequence, self.logs = (0, 0), 0, 0
        self.relay = self.receiver = None
        self.report = {
            "schema": "rnode-studio.relay-probe/2",
            "claim": "Independent software probe over loopback TCP between local processes, shipped gps_share.py at both "
                     "endpoints, Reticulum defaults, relay never primed. Not a physical mesh pass: no radio, no RF, "
                     "no real location.",
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "environment": {"python": platform.python_version(), "platform": platform.platform(),
                            "gps_share_sha256": sha256(self.helper),
                            "probe_sha256": {p.name: sha256(p) for p in (Path(__file__).resolve(), RELAY)}},
            "settings": {"timeouts": TIMEOUTS, "relay_leg_a_mode": "gateway", "relay_leg_c_mode": "full",
                         "endpoint_config": "one TCPClientInterface each, no [stamps] section, no per-interface cost",
                         "sender": "gps_share.py send --request-path --wait-for-fix (shipped, unmodified)",
                         "receiver": "gps_share.py receive --map-dir (shipped, unmodified)",
                         "relay": "probe_relay.py (probe-only, real Reticulum transport, never asks for a path)"},
            "phases": [],
        }

    # ---- plumbing ----------------------------------------------------------------------

    def spawn(self, argv, stdin=True):
        self.logs += 1
        proc = Proc(argv, self.env, self.root / f"child{self.logs}.stderr", stdin)
        self.procs.append(proc)
        return proc

    def identity(self, name):
        key = self.root / "keys" / name
        key.write_bytes(secrets.token_bytes(64))
        run = subprocess.run(PY + [str(self.helper), "public", "--identity", str(key)], capture_output=True,
                             env=self.env, timeout=60)
        public = json.loads(run.stdout)
        self.private.update((public["identity_hash"], public["public"], public["destination"]))
        return {"key": str(key), **public}

    def relay_start(self, transport):
        leg = "[[{}]]\ntype = TCPServerInterface\nenabled = yes\nlisten_ip = 127.0.0.1\nlisten_port = {}\nmode = {}\n"
        (self.root / "relay" / "config").write_text(
            f"[reticulum]\nshare_instance = no\nenable_transport = {'yes' if transport else 'no'}\n"
            "discover_interfaces = no\nenable_remote_management = no\nrespond_to_probes = no\n[interfaces]\n"
            + leg.format("leg_a", self.ports[0], "gateway") + leg.format("leg_c", self.ports[1], "full"))
        self.relay = self.spawn(PY + [str(RELAY), str(self.root / "relay")])
        ready = self.relay.line(40)
        legs = ready.get("legs", {})
        assert ready.get("ready") and ready["standalone"] and ready["transport"] == transport, "relay start"
        assert sorted(legs) == ["leg_a", "leg_c"] and all(leg["host"] == "127.0.0.1" for leg in legs.values())
        ports = (legs["leg_a"]["port"], legs["leg_c"]["port"])
        assert self.ports in ((0, 0), ports) and 0 not in ports, "relay ports"
        self.ports = ports
        return ready

    def snap(self):
        self.relay.p.stdin.write(f"snap {self.c['destination']}\n".encode())
        self.relay.p.stdin.flush()
        state = self.relay.line(15)
        assert "leg_a" in state, "relay snapshot"
        return state

    def wait_receiver_leg(self):
        deadline = time.monotonic() + TIMEOUTS["legs_reconnect_s"]
        while self.snap()["leg_c"]["clients"] != 1:
            assert time.monotonic() < deadline, "receiver did not reconnect to the relay"
            time.sleep(0.25)

    def synth(self):
        self.sequence += 1
        lat, lon = -488_700_000 - secrets.randbelow(1_000_000), -1_233_900_000 - secrets.randbelow(1_000_000)
        frame = FRAME.pack(b"GPS", 1, 0x7F, 7, 1, 0, 40, lat, lon, 500, 110, int(time.time()), self.sequence)
        assert frame not in self.frames
        self.frames.add(frame)
        self.private.add(frame.hex())
        return frame, (lat, lon)

    def map_record(self, who):
        with contextlib.suppress(FileNotFoundError):
            return json.loads((self.root / "map" / (who["identity_hash"] + ".json")).read_text())
        return None

    # ---- one shipped send --------------------------------------------------------------

    def send(self, timeout, request_path=True, preload=False):
        """Run the shipped sender once. With --wait-for-fix the frame is made only after the ready event."""
        argv = PY + [str(self.helper), "send", "--allow-network", "--config", str(self.root / "config_a"),
                     "--interface", "lab", "--identity", self.s["key"], "--recipient", self.c["public"],
                     "--timeout", str(timeout)]
        argv += ["--request-path", "--wait-for-fix"] if request_path else []
        before, started = self.snap(), time.monotonic()
        proc = self.spawn(argv)
        out = {"request_path": request_path, "timeout_s": timeout, "relay_had_path_before": before["has_path"],
               "ready_event": False, "frame_created_after_ready": None, "delivered": False, "map": None}
        frame = coords = None
        if preload:  # default direct mode reads its frame immediately
            frame, coords = self.synth()
            proc.p.stdin.write(frame)
            proc.p.stdin.close()
            final = proc.line(timeout + 30)
        else:
            first = proc.line(timeout + 30)
            if first.get("ready") is True and first.get("authenticated") is True and first.get("mode") == "send":
                out.update(path_requests=first.get("path_requests"), hops=first.get("hops"))
                out.update(ready_event=True, ready_after_s=round(time.monotonic() - started, 1))
                frame, coords = self.synth()  # fresh synthetic data, only now
                out["frame_created_after_ready"] = True
                proc.p.stdin.write(frame)
                proc.p.stdin.close()
                final = proc.line(TIMEOUTS["ack_line_s"])
            else:
                final = first
        acked = time.monotonic()
        out.update(error=final.get("error", final.get("_problem")), ack_verified=final.get("ack_verified") is True,
                   seconds=round(acked - started, 1))
        verified = final.get("ok") is True and out["ack_verified"] and final.get("bytes") == 32
        if verified:  # look at the map at once: the record lives under 5 s and the sender needs time to exit
            out["map"] = self.map_checks(coords, acked)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.p.wait(30)
        proc.stop(kill=True)
        out["exit_code"] = proc.p.returncode
        out["delivered"] = bool(verified and out["exit_code"] == 0)
        after = self.snap()
        # Bytes at the relay. S to C is leg_a rx then leg_c tx. C to S is leg_c rx then leg_a tx.
        out["relay_bytes"] = {f"{leg}_{way}": after[leg][way] - before[leg][way]
                              for leg in ("leg_a", "leg_c") for way in ("rx", "tx")}
        out["relay_has_path_after"] = after["has_path"]
        return out

    def map_checks(self, coords, acked):
        """Map identity, then expiry while the receiver keeps running. A handoff file is not a drawn marker."""
        result = {"record_for_pinned_sender": False, "coordinates_match": False, "expired": False}
        deadline = time.monotonic() + TIMEOUTS["map_record_s"]
        while time.monotonic() < deadline and not result["coordinates_match"]:
            record = self.map_record(self.s)
            if record:
                result["record_for_pinned_sender"] = (record.get("peer") == self.s["identity_hash"]
                                                      and record.get("session") == self.map_session)
                result["coordinates_match"] = (round(record["lat"] * 1e7), round(record["lon"] * 1e7)) == coords
                result["timestamps_ordered"] = 0 < record["fix_ms"] <= record["received_ms"]
            time.sleep(0.05)
        names = sorted(p.name for p in (self.root / "map").iterdir() if not p.name.startswith(".pending-"))
        result["directory_is_marker_roster_and_one_peer"] = names == sorted(
            [".gps-session", "roster.json", self.s["identity_hash"] + ".json"])
        if self.view:
            result["browser_marker"] = self.view.verify(coords)
            if not result["browser_marker"]:
                raise RuntimeError("marker pixels")
        limit = acked + MAX_AGE_S + TIMEOUTS["expiry_margin_s"]
        while time.monotonic() < limit and self.map_record(self.s) is not None:
            time.sleep(0.05)
        result["expired"] = self.map_record(self.s) is None
        result["expired_within_s_of_ack"] = round(time.monotonic() - acked, 1)
        if self.view:
            result["browser_expired"] = self.view.expired()
            if not result["browser_expired"]:
                raise RuntimeError("marker expiry")
        result["receiver_still_running"] = self.receiver.p.poll() is None
        roster = json.loads((self.root / "map" / "roster.json").read_text())
        result["roster_unchanged"] = roster == {"peers": [self.s["identity_hash"]], "session": self.map_session}
        return result

    # ---- scenario ----------------------------------------------------------------------

    def phase(self, name, observed, checks):
        self.report["phases"].append({"phase": name, "result": "pass" if all(checks.values()) else "fail",
                                      "checks": checks, "observed": observed})

    def run(self):
        self.s, self.c = self.identity("s"), self.identity("c")
        ready = self.relay_start(transport=False)
        self.report["environment"]["rns"] = ready["rns"]
        self.report["settings"]["relay_effective_stamps"] = ready["stamps"]
        for leg, port in zip("ac", self.ports):
            (self.root / f"config_{leg}").write_text(
                "[interfaces]\n[[lab]]\ntype = TCPClientInterface\nenabled = yes\n"
                f"target_host = 127.0.0.1\ntarget_port = {port}\n")
        args = [str(self.helper), "receive", "--allow-network", "--config", str(self.root / "config_c"),
                "--interface", "lab", "--identity", self.c["key"], "--sender", self.s["identity_hash"],
                "--map-dir", str(self.root / "map"), "--timeout", str(TIMEOUTS["receiver_lifetime_s"])]
        if self.prepare:
            args.extend(["--prepare-stamp-seconds", str(self.prepare)])
            self.report["settings"]["receiver"] += f" --prepare-stamp-seconds {self.prepare}"
        self.report["settings"]["preparation_budget_s"] = self.prepare
        self.report["settings"]["watchdog_s"] = TIMEOUTS["hard_limit_s"] + self.prepare
        started = time.monotonic()
        self.receiver = self.spawn(PY + args, stdin=False)
        c_ready = self.receiver.line(60 + self.prepare)
        elapsed = time.monotonic() - started
        observed = {"relay_modes": {name: leg["mode"] for name, leg in ready["legs"].items()},
                    "receiver_startup_s": round(elapsed, 3), "preparation_ms": c_ready.get("preparation_ms"),
                    "stamp_prepared": c_ready.get("stamp_prepared"), "error": c_ready.get("error", c_ready.get("_problem"))}
        checks = {
            "relay is standalone, loopback only, OS-assigned ports": True,  # asserted in relay_start
            "shipped receiver reported ready": c_ready.get("ready") is True and c_ready.get("mode") == "receive",
            "receiver signaled local readiness only": c_ready.get("ready_scope") == "local_interface"}
        if self.prepare:
            ms = observed["preparation_ms"]
            checks["offline preparation reported inside its own budget"] = (
                observed["stamp_prepared"] is True and type(ms) is int and 0 <= ms < self.prepare * 1000
                and ms <= elapsed * 1000)
        else:
            checks["preparation stayed off"] = observed["stamp_prepared"] is None and observed["preparation_ms"] is None
        if not all(checks.values()):
            self.phase("setup", observed, checks)
            return
        roster = json.loads((self.root / "map" / "roster.json").read_text())
        self.map_session = roster.get("session")
        checks["one pinned sender in a tagged session"] = (
            isinstance(self.map_session, str) and re.fullmatch("[0-9a-f]{32}", self.map_session) is not None
            and roster == {"peers": [self.s["identity_hash"]], "session": self.map_session})
        if not checks["one pinned sender in a tagged session"]:
            self.phase("setup", observed, checks)
            return
        self.wait_receiver_leg()
        checks["receiver connected on leg C"] = True
        self.phase("setup", observed, checks)

        if self.browser:
            import importlib.util
            adapter = Path(__file__).with_name("browser_map.py")
            spec = importlib.util.spec_from_file_location("browser_map", adapter)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.view = module.BrowserMap(self.helper, self.root / "map", self.s["identity_hash"])
            self.report["environment"]["browser_sha256"] = {
                p.name: sha256(p) for p in (adapter, self.helper.with_name("serve.py"), self.helper.with_name("index.html"))}
        control = self.send(TIMEOUTS["control_send_s"])
        self.phase("control_forwarding_disabled", control, {
            "shipped sender found no path": control["error"] == "no_path" and control["exit_code"] == 1,
            "no ready event, so no frame was created": not control["ready_event"],
            "sender's request reached the relay on leg A": control["relay_bytes"]["leg_a_rx"] > 0,
            "relay sent nothing to leg C": control["relay_bytes"]["leg_c_tx"] == 0,
            "nothing on the map": self.map_record(self.s) is None})

        self.relay.stop()
        self.relay_start(transport=True)
        self.wait_receiver_leg()
        attempts, delivered = [], None
        for _ in range(TIMEOUTS["first_contact_attempts"]):
            attempts.append(self.send(TIMEOUTS["first_contact_send_s"]))
            if attempts[-1]["delivered"]:
                delivered = attempts[-1]
                break
        # One command only. A warm retry from a second process must never count.
        self.phase("unprimed_first_contact_defaults",
                   {"attempts": attempts, "first_attempt_delivered": attempts[0]["delivered"],
                    "attempts_needed": len(attempts) if delivered else None},
                   {"relay held no path before the first request": attempts[0]["relay_had_path_before"] is False,
                    "first invocation was acknowledged": attempts[0]["delivered"],
                    "sender measured two hops": attempts[0].get("hops") == 2,
                    "bounded route acquisition": 1 <= (attempts[0].get("path_requests") or 0) <= 9})
        if delivered:
            self.phase("relayed_delivery_evidence", {"relay_bytes": delivered["relay_bytes"], "map": delivered["map"]}, {
                "frame was created only after the authenticated ready event": delivered["frame_created_after_ready"] is True,
                "sender verified the exact acknowledgment": delivered["ack_verified"],
                "both legs carried bytes in both directions": min(delivered["relay_bytes"].values()) > 0,
                "map record names the pinned sender": delivered["map"]["record_for_pinned_sender"],
                "map record holds the synthetic coordinates": delivered["map"]["coordinates_match"],
                "map directory holds only the session marker, roster and that peer":
                    delivered["map"]["directory_is_marker_roster_and_one_peer"],
                "record expired within 5 s plus margin while the receiver kept running":
                    delivered["map"]["expired"] and delivered["map"]["receiver_still_running"],
                "roster still lists only the pinned sender": delivered["map"]["roster_unchanged"]})

        direct = self.send(TIMEOUTS["direct_mode_send_s"], request_path=False, preload=True)
        self.phase("direct_mode_control_with_forwarding_relay", direct, {
            "default direct mode did not cross the relay": not direct["delivered"] and direct["error"] == "link",
            "relay already knew the path, so only the missing request stopped it": direct["relay_had_path_before"] is True,
            "relay sent nothing to leg C": direct["relay_bytes"]["leg_c_tx"] == 0,
            "nothing on the map": self.map_record(self.s) is None})

        self.relay.stop(kill=True)  # relay loss: nothing is saved
        time.sleep(1)
        argv_state = {"leg_a": {"rx": 0, "tx": 0}, "leg_c": {"rx": 0, "tx": 0}, "has_path": None}
        self.snap = lambda: argv_state  # no relay to ask during the outage
        outage = self.send(TIMEOUTS["outage_send_s"])
        del self.snap
        self.phase("relay_lost", {k: outage[k] for k in ("error", "exit_code", "ready_event", "seconds")}, {
            "a new shipped send failed": not outage["delivered"] and outage["exit_code"] == 1,
            "no ready event, so no frame was created": not outage["ready_event"],
            "nothing on the map": self.map_record(self.s) is None})

        self.relay_start(transport=True)
        started = time.monotonic()
        self.wait_receiver_leg()
        recovery = self.send(TIMEOUTS["recovery_send_s"])
        recovery["seconds_from_relay_start"] = round(time.monotonic() - started, 1)
        self.phase("relay_restored", recovery, {
            "restarted relay held no path": recovery["relay_had_path_before"] is False,
            "a new shipped send with a new frame was acknowledged": recovery["delivered"],
            "frame was created only after the authenticated ready event": recovery["frame_created_after_ready"] is True,
            "both legs carried bytes in both directions": min(recovery["relay_bytes"].values()) > 0,
            "map record names the pinned sender with the new coordinates":
                bool(recovery["map"]) and recovery["map"]["record_for_pinned_sender"] and recovery["map"]["coordinates_match"],
            "record expired again": bool(recovery["map"]) and recovery["map"]["expired"]})

    def cleanup(self):
        browser_closed = True
        if self.view:
            try:
                self.view.close()
            except Exception:
                browser_closed = False
        for proc in reversed(self.procs):
            with contextlib.suppress(Exception):
                proc.stop(kill=proc is self.receiver)  # the receiver is stopped early, so its tally is not observed
        cleanup = {"processes_exited": all(proc.p.poll() is not None for proc in self.procs)}
        if self.browser:
            cleanup["browser_closed"] = browser_closed
        if not self.keep:
            for _ in range(40):
                shutil.rmtree(self.root, ignore_errors=True)
                if not self.root.exists():
                    break
                time.sleep(0.25)
            cleanup["temp_removed"] = not self.root.exists()
        cleanup["user_reticulum_untouched"] = user_state() == self.before_user
        cleanup["helper_unchanged_during_run"] = sha256(self.helper) == self.report["environment"]["gps_share_sha256"]
        self.report["cleanup"] = cleanup

    def abort(self):
        for proc in self.procs:
            with contextlib.suppress(Exception):
                proc.p.kill()
        print(json.dumps({"ok": False, "error": "hard_limit"}), flush=True)
        os._exit(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("helper", type=Path, help="the gps_share.py under test")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--keep", action="store_true", help="keep the temp directory for debugging")
    parser.add_argument("--browser", action="store_true", help="Verify the pinned peer in Chrome and its expiry")
    parser.add_argument("--prepare-stamp-seconds", type=int, metavar="SECONDS",
                        help="Give the receiver 1 to 1800 seconds for offline preparation before the first command")
    options = parser.parse_args()
    seconds = options.prepare_stamp_seconds
    if seconds is not None and not 1 <= seconds <= 1800:
        parser.error("preparation budget must be 1 to 1800 seconds")
    probe = Probe(options.helper, options.keep, options.browser, seconds or 0)
    watchdog = threading.Timer(TIMEOUTS["hard_limit_s"] + (seconds or 0), probe.abort)
    watchdog.daemon = True
    watchdog.start()
    try:
        probe.run()
    except AssertionError as failure:
        probe.report["stopped_at"] = str(failure) or "assertion"
    except Exception as error:
        lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__)]
        probe.report["stopped_at"] = f"harness error {type(error).__name__} at lines {lines[-3:]}"
    finally:
        probe.cleanup()
    phases = probe.report["phases"]
    ok = (len(phases) == 7 and all(phase["result"] == "pass" for phase in phases)
          and "stopped_at" not in probe.report and False not in probe.report["cleanup"].values())
    probe.report["summary"] = {"ok": ok, "phases_run": len(phases),
                               "failed": [phase["phase"] for phase in phases if phase["result"] != "pass"],
                               "receiver_tally_observed": False}
    text = json.dumps(probe.report, indent=1)
    if any(private.lower() in text.lower() for private in probe.private):
        ok, text = False, json.dumps({"ok": False, "error": "redaction"})
    print(text)
    if options.out:
        options.out.write_text(text + "\n", encoding="ascii")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
