"""Checks of the PC-side participant on one computer, with disposable identities and 127.0.0.1 only. No radio, serial
port, real profile or network outside this computer is used.

Commands: create, the refusals and a session without a relay, in separate processes. Exchange: one Transport relay
started through its own command line and two participant processes that each have one TCP client to it. Signed direct
text in both directions, the path through the relay's Transport identity, one saved copy per send, stop, a restart
with the same address and history, and the end of a one-minute session. Discovery: one participant lists the other
after its announce, the relay is replaced by one with another Transport identity, and the route is refreshed. Production
stamp costs: the first announcements can take minutes on one CPU core.

No send is repeated by the participant. Only when a send ends as failed (nothing left the sender) does this test send
once more, with its own text, and count it apart.

    python -IB transport-relay/radio-client/test_radio_client.py
Set RADIO_CLIENT_EVIDENCE to a file path to keep the run's observations as JSON, without addresses, IDs or text."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tests"))
import test_relay as lab  # noqa: E402  the relay's own test helpers: private workspace, child lines, free port
sys.path.insert(0, str(HERE))
import radio_client as client  # noqa: E402

CLIENT = [sys.executable, "-IB", str(HERE / "radio_client.py")]
NOBODY = "ab" * 16  # an address no identity here has


class Participant(lab.Line):
    starts = 0

    def __init__(self, space, name, port, minutes):
        Participant.starts += 1
        self.logfile = space.root / f"{name}-{Participant.starts}.log"
        super().__init__(CLIENT + ["run", str(space.root / name), str(port), str(minutes)], space.env,
                         log=str(self.logfile))
        self.ready = self.answer(120)

    def answer(self, seconds):
        line = self.queue.get(timeout=seconds)
        assert line is not None, "the participant exited: see its log"
        return json.loads(line)

    def ask(self, command, seconds=60):
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()
        return self.answer(seconds)

    def messages(self, direction):
        return [m for m in self.ask("messages")["messages"] if m["direction"] == direction]


class Commands(unittest.TestCase):
    def setUp(self):
        self.space = lab.Workspace()
        self.addCleanup(self.space.close)

    def run_client(self, *args):
        return subprocess.run(CLIENT + [str(a) for a in args], capture_output=True, text=True, env=self.space.env,
                              timeout=120)

    def test_create_makes_one_empty_profile_and_everything_else_is_refused(self):
        self.assertEqual(self.run_client().returncode, 2)
        self.assertEqual(self.run_client("create", "relative").returncode, 1)
        profile = self.space.root / "a"
        self.assertEqual(self.run_client("create", profile).returncode, 0)
        again = self.run_client("create", profile)
        self.assertEqual((again.returncode, "never reuses a path" in again.stdout), (1, True))
        (self.space.root / "plain").mkdir()
        for args, phrase in ((("run", self.space.root / "plain", 4242, 5), "not a participant profile"),
                             (("run", self.space.root / "missing", 4242, 5), "not a participant profile"),
                             (("run", profile, 80, 5), "the relay's port"), (("run", profile, "4242x", 5), "port"),
                             (("run", profile, 4242, 0), "session length"), (("run", profile, 4242, 1441), "session")):
            refused = self.run_client(*args)
            self.assertEqual((refused.returncode, phrase in refused.stdout), (1, True), refused.stdout)
        self.assertEqual([p.name for p in profile.iterdir()], ["radio-client.json"])  # no identity before a run

    def test_the_text_limit_fits_one_link_packet_with_a_stamp(self):
        from LXMF import LXMessage as M
        from RNS.vendor import umsgpack
        payload = umsgpack.packb([time.time(), b"", bytes(client.TEXT_LIMIT), {}, bytes(32)])  # as LXMessage.pack
        self.assertLessEqual(len(payload) - M.TIMESTAMP_SIZE - M.STRUCT_OVERHEAD, M.LINK_PACKET_MAX_CONTENT)

    def test_without_a_relay_nothing_is_submitted_or_saved_and_the_end_of_input_stops_it(self):
        port = lab.free_port()
        self.assertEqual(self.run_client("create", self.space.root / "a").returncode, 0)
        one = Participant(self.space, "a", port, 5)
        self.addCleanup(lambda: one.end(5))
        self.assertEqual({k: one.ready[k] for k in ("event", "interfaces", "transport", "shared_instance", "autopeer",
                                                    "connected")},
                         dict(event="ready", interfaces=1, transport=False, shared_instance=False, autopeer=False,
                              connected=False))
        self.assertFalse(lab.listening(port))
        self.assertFalse(one.ask("announce")["ok"])
        self.assertEqual(one.ask(f"path {NOBODY}")["path"], "missing_identity")
        sent = one.ask(f"send {NOBODY} nobody is there")
        self.assertEqual((sent["ok"], sent["submitted"]), (False, False))
        self.assertEqual(one.ask("send short text")["ok"], False)
        self.assertEqual(one.ask("messages")["messages"], [])
        # Listing is passive, and a refresh needs a connection: nothing is dropped or requested without one.
        empty = dict(ok=True, discovery_enabled=False, discovery_ttl_seconds=600, nearby_peers=[], peer_lookup=None)
        self.assertEqual(one.ask("peers"), empty)
        self.assertEqual(one.ask("discover on"), dict(empty, discovery_enabled=True))
        self.assertEqual(one.ask("discover on"), dict(empty, discovery_enabled=True))
        self.assertEqual(one.ask("status")["discovery"], dict(enabled=True, peers=0, lookup=None))
        self.assertEqual(one.ask("discover off"), empty)
        for wrong in ("discover", "discover maybe", "peers now", "refresh", f"refresh {NOBODY} now", "refresh me"):
            self.assertFalse(one.ask(wrong)["ok"], wrong)
        self.assertEqual(one.ask(f"refresh {NOBODY}")["ok"], False)
        self.assertEqual(one.ask("peers"), empty)
        self.assertFalse(lab.listening(port))
        one.proc.stdin.close()
        self.assertEqual(one.answer(30), dict(event="stopped", ok=True, reason="end of input", unconfirmed=[]))
        self.assertEqual(one.end(30), 0)


class Exchange(unittest.TestCase):
    """One relay and two participants through the whole lifecycle. Each step depends on the one before."""
    def setUp(self):
        self.space = lab.Workspace()
        self.children = []
        self.addCleanup(self.space.close)
        self.addCleanup(lambda: [child.end(5) for child in self.children if child.proc.poll() is None])
        self.evidence = dict(rns=lab.relay.RNS.__version__, python=sys.version.split()[0], platform=sys.platform,
                             sends=[])

    def participant(self, name, port, minutes=60):
        child = Participant(self.space, name, port, minutes)
        self.children.append(child)
        self.assertEqual({k: child.ready[k] for k in ("interfaces", "transport", "shared_instance", "autopeer")},
                         dict(interfaces=1, transport=False, shared_instance=False, autopeer=False))
        child.address = child.ask("address")["address"]
        return child

    def deliver(self, sender, receiver, text, label):
        """One send, followed to its final state at the sender and to the recipient's saved copies. Sends once."""
        began = time.monotonic()
        sent = sender.ask(f"send {receiver.address} {text}")
        self.assertTrue(sent.get("submitted"), sent.get("error"))
        row = lambda: next(m for m in sender.messages("sent") if m["id"] == sent["id"])
        final = lab.until(lambda: not row()["pending"] and row(), 420, 1)
        self.assertTrue(final, f"{label}: still pending")
        copies = lambda: [m for m in receiver.messages("received") if m["text"] == text]
        got = lab.until(copies, 30 if final["state"] == "confirmed" else 3, 1)
        self.evidence["sends"].append(dict(send=label, state=final["state"], copies_at_recipient=len(got),
                                           seconds=round(time.monotonic() - began, 1)))
        if got:
            self.assertEqual(got, [dict(id=sent["id"], direction="received", peer=sender.address, text=text,
                                        state="received", pending=False, signature="valid")])
        return final["state"], len(got)

    def intended(self, sender, receiver, text, label):
        """One intended text. Returns how many sends it took: 2 only after a send of which nothing left the sender."""
        state, copies = self.deliver(sender, receiver, text, label)
        sends = 1
        if state == "failed":
            state, copies = self.deliver(sender, receiver, text + " (deliberate repeat)", label + ", deliberate repeat")
            sends = 2
        self.assertEqual((state, copies), ("confirmed", 1), self.evidence["sends"])
        return sends

    def test_two_participants_exchange_signed_text_through_the_relay(self):
        port = lab.free_port()
        profile, identity = self.space.profile("relay", port)
        hub = lab.Line(lab.RELAY + ["start", str(profile), "90"], self.space.env, "yes\n")
        self.children.append(hub)
        self.assertTrue(hub.wait_for("Transport relay running until", 60), hub.text())
        status = lambda: self.space.run("status", profile).stdout
        for name in ("a", "b"):
            made = subprocess.run(CLIENT + ["create", str(self.space.root / name)], capture_output=True,
                                  env=self.space.env)
            self.assertEqual(made.returncode, 0)
        a, b = self.participant("a", port), self.participant("b", port)
        self.assertTrue(lab.until(lambda: "Programs connected now: 2" in status(), 30))

        began = time.monotonic()
        self.assertTrue(a.ask("announce")["ok"] and b.ask("announce")["ok"])
        path = lambda x, y: x.ask(f"path {y.address}")
        learned = lab.until(lambda: path(a, b)["path"] == path(b, a)["path"] == "known", lab.PATHS_WAIT, 2)
        self.evidence["paths_learned_s"] = round(time.monotonic() - began, 1)
        self.assertTrue(learned, hub.text())
        for x, y in ((a, b), (b, a)):  # two hops, and the next one is the relay's Transport identity
            self.assertEqual(path(x, y), dict(ok=True, peer=y.address, path="known", hops=2, via=identity))

        sends_a = self.intended(a, b, "radio client test: first text from a to b", "a to b")
        sends_b = self.intended(b, a, "radio client test: first text from b to a", "b to a")
        self.assertEqual((len(a.messages("sent")), len(b.messages("received"))), (sends_a, 1))
        self.assertEqual((len(b.messages("sent")), len(a.messages("received"))), (sends_b, 1))
        self.assertIn("Programs connected now: 2", status())

        saved = a.ask("messages")["messages"]
        self.assertEqual(a.ask("stop")["reason"], "stop command")
        self.assertEqual(a.end(30), 0)
        self.assertTrue(lab.until(lambda: "Programs connected now: 1" in status(), 30))
        address, a = a.address, self.participant("a", port)
        self.assertEqual((a.address, a.ask("messages")["messages"]), (address, saved))  # same identity, same copies
        if path(a, b)["path"] != "known":
            self.assertTrue(a.ask(f"request {b.address}")["ok"])
        self.assertTrue(lab.until(lambda: path(a, b)["path"] == "known", 120, 2))
        self.assertEqual(path(a, b)["via"], identity)
        sends_a += self.intended(a, b, "radio client test: text from a to b after a restart", "a to b after restart")
        self.assertEqual((len(a.messages("sent")), len(b.messages("received"))), (sends_a, 2))
        ids = [m["id"] for end in (a, b) for m in end.ask("messages")["messages"]]
        self.assertEqual(len(ids), 2 * len(set(ids)))  # every message is saved once at each end
        self.assertEqual(a.ask("stop")["ok"], True)
        self.assertEqual(a.end(30), 0)

        # The end of a session by itself, apart from any exchange.
        last = self.participant("a", port, 1)
        began = time.monotonic()
        self.assertEqual(last.answer(60 + 30), dict(event="stopped", ok=True, reason="session ended", unconfirmed=[]))
        self.evidence["session_end_after_ready_s"] = round(time.monotonic() - began, 1)
        self.assertEqual(last.end(30), 0)

        self.assertEqual(b.ask("status")["sent"], dict(confirmed=1, unconfirmed=0, failed=sends_b - 1))
        self.assertEqual(b.ask("stop")["ok"], True)
        self.assertEqual(b.end(30), 0)
        self.assertEqual(self.space.run("stop", profile).returncode, 0)
        self.assertEqual(hub.end(30), 0)
        private = set(ids) | {a.address, b.address, "radio client test"}
        shown = hub.text() + "".join(p.read_text(errors="replace") for p in self.space.root.glob("*.log"))
        self.assertEqual([p for p in private if p in shown], [])  # diagnostics hold no address, ID or text
        self.assertEqual(list((self.space.root / "home").iterdir()), [])
        self.evidence["deliberate_repeats"] = sends_a + sends_b - 3
        if os.environ.get("RADIO_CLIENT_EVIDENCE"):
            Path(os.environ["RADIO_CLIENT_EVIDENCE"]).write_text(json.dumps(self.evidence, indent=1) + "\n",
                                                                 encoding="utf-8")


