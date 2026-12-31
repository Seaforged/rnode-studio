package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.DRAFT;
import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.session;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.status;

import android.net.ConnectivityManager;
import android.os.Build;
import android.os.Handler;
import com.chaquo.python.Python;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

/**
 * A manual mailbox check from Fetch now to an outcome somebody has acknowledged, through the real
 * MessengerHost and its worker. The engine is scripted. Its answers are the lines the real
 * mailbox_api._reply writes, and like that function it asks the grant before it answers. The test
 * thread plays the Android main thread and makes the calls MainActivity makes.
 *
 * No Activity, dialog, phone, node, radio or network exists here. A pause, a rotation, a lost Wi-Fi
 * connection and a callback delivered late are simulated orderings. Synthetic addresses only.
 */
public final class MailboxFlowTest {
    static final String NODE = "abcdef00000000000000000000abcdef", OTHER = "11112222333344445555666677778888";
    static final String ONLINE = status(true, "");
    /** Name, then the exact line mailbox_api._reply writes for it. */
    static final String[][] REAL = {
            {"verified, removal handed off", "{\"ok\":true,\"status\":\"verified\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"verified, copies left on the node", "{\"ok\":true,\"status\":\"verified\",\"listed\":2,\"requested\":2,\"verified\":2,\"cleanup_attempted\":0,\"more\":false}"},
            {"partial with another page", "{\"ok\":true,\"status\":\"partial\",\"listed\":5,\"requested\":3,\"verified\":3,\"cleanup_attempted\":0,\"more\":true}"},
            {"partial, one of two verified, removal handed off", "{\"ok\":true,\"status\":\"partial\",\"listed\":2,\"requested\":2,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"empty list", "{\"ok\":true,\"status\":\"empty\",\"listed\":0,\"requested\":0,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
            {"end of list", "{\"ok\":true,\"status\":\"end_of_list\",\"listed\":3,\"requested\":0,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
            {"cancelled after the save and the removal handoff", "{\"ok\":false,\"status\":\"cancelled\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"cancelled after the save, before any removal", "{\"ok\":false,\"status\":\"cancelled\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":0,\"more\":false}"},
            {"cancelled before anything", "{\"ok\":false,\"status\":\"cancelled\",\"listed\":0,\"requested\":0,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
            {"link lost while the node held the removal request", "{\"ok\":false,\"status\":\"link_lost\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"link lost before the save", "{\"ok\":false,\"status\":\"link_lost\",\"listed\":1,\"requested\":1,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
            {"expired after the save", "{\"ok\":false,\"status\":\"expired\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":0,\"more\":false}"},
            {"save not confirmed", "{\"ok\":false,\"status\":\"save_unconfirmed\",\"listed\":2,\"requested\":2,\"verified\":1,\"cleanup_attempted\":0,\"more\":false}"},
            {"readback failed before removal", "{\"ok\":false,\"status\":\"readback_failed\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":0,\"more\":false}"},
            {"removal reply not empty", "{\"ok\":false,\"status\":\"invalid_response\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"request failed after the handoff", "{\"ok\":false,\"status\":\"request_failed\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"link close failed after a verified check", "{\"ok\":false,\"status\":\"close_failed\",\"listed\":1,\"requested\":1,\"verified\":1,\"cleanup_attempted\":1,\"more\":false}"},
            {"profile unavailable", "{\"ok\":false,\"status\":\"profile_unavailable\",\"listed\":0,\"requested\":0,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
            {"unknown status name", "{\"ok\":false,\"status\":\"error\",\"listed\":0,\"requested\":0,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
            {"next page without its continuation", "{\"ok\":false,\"status\":\"invalid_page\",\"listed\":0,\"requested\":0,\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"},
    };
    static final String VERIFIED = REAL[0][1], KEPT = REAL[1][1], PAGE = REAL[2][1], HANDED_OFF = REAL[6][1],
            SAVED_ONLY = REAL[7][1], NOTHING = REAL[8][1];
    static final String INTERRUPTED = "Check interrupted. Review the inbox before trying again.",
            UNCONFIRMED = "Check interrupted. You selected removal. Deletion is unconfirmed. "
                    + "Check Saved messages before trying again.";
    /** The engine's own account of a check that lost its consent after a save and a removal handoff. */
    static final String KNOWN = MailboxText.summary(new JSONObject(HANDED_OFF), true);
    /** Not what the engine writes. Each proves nothing. */
    static final String[] BROKEN = {
            "{}", "{\"ok\":true}", "{\"ok\":true,\"status\":\"verified\"}",
            VERIFIED.replace("\"ok\":true,", ""), VERIFIED.replace("\"status\":\"verified\",", ""),
            VERIFIED.replace("\"listed\":1,", ""), VERIFIED.replace("\"requested\":1,", ""),
            VERIFIED.replace("\"verified\":1,", ""), VERIFIED.replace("\"cleanup_attempted\":1,", ""),
            VERIFIED.replace(",\"more\":false", ""),
            VERIFIED.replace("\"verified\":1", "\"verified\":\"1\""), VERIFIED.replace("\"verified\":1", "\"verified\":1.5"),
            VERIFIED.replace("\"verified\":1", "\"verified\":null"), VERIFIED.replace("\"verified\":1", "\"verified\":-1"),
            VERIFIED.replace("\"verified\":1", "\"verified\":5"), VERIFIED.replace("\"listed\":1", "\"listed\":0"),
            VERIFIED.replace("\"cleanup_attempted\":1", "\"cleanup_attempted\":3"),
            VERIFIED.replace("\"cleanup_attempted\":1", "\"cleanup_attempted\":-1"),
            VERIFIED.replace("\"ok\":true", "\"ok\":false"), HANDED_OFF.replace("\"ok\":false", "\"ok\":true"),
            VERIFIED.replace("\"ok\":true", "\"ok\":\"true\""), VERIFIED.replace("\"status\":\"verified\"", "\"status\":7"),
            VERIFIED.replace("\"more\":false", "\"more\":true"), VERIFIED.replace("\"more\":false", "\"more\":\"false\""),
            HANDED_OFF.replace(":1", ":-1"), KEPT.replace("\"verified\":2", "\"verified\":5"),
            VERIFIED.replace("\"listed\":1", "\"listed\":65"), KEPT.replace(":2", ":4"),
            VERIFIED.replace("\"status\":\"verified\"", "\"status\":\"empty\""),
            VERIFIED.replace("\"status\":\"verified\"", "\"status\":\"end_of_list\""),
            VERIFIED.replace("\"status\":\"verified\"", "\"status\":\"partial\""),
            VERIFIED.replace("\"status\":\"verified\"", "\"status\":\"partial\"").replace("false", "true"),
            HANDED_OFF.replace("cancelled", "invalid_page"), HANDED_OFF.replace("cancelled", "invalid_grant"),
            HANDED_OFF.replace("cancelled", "readback_failed"), HANDED_OFF.replace("cancelled", "save_unconfirmed"),
            HANDED_OFF.replace("cancelled", "unavailable"), HANDED_OFF.replace("cancelled", "unrecognized"),
            SAVED_ONLY.replace("cancelled", "request_failed"), SAVED_ONLY.replace("cancelled", "invalid_response"),
    };

    static CountDownLatch release;
    static final List<String> seen = new ArrayList<>();

    /** A check the host accepted, with the engine holding back its answer: one while the grant holds, one after it is gone. */
    static MessengerHost checking(int mode, boolean removal, String allowed, String refused) throws Exception {
        Python.reply = action -> replies.getOrDefault(action, ONLINE);
        MessengerHost host = session(mode, ONLINE);
        return check(host, PEER, removal, allowed, refused);
    }

    static MessengerHost check(MessengerHost host, String sender, boolean removal, String allowed, String refused) throws Exception {
        CountDownLatch entered = new CountDownLatch(1), gate = release = new CountDownLatch(1);
        Python.reply = action -> {
            if (!action.equals("check")) return replies.getOrDefault(action, ONLINE);
            MessengerHost.MailboxGrant grant = (MessengerHost.MailboxGrant) Python.args[4];
            entered.countDown();
            try { gate.await(5, TimeUnit.SECONDS); } catch (InterruptedException e) { throw new AssertionError(e); }
            // mailbox_api: "if not approved(): return _reply('cancelled', result)".
            return grant.allowed() ? allowed : refused;
        };
        Python.calls.clear();
        String why = host.checkMailbox(host.listener, host.state.optString("address"), sender, NODE, removal, false, 0);
        if (why != null || !entered.await(5, TimeUnit.SECONDS)) throw new AssertionError(why);
        return host;
    }

    /** The engine answers and the main thread takes the result, then whatever follows it. */
    static void finish() throws InterruptedException {
        release.countDown();
        settle();
        drain();
    }

    static void drain() throws InterruptedException {
        for (Runnable work; (work = Handler.posted.poll(200, TimeUnit.MILLISECONDS)) != null; ) work.run();
    }

    static boolean claims(String text) {
        String low = text.toLowerCase(java.util.Locale.ROOT);
        return low.contains("deleted") || low.contains("was removed") || low.contains("removed from")
                || low.contains("deletion confirmed") || text.matches("(?s).*[0-9a-f]{32}.*");
    }

    /** The words for every real result, and for what is not one. */
    static void words(Check check) {
        List<String> wrong = new ArrayList<>();
        for (String[] real : REAL) {
            JSONObject value = new JSONObject(real[1]);
            long saved = value.optLong("verified"), handed = value.optLong("cleanup_attempted");
            String status = value.optString("status");
            for (boolean removal : new boolean[]{true, false}) {
                String text = MailboxText.summary(value, removal);
                boolean success = status.equals("verified") || status.equals("partial");
                if ((!removal && (handed > 0 || status.equals("readback_failed")))
                        || (removal && success && handed != saved)) {
                    // A successful page with cleanup must have handed off every confirmed item.
                    if (MailboxText.whole(value, removal) || !text.startsWith("Mailbox result could not be read.")
                            || text.contains("Deletion is unconfirmed") != removal) wrong.add(real[0] + ": read");
                    continue;
                }
                if (removal && status.equals("error") && value.optLong("listed") == 0) {
                    if (!MailboxText.whole(value, true) || !text.contains("Deletion is unconfirmed")
                            || text.contains("Removal attempted") || claims(text)) wrong.add(real[0] + ": " + text);
                    continue;
                }
                boolean counted = saved == 0 || status.equals("save_unconfirmed") || status.equals("readback_failed")
                        || text.contains("Verified " + saved + " of ") || text.contains(saved + " verified and saved before that.");
                boolean stored = !status.equals("save_unconfirmed") && !status.equals("readback_failed");
                boolean removalSaid = handed > 0 ? text.contains("Removal attempted for " + handed + ". Deletion is unconfirmed.")
                        : !text.contains("Removal attempted") && !text.contains("Deletion is unconfirmed")
                        && (saved == 0 || !stored || text.endsWith(removal ? "No removal request was sent." : "No removal requested."))
                        && (!stored || text.contains("No removal was requested") == false);
                if (!MailboxText.whole(value, removal) || claims(text) || !counted || !removalSaid) wrong.add(real[0] + ": " + text);
            }
        }
        check.that(wrong.isEmpty(), "every result line the real mailbox_api writes (" + REAL.length + ") is read, names the copies "
                + "it verified, says a handed-off removal is unconfirmed, and never says anything was deleted", wrong);

        wrong.clear();
        for (String bad : BROKEN) {
            JSONObject value = new JSONObject(bad);
            String selected = MailboxText.summary(value, true), off = MailboxText.summary(value, false);
            if (MailboxText.whole(value, true) || !selected.equals("Mailbox result could not be read. You selected removal. "
                    + "Deletion is unconfirmed. Check Saved messages before trying again.")
                    || !off.equals("Mailbox result could not be read. Review the inbox before trying again.")) {
                wrong.add(bad + " -> " + selected);
            }
        }
        check.that(wrong.isEmpty() && MailboxText.summary(null, true).equals(UNCONFIRMED)
                        && MailboxText.summary(null, false).equals(INTERRUPTED),
                "a result that lacks a field, carries one in the wrong form or contradicts itself (" + BROKEN.length
                        + " injected shapes) shows no count and no removal status of its own: with removal selected the "
                        + "deletion is unconfirmed, and a missing result reads as interrupted", wrong);
    }

    /** The outcome outlives the panel. */
    static void outcomes(Check check) throws Exception {
        for (int mode : new int[]{MessengerHost.TCP, MessengerHost.WIFI}) {
            String name = mode == MessengerHost.TCP ? "TCP" : "Wi-Fi";

            MessengerHost host = checking(mode, true, VERIFIED, HANDED_OFF);
            host.draft = DRAFT;
            host.error = "uncertain";
            boolean during = host.mailboxNote == null && host.busy && host.checkingMailbox();
            finish();
            String shown = host.mailboxNote;
            check.that(during && shown != null && shown.equals(MailboxText.summary(host.mailboxResult, true))
                            && shown.contains("Verified 1 of 1") && shown.contains("Removal attempted for 1. Deletion is unconfirmed.")
                            && !claims(shown) && host.mailboxResult != null && !host.busy && !host.checkingMailbox()
                            && count("mailbox_api.check") == 1 && count("messenger.send") + count("radio_runtime.send")
                            + count("messenger.announce") + count("radio_runtime.announce") == 0
                            && host.draft.equals(DRAFT) && host.error.equals("uncertain"),
                    name + ": a check that completes while its panel is current leaves its real counts as the outcome, with "
                            + "the removal unconfirmed, one engine call, and the draft and the earlier warning untouched", shown);

            // Leaving Messenger: onPause closes the panel, which cancels, then gives up the screen.
            host = checking(mode, true, VERIFIED, HANDED_OFF);
            MessengerHost.Listener first = host.listener;
            host.cancelMailbox();
            Lifecycle.pause(host, first);
            finish();
            String away = host.mailboxNote;
            seen.clear();
            Lifecycle.resume(host, seen::add);
            drain();
            check.that(KNOWN.equals(away) && KNOWN.equals(host.mailboxNote) && host.mailboxResult == null
                            && !host.busy && count("mailbox_api.check") == 1 && seen.contains("resume"),
                    name + ": leaving Messenger or rotating while the node holds the removal request (the engine had saved "
                            + "one copy and handed the removal off) keeps the outcome for the Activity that returns: "
                            + "interrupted, one saved copy, removal attempted, deletion unconfirmed, and no follow-on action", away + " / " + host.mailboxNote);

            // A completion already queued for the main thread when the screen is replaced.
            host = checking(mode, true, VERIFIED, HANDED_OFF);
            first = host.listener;
            release.countDown();
            Runnable queued = Handler.posted.poll(10, TimeUnit.SECONDS);
            host.cancelMailbox();
            Lifecycle.pause(host, first);
            seen.clear();
            Lifecycle.resume(host, seen::add);
            queued.run();
            drain();
            check.that(MailboxText.summary(new JSONObject(VERIFIED), true).equals(host.mailboxNote)
                            && host.mailboxResult == null && seen.contains("mailbox") && count("mailbox_api.check") == 1,
                    name + ": a completion queued before a rotation and delivered to the new Activity (simulated ordering) "
                            + "tells it the outcome the engine established, and offers no action whose consent is gone", host.mailboxNote + " " + seen);

            // Cancel in the Checking dialog, before and after the engine saved anything.
            List<String> wrong = new ArrayList<>();
            for (String[] run : new String[][]{{NOTHING, "off"}, {NOTHING, "on"}, {SAVED_ONLY, "on"}, {HANDED_OFF, "on"}}) {
                boolean removal = run[1].equals("on");
                host = checking(mode, removal, removal ? VERIFIED : KEPT, run[0]);
                host.cancelMailbox();
                finish();
                if (!MailboxText.summary(new JSONObject(run[0]), removal).equals(host.mailboxNote) || host.mailboxResult != null || host.busy
                        || host.checkingMailbox() || count("mailbox_api.check") != 1) wrong.add(run[0] + ": " + host.mailboxNote);
            }
            check.that(wrong.isEmpty(), name + ": Cancel before anything was saved, after a verified save and after the "
                    + "removal handoff ends the check and leaves exactly what the engine reported", wrong);

            // The tap is accepted on the state on screen while the worker already knows the link is gone.
            Python.reply = action -> replies.getOrDefault(action, ONLINE);
            host = session(mode, ONLINE);
            Python.calls.clear();
            replies.put("status", status(false, ""));
            host.poll();
            String tap = host.checkMailbox(host.listener, host.state.optString("address"), PEER, NODE, true, false, 0);
            settle();
            settle();
            String never = host.mailboxNote;
            replies.remove("status");
            drain();
            check.that(tap == null && count("mailbox_api.check") == 0 && MailboxText.NOT_SENT.equals(never)
                            && !never.contains("Deletion") && never.contains("no removal was requested") && host.mailboxResult == null && !host.busy,
                    name + ": a check the worker refuses before it reaches the engine (queued behind a status that reports "
                            + "a disconnect) says that nothing was sent or requested, although removal was selected", never);

            // No result, and results that are not results.
            wrong.clear();
            for (String answer : new String[]{"not json", "", "[]", BROKEN[2], BROKEN[14], "throw"}) {
                Python.reply = action -> {
                    if (!action.equals("check")) return replies.getOrDefault(action, ONLINE);
                    if (answer.equals("throw")) throw new IllegalStateException("scripted engine failure");
                    return answer;
                };
                host = session(mode, ONLINE);
                Python.calls.clear();
                String again = host.checkMailbox(host.listener, host.state.optString("address"), PEER, NODE, true, false, 0);
                if (again != null) throw new AssertionError(again);
                settle();
                drain();
                String expect = answer.startsWith("{") ? "Mailbox result could not be read. You selected removal. Deletion is "
                        + "unconfirmed. Check Saved messages before trying again." : UNCONFIRMED;
                if (!expect.equals(host.mailboxNote) || host.busy || host.checkingMailbox() || count("mailbox_api.check") != 1) {
                    wrong.add(answer + ": " + host.mailboxNote);
                }
            }
            check.that(wrong.isEmpty(), name + ": an engine call that fails, answers nothing readable or answers a malformed "
                    + "result ends the check with the deletion unconfirmed and no count", wrong);

            // Storage: the engine could not confirm a save or read it back.
            host = checking(mode, true, REAL[12][1], HANDED_OFF);
            finish();
            String unsaved = host.mailboxNote;
            if (!host.acknowledgeMailbox(host.listener, host.mailboxOutcome)) throw new AssertionError("save result");
            check(host, PEER, true, REAL[13][1], HANDED_OFF);
            finish();
            check.that(unsaved.contains("Could not confirm a mailbox save. No removal was requested.")
                            && host.mailboxNote.contains("Could not confirm saved messages. No removal was requested.")
                            && !claims(unsaved) && !claims(host.mailboxNote) && !host.mailboxNote.contains("Removal attempted"),
                    name + ": a save the engine could not confirm, or could not read back before removal, is reported as "
                            + "such, with no removal requested", unsaved + " / " + host.mailboxNote);

            // Next page: its own review and tap, and the engine's answer when the continuation is gone.
            host = checking(mode, false, PAGE, NOTHING);
            Object firstGrant = Python.args[4];
            finish();
            boolean offered = host.mailboxResult.optBoolean("more") && host.mailboxNote.contains("Verified 3 of 3");
            if (!host.acknowledgeMailbox(host.listener, host.mailboxOutcome)) throw new AssertionError("Next page");
            Object[][] page = new Object[1][];
            Python.reply = action -> {
                if (!action.equals("check")) return replies.getOrDefault(action, ONLINE);
                page[0] = Python.args;  // A later status call replaces Python.args.
                return REAL[19][1];
            };
            Python.calls.clear();
            String next = host.checkMailbox(host.listener, host.state.optString("address"), PEER, NODE, false, true, 0);
            boolean cleared = host.mailboxNote == null && host.mailboxResult == null;
            settle();
            drain();
            check.that(offered && next == null && cleared && Boolean.TRUE.equals(page[0][5]) && page[0][4] != firstGrant
                            && count("mailbox_api.check") == 1 && !host.mailboxResult.optBoolean("more")
                            && host.mailboxNote.equals("That next page is no longer available. Nothing was requested. "
                            + "Start a new check."),
                    name + ": Next page acknowledges the earlier outcome and needs another tap with its own grant. "
                            + "A continuation the engine no longer holds reads as nothing requested",
                    host.mailboxNote);

            // Another check after an interrupted one: new sender, removal left off.
            host = checking(mode, true, VERIFIED, HANDED_OFF);
            Object old = Python.args[4];
            host.cancelMailbox();
            finish();
            boolean kept = KNOWN.equals(host.mailboxNote);
            if (!host.acknowledgeMailbox(host.listener, host.mailboxOutcome)) throw new AssertionError("OK");
            check(host, OTHER, false, PAGE, NOTHING);
            Object[] args = Python.args;
            boolean fresh = host.mailboxNote == null && args[1].equals(OTHER) && args[2].equals(NODE)
                    && Boolean.FALSE.equals(args[3]) && Boolean.FALSE.equals(args[5]) && args[4] != old
                    && !((MessengerHost.MailboxGrant) old).allowed() && ((MessengerHost.MailboxGrant) args[4]).allowed();
            finish();
            check.that(kept && fresh && count("mailbox_api.check") == 1 && host.mailboxNote.contains("Verified 3 of 3")
                            && host.mailboxNote.contains("No removal requested.") && host.mailboxResult.optBoolean("more"),
                    name + ": the next check after an interrupted one carries only what its own review chose: the new "
                            + "sender, removal off, no continuation and a new grant, while the old grant stays refused",
                    java.util.Arrays.toString(args) + " " + host.mailboxNote);

            // Taps the host refuses: a second one during a check, another profile, a restarted link, an Activity
            // that is not the one on screen, a sender that is the profile itself.
            host = checking(mode, true, VERIFIED, HANDED_OFF);
            String address = host.state.optString("address");
            String second = host.checkMailbox(host.listener, address, OTHER, NODE, false, false, 0);
            host.cancelMailbox();
            finish();
            String before = host.mailboxNote;
            Python.calls.clear();
            String[] refused = {second, host.checkMailbox(host.listener, OTHER, PEER, NODE, true, false, 0),
                    host.checkMailbox(host.listener, address, PEER, NODE, true, false, 1),
                    host.checkMailbox(event -> { }, address, PEER, NODE, true, false, 0),
                    host.checkMailbox(host.listener, address, address, NODE, true, false, 0)};
            drain();
            check.that(!java.util.Arrays.asList(refused).contains(null) && KNOWN.equals(before)
                            && before.equals(host.mailboxNote) && count("mailbox_api.check") == 0 && !host.busy
                            && !host.checkingMailbox(),
                    name + ": a second tap during a check, and a tap for another profile, a restarted link, an Activity "
                            + "that is not on screen or a sender equal to the profile, are refused, reach no engine and "
                            + "leave the unacknowledged outcome in place", java.util.Arrays.toString(refused) + " " + host.mailboxNote);
        }
    }

    /** Simulate the same button being delivered late, both after rotation and after another result. */
    static void acknowledgements(Check check) throws Exception {
        MessengerHost host = checking(MessengerHost.TCP, true, VERIFIED, HANDED_OFF);
        release.countDown();
        Runnable completed = Handler.posted.poll(5, TimeUnit.SECONDS);
        if (completed == null) throw new AssertionError("no completion");
        completed.run();
        drain();
        String shown = host.mailboxNote;
        long first = host.mailboxOutcome;
        MessengerHost.Listener before = host.listener;
        host.cancelMailbox(); // onPause dismisses the result panel without acknowledging it.
        Lifecycle.pause(host, before);
        boolean paused = !host.acknowledgeMailbox(before, first);
        Lifecycle.resume(host, seen::add);
        Python.calls.clear();
        String refused = host.checkMailbox(host.listener, host.state.optString("address"), PEER, NODE, true, false, 0);
        check.that(paused && refused != null && !host.acknowledgeMailbox(before, first)
                        && shown.equals(host.mailboxNote) && host.mailboxResult == null && !host.checkingMailbox()
                        && count("mailbox_api.check") == 0 && host.acknowledgeMailbox(host.listener, first)
                        && !host.acknowledgeMailbox(host.listener, first),
                "a valid new check and a late callback from a paused or replaced Activity cannot consume the unread result",
                refused);
        if (refused == null) { drain(); return; }

        check(host, PEER, true, VERIFIED, HANDED_OFF);
        completed.run(); // replay of the previous worker callback while a new check owns the grant
        boolean pending = host.checkingMailbox() && host.busy && host.mailboxNote == null;
        finish();
        long second = host.mailboxOutcome;
        completed.run();
        check.that(pending && first != second && !host.acknowledgeMailbox(host.listener, first)
                        && shown.equals(host.mailboxNote) && host.mailboxOutcome == second && host.mailboxResult != null
                        && host.acknowledgeMailbox(host.listener, second) && host.mailboxNote == null
                        && host.mailboxResult == null && count("mailbox_api.check") == 1,
                "a replayed completion and an earlier button cannot clear a later result with identical text",
                host.mailboxNote);
    }

    /** A lost or blocked Wi-Fi connection ends the consent, whatever the engine then reports. */
    static void wifi(Check check) throws Exception {
        ConnectivityManager manager = ConnectivityManager.shared;
        List<String> wrong = new ArrayList<>();
        for (String event : new String[]{"lost", "blocked"}) {
            for (boolean removal : new boolean[]{true, false}) {
                MessengerHost host = checking(MessengerHost.WIFI, removal, removal ? VERIFIED : KEPT, removal ? HANDED_OFF : SAVED_ONLY);
                ConnectivityManager.NetworkCallback callback = manager.callbacks.get(manager.callbacks.size() - 1);
                if (event.equals("lost")) callback.onLost(manager.networks.get(0));
                else {
                    callback.onBlockedStatusChanged(manager.networks.get(0), true);
                    callback.onBlockedStatusChanged(manager.networks.get(0), false);
                }
                finish();
                String shown = host.mailboxNote;
                // The link comes back and the panel, no longer current, is closed by the next status.
                host.cancelMailbox();
                if (!MailboxText.summary(new JSONObject(removal ? HANDED_OFF : SAVED_ONLY), removal).equals(shown) || !shown.equals(host.mailboxNote)
                        || host.mailboxResult != null || host.busy) wrong.add(event + " removal " + removal + ": " + shown);
            }
        }
        check.that(wrong.isEmpty(), "Wi-Fi lost or briefly blocked while the node holds the request: the outcome reads "
                + "interrupted with the one copy the engine had saved, and it is still there after the restored link has "
                + "closed the panel", wrong);
    }

    /** The display stays on for an active check or deposit in the foreground, and for nothing else. */
    static void hold(Check check) throws Exception {
        List<String> wrong = new ArrayList<>();
        for (String end : new String[]{"finish", "cancel", "pause", "stop", "lost", "hung"}) {
            Handler.delayed.clear();
            boolean lost = end.equals("lost");
            MessengerHost idle = session(lost ? MessengerHost.WIFI : MessengerHost.TCP, ONLINE);
            if (idle.mailboxHold()) wrong.add("idle");
            MessengerHost host = check(idle, PEER, false, KEPT, NOTHING);
            if (!host.mailboxHold()) wrong.add(end + ": not held");
            List<Boolean> told = new ArrayList<>();
            MessengerHost.Listener page = host.listener;
            host.listener = event -> told.add(host.mailboxHold());
            if (end.equals("finish")) finish();
            if (end.equals("cancel")) host.cancelMailbox();
            if (end.equals("pause")) Lifecycle.pause(host, host.listener);
            if (end.equals("stop")) { host.foreground = true; host.stop(); }
            if (lost) ConnectivityManager.shared.callbacks.get(ConnectivityManager.shared.callbacks.size() - 1)
                    .onLost(ConnectivityManager.shared.networks.get(0));
            if (end.equals("hung")) android.os.SystemClock.offset += 180000;
            if (host.mailboxHold()) wrong.add(end + ": still held");
            // Nobody has to touch the screen. The host's own watch tells the Activity to let go.
            if (end.equals("cancel") || end.equals("hung")) {
                android.os.SystemClock.offset += 1000;
                for (Runnable due : new ArrayList<>(Handler.delayed)) { Handler.delayed.remove(due); due.run(); }
                if (told.isEmpty() || told.get(told.size() - 1)) wrong.add(end + ": the Activity was not told");
            }
            if (!end.equals("finish")) finish();
            host.listener = page;
        }
        check.that(wrong.isEmpty(), "the display is held on for an active mailbox operation only, and let go when it finishes, "
                + "is cancelled, loses its network, is paused or stopped, or gets no answer for three minutes", wrong);
    }

    /** Stop closes the app. Whatever nobody has acknowledged is said first. */
    static void stop(Check check) throws Exception {
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        MessengerHost host = checking(MessengerHost.TCP, true, VERIFIED, HANDED_OFF);
        host.stop();
        release.countDown();
        settle();
        settle();
        String during = host.stopWarning;

        host = checking(MessengerHost.TCP, true, VERIFIED, HANDED_OFF);
        finish();
        host.stop();
        settle();
        String unread = host.stopWarning;

        host = checking(MessengerHost.TCP, true, VERIFIED, HANDED_OFF);
        finish();
        if (!host.acknowledgeMailbox(host.listener, host.mailboxOutcome)) throw new AssertionError("Inbox");
        host.stop();
        settle();
        String read = host.stopWarning;

        host = session(MessengerHost.TCP, ONLINE);
        host.stop();
        settle();
        check.that(("Last mailbox check: " + KNOWN).equals(during) && unread != null
                        && unread.startsWith("Last mailbox check: Verified 1 of 1")
                        && unread.contains("Removal attempted for 1. Deletion is unconfirmed.") && !claims(unread)
                        && read == null && host.stopWarning == null && host.state == null,
                "Stop during a check, or with its outcome not yet acknowledged, shows that outcome before the app closes. "
                        + "An acknowledged outcome and a session without a check add nothing", during + " / " + unread + " / " + read);
    }

    public static void main(String[] args) {
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try {
            Build.VERSION.SDK_INT = 34;
            Check check = new Check("MailboxFlow");
            words(check);
            outcomes(check);
            acknowledgements(check);
            wifi(check);
            stop(check);
            hold(check);
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
