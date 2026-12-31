package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.DRAFT;
import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.compose;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.started;
import static org.seaforged.rnode.messenger.MessengerHostTest.status;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ENDED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.FAILED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ONLINE;

import android.app.NotificationManager;
import android.os.Handler;
import com.chaquo.python.Python;
import java.io.File;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.json.JSONObject;

/**
 * A status that says ok without being this session's whole snapshot, through the real MessengerHost
 * and its worker against a scripted engine. The test thread plays the Android main thread.
 *
 * Every malformed reply here is a fault injection: messenger.py and radio_runtime.py write the full
 * fields. "Answered but not yet delivered" holds back the callback the worker posted, so the order
 * is simulated. A tap is a direct call of the method its handler calls. No Activity, dialog, phone,
 * radio or network exists here. Synthetic addresses and text only.
 */
public final class StaleStatusTest {
    static final String[] NAMES = {"TCP", "Wi-Fi", "Bluetooth"};
    static final int[] MODES = {MessengerHost.BLE, MessengerHost.WIFI, MessengerHost.TCP};
    static final String OWN = "fedcba9876543210fedcba9876543210", STRANGER = "00112233445566778899aabbccddeeff",
            NODE = "abcdef00000000000000000000abcdef";
    static final String UNKNOWN = "Connection status is unknown.",
            INCOMPLETE = "Messenger received an incomplete connection status and keeps checking. "
                    + "If this stays, tap Stop and reopen Messenger.",
            IDENTITY = "The engine reported a different identity for this session. Tap Stop and reopen Messenger.";
    static final String OTHER_IDENTITY = "another identity";
    /** Each says ok, and where it can, connected with a heartbeat answered just now. */
    static final String[][] BROKEN = {
            {"no field but ok", "{\"ok\":true}"},
            {"no address", ONLINE.replace("\"address\":\"" + OWN + "\",", "")},
            {"no message list", ONLINE.replace("\"messages\":[],", "")},
            {"no connected flag", ONLINE.replace("\"connected\":true,", "")},
            {"an address that is not one", ONLINE.replace(OWN, "not-an-address")},
            {"an upper case address", ONLINE.replace(OWN, OWN.toUpperCase(java.util.Locale.ROOT))},
            {"a number for the address", ONLINE.replace("\"" + OWN + "\"", "7")},
            {"text for the message list", ONLINE.replace("\"messages\":[]", "\"messages\":\"none\"")},
            {"a null message row", ONLINE.replace("\"messages\":[]", "\"messages\":[null]")},
            {"a non-object message row", ONLINE.replace("\"messages\":[]", "\"messages\":[{},42]")},
            {"too many message rows", ONLINE.replace("\"messages\":[]", "\"messages\":[" + "{},".repeat(200) + "{}]")},
            {"text for the connected flag", ONLINE.replace("\"connected\":true", "\"connected\":\"true\"")},
            {"null for the connected flag", ONLINE.replace("\"connected\":true", "\"connected\":null")},
            {"text for the restart count", ONLINE.replace("\"reconnects\":0", "\"reconnects\":\"0\"")},
            {"a negative restart count", ONLINE.replace("\"reconnects\":0", "\"reconnects\":-1")},
            {"text for the reconnecting flag", ONLINE.replace("\"reconnecting\":false", "\"reconnecting\":\"false\"")},
            {"null for the reconnecting flag", ONLINE.replace("\"reconnecting\":false", "\"reconnecting\":null")},
            {"text for the heartbeat time", ONLINE.replace("\"link_heard_ms\":\"@now\"", "\"link_heard_ms\":\"soon\"")},
            {"text for ok", ONLINE.replace("\"ok\":true", "\"ok\":\"true\"")},
            {"text for the offline flag", ONLINE.replace("\"connected\":true", "\"connected\":true,\"offline\":\"false\"")},
            {OTHER_IDENTITY, ONLINE.replace(OWN, STRANGER)},
    };

    static long calls(String name) { return count("radio_runtime." + name) + count("messenger." + name); }
    static long engine() { return calls("send") + calls("announce"); }

    static boolean kept(MessengerHost host) {
        return host.composing && DRAFT.equals(host.draft) && PEER.equals(host.recipient);
    }