class Discovery(unittest.TestCase):
    """One participant hears the other, the relay is replaced, and the route is refreshed. Two texts, each sent once."""
    setUp, participant, deliver = Exchange.setUp, Exchange.participant, Exchange.deliver

    def relay(self, name, port):
        profile, identity = self.space.profile(name, port)
        hub = lab.Line(lab.RELAY + ["start", str(profile), "90"], self.space.env, "yes\n")
        self.children.append(hub)
        self.assertTrue(hub.wait_for("Transport relay running until", 60), hub.text())
        return profile, identity, hub

    def test_a_heard_peer_and_its_route_after_the_relay_is_replaced(self):
        port = lab.free_port()
        first, old, hub = self.relay("relay", port)
        status = lambda profile: self.space.run("status", profile).stdout
        for name in ("a", "b"):
            made = subprocess.run(CLIENT + ["create", str(self.space.root / name)], capture_output=True,
                                  env=self.space.env)
            self.assertEqual(made.returncode, 0)
        a, b = self.participant("a", port), self.participant("b", port)
        self.assertTrue(lab.until(lambda: "Programs connected now: 2" in status(first), 30))
        path = lambda x, y: x.ask(f"path {y.address}")
        heard = lambda: {row["address"]: row for row in a.ask("peers")["nearby_peers"]}
        lookup = lambda: a.ask("peers")["peer_lookup"]
        note = self.evidence

        # Only a listens. Listening and listing send nothing, and b lists nobody.
        self.assertTrue(a.ask("discover on")["discovery_enabled"])
        self.assertEqual(heard(), {})
        began = time.monotonic()
        self.assertTrue(a.ask("announce")["ok"] and b.ask("announce")["ok"])
        row = lab.until(lambda: heard().get(b.address), lab.PATHS_WAIT, 2)
        note["peer_heard_s"] = round(time.monotonic() - began, 1)
        self.assertTrue(row, hub.text())
        self.assertTrue(lab.until(lambda: path(a, b)["path"] == path(b, a)["path"] == "known", lab.PATHS_WAIT, 2))
        row = heard()[b.address]
        self.assertLess(row.pop("age_seconds"), lab.PATHS_WAIT)
        self.assertEqual(row, dict(address=b.address, display_name=client.NAME, path_state="known", hops=2,
                                   is_path_response=False))
        self.assertEqual(list(heard()), [b.address])  # never itself
        self.assertEqual(b.ask("peers")["nearby_peers"], [])
        self.assertEqual((a.messages("sent"), b.messages("received")), ([], []))
        self.assertEqual(path(a, b)["via"], old)
        self.assertEqual(self.deliver(a, b, "discovery test: text through the first relay", "first relay"),
                         ("confirmed", 1))

        # Another relay with another Transport identity takes the place of the first.
        self.assertEqual(self.space.run("stop", first).returncode, 0)
        self.assertEqual(hub.end(30), 0)
        second, new, hub = self.relay("relay2", port)
        self.assertNotEqual(new, old)
        self.assertTrue(lab.until(lambda: "Programs connected now: 2" in status(second), 60), status(second))
        stale = path(a, b)
        self.assertEqual((stale["path"], stale["via"]), ("known", old))  # the cached route names the relay that left
        self.assertEqual(heard()[b.address]["path_state"], "known")  # a listed peer is not a reachable peer

        # Refresh: the stale route really goes and one request follows. The new relay has not heard b, so the
        # window ends without a route. Nothing is sent meanwhile.
        began = time.monotonic()
        asked = a.ask(f"refresh {b.address}")
        note["first_refresh_answer_s"] = round(time.monotonic() - began, 1)
        self.assertEqual(asked, dict(ok=True, peer_lookup=dict(address=b.address, status="waiting",
                                                               remaining_seconds=30, request_sent=True,
                                                               refreshed=True)))
        self.assertEqual(path(a, b)["path"], "missing_path")
        self.assertEqual(a.ask(f"refresh {b.address}")["peer_lookup"]["request_sent"], True)  # the same one: no second
        ended = lab.until(lambda: lookup()["status"] == "expired" and lookup(), 45, 2)
        self.assertEqual(ended, dict(address=b.address, status="expired", remaining_seconds=0, request_sent=True,
                                     refreshed=True))
        self.assertEqual(path(a, b)["path"], "missing_path")

        # b announces once more, which the new relay and a both hear.
        began = time.monotonic()
        self.assertTrue(b.ask("announce")["ok"])
        self.assertTrue(lab.until(lambda: path(a, b)["path"] == "known", 300, 2), hub.text())
        note["route_after_new_announce_s"] = round(time.monotonic() - began, 1)
        self.assertEqual((path(a, b)["via"], path(a, b)["hops"]), (new, 2))
        self.assertEqual(lookup()["status"], "expired")  # the earlier window stays ended

        # A second refresh of the now valid route: the new relay can answer the one request.
        began = time.monotonic()
        asked = a.ask(f"refresh {b.address}")["peer_lookup"]
        self.assertEqual((asked["status"], asked["refreshed"]), ("waiting", True), asked)
        seen = []
        while time.monotonic() - began < 40 and (not seen or seen[-1] not in ("known", "expired")):
            found = lookup()
            if found["status"] not in seen:
                seen.append(found["status"])
            time.sleep(1)
        note["second_refresh"] = dict(request_sent=asked["request_sent"], statuses=seen)
        self.assertTrue(lab.until(lambda: path(a, b)["path"] == "known", 300, 2), hub.text())
        note["second_refresh"]["route_known_s"] = round(time.monotonic() - began, 1)
        self.assertEqual(path(a, b)["via"], new)
        answered = lab.until(lambda: heard()[b.address]["is_path_response"], 15, 1)
        note["second_refresh"]["listed_as_path_response"] = bool(answered)

        self.assertEqual(self.deliver(a, b, "discovery test: text through the second relay", "second relay"),
                         ("confirmed", 1))
        self.assertEqual((len(a.messages("sent")), len(b.messages("received"))), (2, 2))
        ids = [m["id"] for end in (a, b) for m in end.ask("messages")["messages"]]
        self.assertEqual(len(ids), 2 * len(set(ids)))  # every text is saved once at each end
        self.assertEqual(a.ask("status")["sent"], dict(confirmed=2, unconfirmed=0, failed=0))
        self.assertEqual(a.ask("discover off")["nearby_peers"], [])
        for end in (a, b):
            self.assertEqual(end.ask("stop")["ok"], True)
            self.assertEqual(end.end(30), 0)
        self.assertEqual(self.space.run("stop", second).returncode, 0)
        self.assertEqual(hub.end(30), 0)
        private = set(ids) | {a.address, b.address, "discovery test"}
        shown = "".join(p.read_text(errors="replace") for p in self.space.root.glob("*.log"))
        self.assertEqual([p for p in private if p in shown + hub.text()], [])
        if os.environ.get("RADIO_CLIENT_EVIDENCE"):
            Path(os.environ["RADIO_CLIENT_EVIDENCE"]).write_text(json.dumps(note, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