    /** Success without usable startup state must not leave a live radio behind the setup screen. */
    static void startup(Check check) throws Exception {
        String malformed = ONLINE.replace("\"messages\":[]", "\"messages\":[null]");
        for (String action : List.of("start", "prepare", "start_radio")) {
            MessengerHost host = new MessengerHost();
            host.foreground = true;
            host.mode = action.equals("start") ? MessengerHost.TCP : MessengerHost.BLE;
            MessengerHostTest.Selected selected = new MessengerHostTest.Selected();
            Python.calls.clear();
            replies.put(action, action.equals("prepare") ? "{\"ok\":true}" : malformed);
            replies.put("shutdown", "{\"ok\":false,\"error\":\"Standby unknown.\"}");
            try {
                if (action.equals("start")) host.start("server.invalid", 4242, "Test");
                else if (action.equals("prepare")) host.prepare("Test");
                else {
                    host.paired = selected;
                    host.startRadio("Test", selected, 915000000, 125000, 7, 5, 13, true);
                }
                settle();
                host.poll();
                host.start("server.invalid", 4242, "Test");
                boolean closed = !action.equals("start_radio") || (selected.peer.last != null
                        && selected.peer.last.closed && !host.reconnectChosen()
                        && host.error != null && host.error.contains("Radio off not confirmed"));
                check.that(closed && host.restartRequired && !host.busy && !host.polling && host.state == null
                                && host.error != null && !host.statusComplete && host.unavailable(false) != null
                                && Python.calls.equals(List.of("radio_runtime." + action, "radio_runtime.shutdown")),
                        action + " malformed success attempts shutdown exactly once, releases the port and requires restart",
                        Python.calls + " / " + host.error);
            } finally {
                selected.peer.thread.shutdownNow();
            }
        }
        Python.calls.clear();
        MessengerHost setup = new MessengerHost();
        setup.foreground = true;
        replies.put("saved_messages", "{\"ok\":true,\"messages\":[{},false]}");
        setup.readSaved();
        settle();
        check.that(setup.saved == null && setup.savedProblem != null && !setup.busy && !setup.restartRequired
                        && Python.calls.equals(List.of("messenger.saved_messages")),
                "an invalid saved row never reaches the adapter or starts a session", setup.savedProblem);

        List<String> rows = new ArrayList<>();
        for (int i = 0; i < 200; i++) {
            rows.add("{\"id\":\"" + String.format("%064x", i) + "\",\"peer\":\"" + PEER + "\",\"text\":\"Synthetic\","
                    + "\"timestamp\":1,\"outgoing\":true,\"state\":\"unconfirmed\"}");
        }
        replies.put("start", ONLINE.replace("\"messages\":[]", "\"messages\":[" + String.join(",", rows) + "]"));
        setup.start("server.invalid", 4242, "Test");
        settle();
        check.that(setup.statusComplete && setup.unavailable(false) == null
                        && setup.state.optJSONArray("messages").length() == 200,
                "a valid full inbox still starts and enables the session", setup.error);
    }

    static void conflicts(Check check) throws Exception {
        MessengerHost host = DraftKeeperTest.open(MessengerHost.TCP);
        long initial = host.identityConflictEpoch;
        String foreign = ONLINE.replace(OWN, STRANGER);
        poll(host, foreign);
        long first = host.identityConflictEpoch;
        poll(host, FAILED);
        poll(host, foreign);
        boolean steady = first == initial + 1 && first == host.identityConflictEpoch
                && OWN.equals(host.state.optString("address")) && IDENTITY.equals(host.statusError);
        poll(host, ONLINE.replace(OWN, NODE));
        boolean switched = host.identityConflictEpoch == first + 1 && OWN.equals(host.state.optString("address"));
        poll(host, ONLINE);
        poll(host, ONLINE);
        check.that(steady && switched && host.identityConflictEpoch == first + 2 && host.statusComplete
                        && host.statusError == null && OWN.equals(host.state.optString("address")) && engine() == 0,
                "only distinct foreign reports and recovery change the epoch, and no foreign profile is adopted",
                first + " / " + host.identityConflictEpoch);
        replies.put("announce", foreign);
        String tap = host.announce();
        if (tap == null) settle();
        boolean locked = tap == null && host.identityConflictEpoch == first + 3 && !host.statusComplete
                && IDENTITY.equals(host.statusError) && UNKNOWN.equals(host.unavailable(false))
                && OWN.equals(host.state.optString("address"));
        poll(host, ONLINE);
        check.that(locked && host.identityConflictEpoch == first + 4 && host.unavailable(false) == null,
                "a conflicting Announce snapshot invalidates the old confirmation through recovery", host.statusError);
        replies.put("announce", ONLINE);
        poll(host, "{\"ok\":false,\"address\":\"" + STRANGER + "\"}");
        long failed = host.identityConflictEpoch;
        poll(host, FAILED);
        poll(host, foreign);
        check.that(failed == first + 5 && host.identityConflictEpoch == failed && !host.statusComplete
                        && OWN.equals(host.state.optString("address")),
                "a conflicting address on a failed reply invalidates consent once and never becomes the identity",
                host.identityConflictEpoch);
    }

    /** After a failure the callback was delivered for, then the malformed success. */
    static void delivered(Check check) throws Exception {
        for (int mode : MODES) {
            MessengerHost host = LinkStatusTest.online(mode, true);
            replies.put("send", ONLINE);
            replies.put("announce", ONLINE);
            List<String> wrong = new ArrayList<>();
            for (String[] bad : BROKEN) {
                poll(host, ONLINE);
                compose(host, PEER);
                JSONObject shown = host.state;
                poll(host, FAILED);
                boolean control = UNKNOWN.equals(host.unavailable(false)) && UNKNOWN.equals(host.unavailable(true));
                poll(host, bad[1]);
                String send = host.send(PEER, DRAFT);
                if (send == null) settle();
                String announce = host.announce();
                if (announce == null) settle();
                if (!control || !UNKNOWN.equals(send) || !UNKNOWN.equals(announce) || host.state != shown
                        || host.statusError == null || engine() != 0 || !kept(host)) {
                    wrong.add(bad[0] + ": Send " + send + ", Announce " + announce + ", status " + host.statusError);
                }
            }
            check.that(wrong.isEmpty(), NAMES[mode] + ": after a failed status, a status that says ok but is malformed, "
                    + "incomplete or names another identity (" + BROKEN.length + " injected shapes) stays unknown: the older "
                    + "state is not shown as current, Send and Announce refuse, nothing reaches the engine and the draft "
                    + "and recipient stay", wrong);

            poll(host, ONLINE);
            compose(host, PEER);
            boolean idle = engine() == 0 && host.statusError == null && host.unavailable(false) == null
                    && host.unavailable(true) == null;
            String announce = host.announce();
            if (announce == null) settle();
            String send = host.send(PEER, DRAFT);
            if (send == null) settle();
            check.that(idle && announce == null && send == null && calls("announce") == 1 && calls("send") == 1
                            && host.draft.isEmpty() && host.error == null,
                    NAMES[mode] + ": the next complete status makes the session usable again: no refused tap is replayed, "
                            + "and one new Announce and one new Send are each dispatched once", Python.calls + " " + host.error);
        }
    }

    /** A tap accepted on the state on screen while the worker has already answered with something else. */
    static void queued(Check check) throws Exception {
        for (int mode : MODES) {
            String ended = mode == MessengerHost.TCP ? status(false, "") : ENDED;
            List<String[]> events = new ArrayList<>(Arrays.asList(BROKEN));
            events.add(new String[]{"a failed status", FAILED});
            events.add(new String[]{"a disconnect", ended});
            replies.put("send", ONLINE);
            replies.put("announce", ONLINE);
            List<String> wrong = new ArrayList<>();
            MessengerHost host = null;
            for (String[] event : events) {
                for (boolean announce : new boolean[]{false, true}) {
                    for (long late : new long[]{0, 130000}) {
                        if (host == null) host = LinkStatusTest.online(mode, true);
                        poll(host, ONLINE);
                        compose(host, PEER);
                        host.draftRecipient.observe(PEER, DRAFT);
                        Runnable callback = DraftKeeperTest.pending(host, event[1]);
                        String tap = announce ? host.announce() : host.send(PEER, DRAFT);
                        LinkStatusTest.sleep(late);  // The callback can be delivered long after the worker answered.
                        callback.run();
                        if (tap == null) settle();
                        String refusal = announce ? "Announce not requested. " : "Message not sent. ";
                        if (tap != null || engine() != 0 || !kept(host) || host.busy || host.polling || host.error == null
                                || !host.error.startsWith(refusal) || !PEER.equals(host.draftRecipient.original())
                                || host.draftRecipient.sendPrompt(PEER) != null) {
                            wrong.add(event[0] + (announce ? ", Announce" : ", Send") + (late > 0 ? ", late callback" : "")
                                    + ": tap " + tap + ", engine " + Python.calls + ", message " + host.error);
                        }
                        if (event[1].equals(ended)) host = null;  // A finished session stays finished.
                    }
                }
            }
            check.that(wrong.isEmpty(), NAMES[mode] + ": Send and Announce queued behind a status the worker has answered "
                    + "but the main thread has not accepted (simulated ordering, callback delivered at once or 130 s "
                    + "later) reach no engine when that status failed, ended the link, is malformed or incomplete or "
                    + "names another identity (" + events.size() + " replies): the tap is not left hanging, the reason "
                    + "is shown, and the draft, recipient and pinned recipient stay", wrong);

            // A draft that already carries the warning of an unconfirmed send keeps it through a refused tap.
            host = LinkStatusTest.online(mode, true);
            poll(host, ONLINE);
            compose(host, PEER);
            host.draftRecipient.observe(PEER, DRAFT);
            host.draftRecipient.lostSendReply();
            Runnable held = DraftKeeperTest.pending(host, BROKEN[0][1]);
            String warned = host.send(PEER, DRAFT);
            held.run();
            if (warned == null) settle();
            check.that(warned == null && engine() == 0 && kept(host) && host.draftRecipient.sendUnknown()
                            && PEER.equals(host.draftRecipient.original()) && host.draftRecipient.sendPrompt(PEER) != null,
                    NAMES[mode] + ": a draft that carries the unconfirmed-send warning keeps the warning, its pinned recipient "
                            + "and its text when a queued Send is refused", host.error);

            poll(host, ONLINE);
            Runnable callback = DraftKeeperTest.pending(host, ONLINE);
            String send = host.send(PEER, DRAFT);
            callback.run();
            if (send == null) settle();
            check.that(send == null && calls("send") == 1 && calls("announce") == 0 && host.draft.isEmpty()
                            && host.error == null && host.statusError == null && !host.draftRecipient.sendUnknown(),
                    NAMES[mode] + ": a Send queued behind a complete status of the same session is dispatched once",
                    send + " " + Python.calls + " " + host.error);
        }
    }

    /** The background retry opt-in rests on the same evidence as Send. */
    static void grants(Check check) throws Exception {
        NotificationManager notes = NotificationManager.shared;
        for (int mode : new int[]{MessengerHost.BLE, MessengerHost.WIFI}) {
            notes.enabled = true;
            notes.channels.clear();
            Handler.delayed.clear();
            MessengerHost host = LinkStatusTest.online(mode, true);
            if (host.keepRunning(true) != null) throw new AssertionError(host.error);
            started(host);
            boolean control = host.canEnableBackgroundRetry();
            List<String> wrong = new ArrayList<>();
            for (String[] bad : BROKEN) {
                poll(host, ONLINE);
                poll(host, FAILED);
                poll(host, bad[1]);
                boolean offered = host.canEnableBackgroundRetry(), granted = host.enableBackgroundRetry();
                if (offered || granted || host.retryInBackground()) wrong.add(bad[0] + ": granted after a failure");
                host.cancelBackgroundRetry();
                // A grant given while Online ends with such a status, as it does with a failed one. The service stays.
                poll(host, ONLINE);
                boolean online = host.enableBackgroundRetry();
                poll(host, bad[1]);
                if (!online || host.retryInBackground() || !host.keepRunning) {
                    wrong.add(bad[0] + ": grant " + (online ? "kept" : "not given while online") + ", service "
                            + host.keepRunning);
                }
                host.cancelBackgroundRetry();
            }
            check.that(control && wrong.isEmpty(), NAMES[mode] + ": a malformed, incomplete or foreign-identity status "
                    + "offers and grants no background retries after a failure, ends a grant given while Online, and "
                    + "keeps the service", wrong);

            // Answered, not yet delivered. A finished session comes last: nothing follows it.
            String[][] events = {{"a failed status", FAILED}, BROKEN[0], BROKEN[BROKEN.length - 1],
                    {"a complete status", ONLINE}, {"a disconnect", ENDED}};
            wrong.clear();
            boolean later = false;
            for (String[] event : events) {
                poll(host, ONLINE);
                Runnable callback = DraftKeeperTest.pending(host, event[1]);
                boolean granted = host.enableBackgroundRetry();
                callback.run();
                if (granted || host.retryInBackground()) wrong.add(event[0]);
                if (event[1].equals(ONLINE)) later = host.enableBackgroundRetry() && host.retryInBackground();
                host.cancelBackgroundRetry();
            }
            check.that(wrong.isEmpty() && later, NAMES[mode] + ": while a status is answered but not yet accepted "
                    + "(simulated ordering) a tap on the background retry opt-in grants nothing, whatever the reply "
                    + "says, and the same tap grants it once a complete status is accepted", wrong + " " + later);
        }
    }

    /** A mailbox request queued behind an answered status passes the same worker check. Nothing else about it is tested here. */
    static void mailbox(Check check) throws Exception {
        for (int mode : MODES) {
            MessengerHost host = LinkStatusTest.online(mode, true);
            host.composing = false;
            List<String[]> events = new ArrayList<>(Arrays.asList(BROKEN));
            events.add(new String[]{"a failed status", FAILED});
            List<String> wrong = new ArrayList<>();
            for (String[] event : events) {
                poll(host, ONLINE);
                Python.calls.clear();
                Runnable callback = DraftKeeperTest.pending(host, event[1]);
                String tap = host.checkMailbox(host.listener, OWN, PEER, NODE, false, false, 0);
                callback.run();
                replies.put("status", ONLINE);
                if (tap == null) {
                    settle();  // The result, which starts a refresh.
                    settle();
                }
                if (tap != null || count("mailbox_api.check") != 0 || host.mailboxResult != null || host.busy
                        || host.checkingMailbox() || !host.acknowledgeMailbox(host.listener, host.mailboxOutcome))
                    wrong.add(event[0] + ": " + tap + " " + Python.calls);
            }
            poll(host, ONLINE);
            Python.calls.clear();
            Runnable callback = DraftKeeperTest.pending(host, ONLINE);
            String tap = host.checkMailbox(host.listener, OWN, PEER, NODE, false, false, 0);
            callback.run();
            if (tap == null) {
                settle();
                settle();
            }
            check.that(wrong.isEmpty() && tap == null && count("mailbox_api.check") == 1 && host.mailboxResult != null
                            && !host.busy && !host.checkingMailbox(),
                    NAMES[mode] + ": a mailbox request queued behind an answered status that failed, is malformed or "
                            + "incomplete or names another identity (" + events.size() + " replies, simulated ordering) "
                            + "calls no mailbox code and ends, and one behind a complete status runs once",
                    wrong + " " + tap + " " + Python.calls);
        }
    }

    /** The kept draft follows the same status. The draft suite covers its own rules. */
    static void drafts(Check check) throws Exception {
        File folder = DraftKeeperTest.folder();
        DraftKeeperTest.keepOne(folder, DraftKeeperTest.TEXT);
        byte[] good = DraftKeeperTest.record(folder);
        File file = new File(folder, "kept-draft");
        DraftKeeper keeper = new DraftKeeper(folder);
        for (int mode : MODES) {
            MessengerHost host = DraftKeeperTest.open(mode);
            List<String> wrong = new ArrayList<>();
            for (String[] bad : BROKEN) {
                Files.write(file.toPath(), good);
                DraftKeeperTest.clear(host);
                poll(host, ONLINE);
                DraftKeeper.Shown dialog = DraftKeeperTest.ask(keeper, host);
                poll(host, FAILED);
                poll(host, bad[1]);
                DraftKeeper.Shown now = DraftKeeperTest.ask(keeper, host);
                String fresh = keeper.resume(host, now), old = keeper.resume(host, dialog);
                boolean locked = dialog.kind == DraftKeeper.READY && now.kind == DraftKeeper.LOCKED && fresh != null
                        && old != null && DraftKeeperTest.empty(host) && Arrays.equals(good, DraftKeeperTest.record(folder));
                // And while such a reply is answered but not yet accepted, then after it.
                Files.write(file.toPath(), good);
                DraftKeeperTest.clear(host);
                poll(host, ONLINE);
                dialog = DraftKeeperTest.ask(keeper, host);
                Runnable callback = DraftKeeperTest.pending(host, bad[1]);
                String during = keeper.resume(host, dialog);
                callback.run();
                String after = keeper.resume(host, dialog);
                if (!locked || dialog.kind != DraftKeeper.READY || during == null || after == null
                        || DraftKeeperTest.kind(keeper, host) != DraftKeeper.LOCKED || !DraftKeeperTest.empty(host)
                        || !Arrays.equals(good, DraftKeeperTest.record(folder))) {
                    wrong.add(bad[0] + ": " + fresh + " / " + during + " / " + after);
                }
            }
            poll(host, ONLINE);
            String resumed = keeper.resume(host, DraftKeeperTest.ask(keeper, host));
            check.that(wrong.isEmpty() && resumed == null && DraftKeeperTest.typed(host, DraftKeeperTest.TEXT)
                            && DraftKeeperTest.stored(folder).isEmpty() && engine() == 0,
                    NAMES[mode] + ": a kept draft is neither offered nor consumed on a malformed, incomplete or "
                            + "foreign-identity status, delivered after a failure or still on its way, and the next "
                            + "complete status lets one tap resume it exactly", wrong + " " + resumed);
            DraftKeeperTest.stop(host);
            Files.write(file.toPath(), good);
        }
        DraftKeeperTest.wipe(folder);
    }

    /** What is shown, and that a Send or Announce reply is held to the same rule before it becomes the state on screen. */
    static void wording(Check check) throws Exception {
        MessengerHost host = LinkStatusTest.online(MessengerHost.TCP, true);
        poll(host, BROKEN[0][1]);
        String incomplete = host.statusError;
        // Only a well-formed address of another identity reads as a changed identity. The fake JSON, unlike
        // Android's, does not read the text "true" as true, so that one shape fails earlier here.
        List<String> vague = new ArrayList<>();
        for (String[] bad : BROKEN) {
            poll(host, ONLINE);
            poll(host, bad[1]);
            if (!bad[0].equals(OTHER_IDENTITY) && !bad[0].equals("text for ok") && !INCOMPLETE.equals(host.statusError)) {
                vague.add(bad[0] + ": " + host.statusError);
            }
        }
        poll(host, ONLINE);
        poll(host, BROKEN[BROKEN.length - 1][1]);
        String identity = host.statusError;
        boolean own = OWN.equals(host.state.optString("address"));
        poll(host, ONLINE);
        compose(host, PEER);
        Runnable callback = DraftKeeperTest.pending(host, BROKEN[2][1]);
        String tap = host.send(PEER, DRAFT);
        callback.run();
        if (tap == null) settle();
        check.that(INCOMPLETE.equals(incomplete) && vague.isEmpty() && IDENTITY.equals(identity) && own && tap == null && kept(host)
                        && ("Message not sent. " + UNKNOWN + " Your draft is kept.").equals(host.error),
                "each refusal says what to do: an incomplete status and a changed identity name Stop and reopen, the "
                        + "session keeps its own address on screen, and a queued Send says the draft is kept",
                incomplete + " / " + vague + " / " + identity + " / " + host.error);

        List<String> wrong = new ArrayList<>();
        for (int mode : MODES) {
            MessengerHost session = LinkStatusTest.online(mode, true);
            for (String[] bad : BROKEN) {
                poll(session, ONLINE);
                compose(session, PEER);
                JSONObject shown = session.state;
                replies.put("announce", bad[1]);
                String announce = session.announce();
                if (announce == null) settle();
                if (announce != null || session.state != shown) wrong.add(NAMES[mode] + " Announce reply with " + bad[0]);
            }
            replies.put("announce", ONLINE);
        }
        check.that(wrong.isEmpty(), "an Announce reply that is malformed, incomplete or names another identity never "
                + "replaces the state on screen (injected replies, three transports)", wrong);
    }

    public static void main(String[] args) {
        for (String[] each : BROKEN) if (each[1].equals(ONLINE)) throw new AssertionError("not built: " + each[0]);
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("StaleStatus");
            startup(check);
            conflicts(check);
            delivered(check);
            queued(check);
            // The Direct build has no background or mailbox option. Its refusals are in DirectModeTest.
            if (!BuildConfig.DIRECT) {
                grants(check);
                mailbox(check);
            }
            drafts(check);
            wording(check);
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
