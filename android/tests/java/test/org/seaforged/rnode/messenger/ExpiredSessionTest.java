package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.DraftKeeperTest.OWN;
import static org.seaforged.rnode.messenger.DraftKeeperTest.READY;
import static org.seaforged.rnode.messenger.DraftKeeperTest.STRANGER;
import static org.seaforged.rnode.messenger.DraftKeeperTest.TEXT;
import static org.seaforged.rnode.messenger.DraftKeeperTest.ask;
import static org.seaforged.rnode.messenger.DraftKeeperTest.empty;
import static org.seaforged.rnode.messenger.DraftKeeperTest.engineActions;
import static org.seaforged.rnode.messenger.DraftKeeperTest.folder;
import static org.seaforged.rnode.messenger.DraftKeeperTest.keep;
import static org.seaforged.rnode.messenger.DraftKeeperTest.record;
import static org.seaforged.rnode.messenger.DraftKeeperTest.resume;
import static org.seaforged.rnode.messenger.DraftKeeperTest.rotate;
import static org.seaforged.rnode.messenger.DraftKeeperTest.stored;
import static org.seaforged.rnode.messenger.DraftKeeperTest.wipe;
import static org.seaforged.rnode.messenger.MessengerHostTest.DRAFT;
import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.session;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.started;
import static org.seaforged.rnode.messenger.MessengerHostTest.status;
import static org.seaforged.rnode.messenger.MessengerHostTest.untouched;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ACTIVITY;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.FAILED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.OVER;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.PARTIAL;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.RETRYING;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.away;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.elapse;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.off;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.radio;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.stops;

import android.content.Context;
import android.net.Network;
import android.os.Build;
import android.os.Handler;
import android.os.SystemClock;
import com.chaquo.python.Python;
import java.io.File;
import java.util.Arrays;
import java.util.List;

/**
 * A direct radio session that ended while the phone slept, as the S20 repeat in TESTING.md found it:
 * one earlier restoration, a 720 s gap, light idle sampled, then a retry window that expired with no
 * attempt and no service left. The real MessengerHost, SessionService and DraftKeeper run against
 * the scripted engine of MessengerHostTest. The test thread plays the Android main thread and makes
 * the calls MainActivity makes. A cancelled dialog is a call that is never made.
 *
 * No Activity, dialog, phone, radio, node or network exists here. The sleep is a moved clock. The
 * screen itself, Android's own Doze and a real reconnect need the handset. Synthetic data only.
 */
public final class ExpiredSessionTest {
    /** The engine's own reasons. radio_runtime writes the first when its window passes untried. */
    static final String MISSED = "Reconnect window expired before any attempt.",
            TRIED = "Reconnect ended after 6 unsuccessful attempts.",
            BOARD = "Different RNode detected. No radio settings sent.";
    static final String LOST = "The radio link was lost.", REFUSED = WifiRouteTest.REFUSED,
            STANDBY = "Radio off not confirmed. Check standby on the board before leaving it.",
            UNCONFIRMED = "{\"ok\":true,\"standby_confirmed\":false}",
            HISTORY = "Link restored once this session. About 12 min without a local radio check. Reception was not continuous.",
            IDLE = "Light idle observed. Idle during gaps is unknown.";
    /** Every word the inbox shows for the S20 case. A change of wording is a change here. */
    static final String NOTICE = "This radio session has ended. " + MISSED
            + " Check standby on the board. Tap How to reconnect for the steps.";

    /** What the engine's traffic() reports once a link was restored. Radio details reads these. */
    static String past(long restoredAt) {
        return ",\"stamp\":\"ready\",\"tx_bytes\":310,\"rx_bytes\":96,\"rx_frames\":4,\"reconnects\":1,\"restored_at_ms\":"
                + restoredAt + ",\"recovery_ms\":3000,\"link_gap_ms\":720000,\"reconnect_attempts\":0";
    }

    static String restored(String past) { return status(true, past + ",\"reconnecting\":false,\"reconnect_error\":\"\""); }

    static String ended(String past, String reason) {
        return status(false, past + ",\"reconnecting\":false,\"reconnect_error\":\"" + reason + "\"");
    }

    /** No status but the scripted one reached the engine: no send, announce, mailbox check, start or shutdown. */
    static boolean onlyStatus() { return Python.calls.stream().allMatch("radio_runtime.status"::equals); }

    static boolean drafted(MessengerHost host) {
        return host.composing && DRAFT.equals(host.draft) && PEER.equals(host.recipient);
    }

    /**
     * The S20 case up to the moment the user returns: Wi-Fi, both background switches on, a draft in
     * the editor, the link restored once while away with light idle sampled, then deep sleep. The
     * engine answers with the ended status only when something asks.
     */
    static MessengerHost slept(String reason) throws InterruptedException {
        MessengerHost host = away(true);
        String past = past(SystemClock.elapsedRealtime());
        replies.put("status", restored(past));
        host.power.lightIdle = true;
        elapse();
        host.power.lightIdle = false;
        settle();
        if (host.endedReason() != null || !host.retryInBackground() || !host.keepRunning) throw new AssertionError(host.error);
        SystemClock.offset += 1456000;  // Inject a terminal engine reply to test UI behavior, independent of the retry policy.
        replies.put("status", ended(past, reason));
        Context.services.clear();
        Python.calls.clear();
        return host;
    }

    /** The user opens Messenger again: the Activity resumes and asks for a status. */
    static MessengerHost returned(String reason) throws InterruptedException {
        MessengerHost host = slept(reason);
        Lifecycle.resume(host, ACTIVITY);
        host.poll();
        settle();
        return host;
    }

    static void terminal(Check check) throws InterruptedException {
        MessengerHost host = slept(MISSED);
        check.that(host.endedReason() == null && !host.linkCurrent() && host.state.optBoolean("connected")
                        && !host.powerSummary().contains("Not connected")
                        && HISTORY.equals(Ux.linkHistory(1, 720000, host.endedReason() != null)),
                "asleep after a restored link, nothing has reported an ending yet and the history reads as before",
                host.powerSummary());

        Lifecycle.resume(host, ACTIVITY);
        host.poll();
        settle();
        String reason = host.endedReason();
        check.that(MISSED.equals(reason) && OVER.equals(host.error) && host.statusError == null && host.retryNote == null
                        && NOTICE.equals(Ux.sessionEnded(reason)),
                "the expired window is shown as an ended session, in the engine's words and with the way on", host.error);
        check.that(off(host) && host.wifiWakeGrant() == 0 && !host.canReconnect() && onlyStatus()
                        && Context.services.equals(List.of("stop SessionService")),
                "the ended session owns no service, no retry grant and no wake grant, and nothing restarts one",
                Context.services + " " + Python.calls);
        String details = host.powerSummary();
        check.that(host.state.optLong("rx_frames") == 4 && host.state.optLong("tx_bytes") == 310
                        && host.state.optLong("reconnects") == 1 && host.state.optLong("link_gap_ms") == 720000
                        && IDLE.equals(host.wifiIdleSummary()) && host.powerHint().contains("Check for missed messages before resending")
                        && details.matches("(?s).*\nLast local recovery 14\\d\\d s ago, 3 s after detection\\. "
                                + "The link ended after that\\. Not connected now\\."),
                "Radio details keeps its counters, the gap, the idle sample and the last recovery, and says that recovery is the past",
                details + " / " + host.wifiIdleSummary());
        check.that(("Not connected now. " + HISTORY).equals(Ux.linkHistory(1, 720000, reason != null)),
                "the inbox history line cannot be read as a link that is restored now", Ux.linkHistory(1, 720000, true));
        check.that(drafted(host) && !host.busy && !host.stopping && host.mailboxNote == null,
                "the draft in the editor is exactly as typed", host.draft);
    }

    /** Everything that could act by itself, or on a tap left over from before the sleep, refuses. */
    static void nothingAutomatic(Check check) throws InterruptedException {
        MessengerHost host = returned(MISSED);
        // Time on screen and away again, more statuses, another long sleep.
        for (int round = 0; round < 3; round++) {
            poll(host, replies.get("status"));
            elapse();
            Lifecycle.pause(host, ACTIVITY);
            elapse();
            SystemClock.offset += 600000;
            Lifecycle.resume(host, ACTIVITY);
        }
        check.that(MISSED.equals(host.endedReason()) && OVER.equals(host.error) && onlyStatus() && count("radio_runtime.status") == 4
                        && stops() == 1 && Context.services.size() == 1 && Handler.delayed.isEmpty() && drafted(host),
                "an ended session stays ended: no timer, poll while away, service or repeated notice follows",
                host.error + " " + Context.services + " " + Python.calls);

        Network joined = WifiRouteTest.wifi();
        WifiRouteTest.connected(joined);
        Python.calls.clear();
        Context.services.clear();
        MessengerHostTest.events.clear();
        String send = host.send(PEER, DRAFT), announce = host.announce(), approve = host.approveWifi(joined),
                mailbox = host.checkMailbox(host.listener, OWN, PEER, MailboxFlowTest.NODE, true, false, 0);
        boolean retry = host.canEnableBackgroundRetry() || host.enableBackgroundRetry();
        String keep = host.keepRunning(true);
        check.that(LOST.equals(send) && LOST.equals(announce) && LOST.equals(mailbox) && LOST.equals(keep) && !retry
                        && REFUSED.equals(approve) && host.wifiResume() == null && !host.bindWifi(7) && !host.canReconnect()
                        && host.wifiWakeGrant() == 0 && !host.keepRunning && !host.checkingMailbox()
                        && Python.calls.isEmpty() && Context.services.isEmpty() && untouched(host, PEER),
                "no tap sends, announces, fetches, approves the network Android has now, or switches the service or retries back on",
                send + " / " + mailbox + " / " + approve + " / " + keep + " " + Python.calls + Context.services);
    }

    /** The Stop dialog is opened and cancelled, then used. Then the reopened app, whose approval is cancelled. */
    static void cancellation(Check check) throws Exception {
        File folder = folder();
        DraftKeeper keeper = new DraftKeeper(folder);
        MessengerHost host = returned(MISSED);
        Python.calls.clear();
        Context.services.clear();
        DraftKeeper.Shown consent = keeper.consent(host, host.listener);
        String dialog = Ux.reconnectSteps(true) + Ux.stopDraft(keeper.keepIssue(host), host.draftRecipient.sendUnknown());
        // Cancel: no call follows.
        check.that(consent != null && dialog.contains("Keep draft and stop stores") && dialog.contains("Cancel returns to it")
                        && MISSED.equals(host.endedReason()) && OVER.equals(host.error) && host.state != null && !host.stopping
                        && stored(folder).isEmpty() && drafted(host) && Python.calls.isEmpty() && Context.services.isEmpty(),
                "opening and cancelling the Stop dialog changes nothing: session, notice, draft and storage stay", dialog);

        replies.put("shutdown", UNCONFIRMED);
        String kept = keep(keeper, host);
        host.stop();
        boolean latched = host.stopping && !host.canReconnect() && !host.bindWifi(8);
        settle();
        check.that(kept == null && latched && stored(folder).equals(List.of("kept-draft")) && STANDBY.equals(host.stopWarning)
                        && host.state == null && count("radio_runtime.shutdown") == 1 && Python.calls.size() == 1
                        && Context.services.isEmpty(),
                "the same route still works after Cancel: Keep draft and stop stores the draft, shuts down once "
                        + "and shows the standby warning before the app closes", host.stopWarning + " " + Python.calls);

        // Reopened: the setup screen of a new process. Start radio shows the approval dialog. The user cancels it.
        MessengerHost next = WifiRouteTest.setup();
        WifiRouteTest.connected(WifiRouteTest.wifi());
        WifiRouteTest.start(next, true);
        check.that(WifiRouteTest.idle(next) && !next.bindWifi(9) && !next.canReconnect() && !next.keepRunning
                        && !next.retryInBackground() && next.wifiWakeGrant() == 0 && next.mailboxNote == null
                        && next.endedReason() == null && keeper.stored(),
                "after reopening nothing carries over: a cancelled Wi-Fi approval dials nothing and no service or grant exists",
                Python.calls);
        wipe(folder);
    }

    static void rotation(Check check) throws Exception {
        File folder = folder();
        DraftKeeper keeper = new DraftKeeper(folder);
        MessengerHost host = returned(MISSED);
        Python.calls.clear();
        Context.services.clear();
        // The Stop dialog is open when the screen rotates. Its tap arrives late, at the new Activity's host.
        DraftKeeper.Shown shown = keeper.consent(host, host.listener);
        rotate(host);
        String late = keeper.keep(host, shown);
        check.that(DraftKeeper.CHANGED.equals(late) && stored(folder).isEmpty() && MISSED.equals(host.endedReason())
                        && NOTICE.equals(Ux.sessionEnded(host.endedReason())) && OVER.equals(host.error) && drafted(host)
                        && !host.keepRunning && Python.calls.isEmpty() && Context.services.isEmpty() && Handler.delayed.isEmpty(),
                "after a rotation the ended notice and draft are the same, and the old dialog's Keep stores nothing", late);
        String again = keep(keeper, host);
        check.that(again == null && stored(folder).equals(List.of("kept-draft")) && drafted(host),
                "the dialog the new Activity opens keeps the draft", again);
        wipe(folder);
    }

    /** Dialogs opened while the link was up or retrying, tapped after the session ended. */
    static void staleDialogs(Check check) throws Exception {
        String over = radio(false, false, MISSED);
        Network approved = WifiRouteTest.wifi(), rejoined = WifiRouteTest.wifi();
        MessengerHost host = WifiRouteTest.online(approved, true);
        poll(host, RETRYING);
        WifiRouteTest.connected(rejoined);
        WifiRoute offer = host.wifiResume();  // "Use this Wi-Fi network?" is on screen.
        poll(host, over);
        String late = offer == null ? null : host.approveWifi(offer.network);
        check.that(offer != null && rejoined.equals(offer.network) && REFUSED.equals(late) && host.wifiResume() == null
                        && !host.bindWifi(60) && !host.canReconnect() && MISSED.equals(host.endedReason()) && untouched(host, PEER),
                "an approval dialog opened while retrying approves nothing once the window has expired", late);

        File folder = folder();
        DraftKeeper keeper = new DraftKeeper(folder);
        DraftKeeperTest.keepOne(folder, TEXT);
        byte[] good = record(folder);
        host = DraftKeeperTest.open(MessengerHost.WIFI);
        DraftKeeper.Shown kept = ask(keeper, host);  // "Kept draft" with Resume is on screen.
        poll(host, over);
        String resumed = keeper.resume(host, kept);
        DraftKeeper.Shown now = ask(keeper, host);
        check.that(kept.kind == READY && (LOST + " The kept draft stays stored.").equals(resumed) && now.kind == DraftKeeper.LOCKED
                        && LOST.equals(now.why) && empty(host) && Arrays.equals(good, record(folder)) && engineActions() == 0,
                "a Kept draft dialog opened while Online resumes nothing after the session ends, and the stored draft stays",
                resumed);
        wipe(folder);

        // "Stop messaging?" opened while the link was retrying. The session ends before Keep draft and stop is tapped.
        folder = folder();
        keeper = new DraftKeeper(folder);
        host = DraftKeeperTest.open(MessengerHost.WIFI);
        DraftKeeperTest.write(host, TEXT);
        poll(host, RETRYING);
        DraftKeeper.Shown stop = keeper.consent(host, host.listener);
        poll(host, over);
        String saved = keeper.keep(host, stop);
        check.that(saved == null && stored(folder).equals(List.of("kept-draft")) && DraftKeeperTest.typed(host, TEXT),
                "a Stop dialog opened before the ending still keeps exactly the draft it described", saved);
        wipe(folder);
    }

    /** The moment of expiry, and every status that is not one. */
    static void expiration(Check check) throws InterruptedException {
        MessengerHost host = away(true);
        replies.put("status", RETRYING);
        elapse();
        settle();
        boolean retrying = host.endedReason() == null && host.keepRunning && host.retryInBackground() && stops() == 0;
        replies.put("status", radio(false, false, TRIED));
        elapse();
        settle();
        String notice = Ux.sessionEnded(host.endedReason());
        check.that(retrying && TRIED.equals(host.endedReason()) && off(host) && OVER.equals(host.error)
                        && notice.contains(TRIED + " Check standby on the board") && !notice.contains("asleep")
                        && !notice.contains("two minutes"),
                "a retrying link keeps its service and is not called ended. Expiry while away ends the service once, "
                        + "and unsuccessful attempts are not explained as a missed window", notice);
        poll(host, FAILED);
        boolean unknown = host.statusError != null && TRIED.equals(host.endedReason());
        poll(host, "{\"ok\":true}");
        check.that(unknown && host.statusError != null && TRIED.equals(host.endedReason()) && stops() == 1,
                "a failed or incomplete status after the ending does not bring the session back", host.statusError);

        MessengerHost partial = session(MessengerHost.WIFI, SessionOwnershipTest.ONLINE, true);
        poll(partial, PARTIAL);
        MessengerHost tcp = session(MessengerHost.TCP, status(false, ",\"reconnecting\":false"));
        MessengerHost ble = LinkStatusTest.online(MessengerHost.BLE, true);
        poll(ble, radio(false, false, ""));
        check.that(partial.endedReason() == null && tcp.endedReason() == null && "Radio link lost.".equals(ble.endedReason()),
                "a status without the retry field proves no ending, a TCP session has none, and an ending without "
                        + "a reason still has words", partial.endedReason() + " / " + tcp.endedReason() + " / " + ble.endedReason());
    }

    /** Another board answers, or the engine names another profile. Then a reopened app on each identity. */
    static void boardOrProfile(Check check) throws Exception {
        MessengerHost host = returned(BOARD);
        String notice = Ux.sessionEnded(host.endedReason());
        Network other = WifiRouteTest.wifi();
        WifiRouteTest.connected(other);
        check.that(BOARD.equals(host.endedReason()) && notice.contains(BOARD) && !notice.contains("asleep")
                        && REFUSED.equals(host.approveWifi(other)) && !host.bindWifi(11) && drafted(host),
                "a different board ends the session in the engine's words, with no retry and no approval offered", notice);
        poll(host, replies.get("status").replace(OWN, STRANGER));
        check.that(MessengerHost.IDENTITY.equals(host.statusError) && BOARD.equals(host.endedReason())
                        && OWN.equals(host.state.optString("address")) && drafted(host) && !host.keepRunning,
                "a status naming another identity is refused, and the ended session and its draft stay as they were",
                host.statusError);

        // An unconfirmed send, then the ending, then Keep draft and stop.
        File folder = folder();
        DraftKeeper keeper = new DraftKeeper(folder);
        host = DraftKeeperTest.open(MessengerHost.WIFI);
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        started(host);
        host.composing = true;
        host.recipient = PEER;
        host.draft = TEXT;
        host.draftRecipient.observe(PEER, TEXT);
        replies.put("send", "not JSON");
        host.send(PEER, TEXT);
        settle();
        String warning = host.error;
        poll(host, radio(false, false, MISSED));
        boolean both = (warning + "\n\n" + OVER).equals(host.error);
        rotate(host);
        poll(host, radio(false, false, MISSED));
        String dialog = Ux.stopDraft(keeper.keepIssue(host), host.draftRecipient.sendUnknown());
        boolean kept = keep(keeper, host) == null;
        replies.put("shutdown", UNCONFIRMED);
        host.stop();
        settle();
        check.that(warning.startsWith("Send result unknown") && both && kept && dialog.contains("could not confirm an earlier send")
                        && STANDBY.equals(host.stopWarning) && count("radio_runtime.send") == 1
                        && stored(folder).equals(List.of("kept-draft")),
                "an unconfirmed send survives the ending: it is sent once, its warning is in the Stop dialog and goes "
                        + "with the kept draft, and Stop still warns about standby", host.stopWarning + " " + Python.calls);
        byte[] good = record(folder);

        MessengerHost stranger = session(MessengerHost.WIFI, SessionOwnershipTest.ONLINE.replace(OWN, STRANGER));
        DraftKeeperTest.clear(stranger);
        Python.calls.clear();
        DraftKeeper.Shown offer = ask(keeper, stranger);
        check.that(offer.kind == DraftKeeper.OTHER && DraftKeeper.CHANGED.equals(keeper.resume(stranger, offer))
                        && empty(stranger) && Arrays.equals(good, record(folder)),
                "reconnecting with a different profile gets no Resume, and the kept draft stays stored", offer.kind);

        MessengerHost same = DraftKeeperTest.open(MessengerHost.WIFI);
        String back = resume(keeper, same);
        String prompt = same.draftRecipient.sendPrompt(PEER);
        check.that(back == null && TEXT.equals(same.draft) && PEER.equals(same.recipient) && same.draftRecipient.sendUnknown()
                        && prompt != null && prompt.contains("Sending again may create a duplicate") && !same.composing
                        && engineActions() == 0 && stored(folder).isEmpty(),
                "reconnecting with the same profile resumes the draft with its duplicate warning, and nothing is sent", back);
        wipe(folder);
    }

    /** A mailbox outcome nobody acknowledged before the session ended. */
    static void unread(Check check) throws Exception {
        try {
            String over = radio(false, false, MISSED);
            MessengerHost host = MailboxFlowTest.checking(MessengerHost.WIFI, true, MailboxFlowTest.VERIFIED, MailboxFlowTest.HANDED_OFF);
            MailboxFlowTest.finish();
            String note = host.mailboxNote;
            long outcome = host.mailboxOutcome;
            poll(host, over);
            rotate(host);
            poll(host, over);
            String again = host.checkMailbox(host.listener, OWN, PEER, MailboxFlowTest.NODE, true, false, 0);
            boolean waiting = note != null && note.startsWith("Verified 1 of 1") && note.equals(host.mailboxNote)
                    && outcome == host.mailboxOutcome && MISSED.equals(host.endedReason()) && LOST.equals(again)
                    && count("mailbox_api.check") == 1;
            replies.put("shutdown", UNCONFIRMED);
            host.stop();
            settle();
            check.that(waiting && (STANDBY + "\n\nLast mailbox check: " + note).equals(host.stopWarning),
                    "an unacknowledged mailbox outcome outlives the ending and a rotation, no new check starts, "
                            + "and Stop shows it after the standby warning", host.stopWarning);

            host = MailboxFlowTest.checking(MessengerHost.WIFI, true, MailboxFlowTest.VERIFIED, MailboxFlowTest.HANDED_OFF);
            MailboxFlowTest.finish();
            poll(host, over);
            boolean read = host.acknowledgeMailbox(host.listener, host.mailboxOutcome);
            host.stop();
            settle();
            check.that(read && host.mailboxNote == null && STANDBY.equals(host.stopWarning),
                    "the outcome can still be acknowledged in the ended session, and Stop then shows the standby warning alone",
                    host.stopWarning);
        } finally {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
        }
    }

    static void words(Check check) {
        String wifi = Ux.reconnectSteps(true), ble = Ux.reconnectSteps(false);
        String[] order = {"1. Choose a Stop option", "Read any warnings", "check standby on the board.",
                "2. Reopen Messenger.", "Join the RNode network in Android settings.",
                "choose RNode over Wi-Fi", "local IPv4 address", "3. Enter the permitted frequency in Hz",
                "match the radio settings", "confirm antenna and authorization", "tap Start radio.",
                "Approve only the RNode network you joined.", "4. Keep Messenger open until Online.",
                "local radio link only", "tap Check mailbox", "verify the addresses",
                "need to announce again.", "No automatic fetch or resend. Pending messages may not arrive."};
        int at = 0;
        boolean ordered = true;
        for (String step : order) {
            int found = wifi.indexOf(step, at);
            ordered &= found >= at;
            at = Math.max(found, at);
        }
        check.that(ordered, "the Wi-Fi steps cover a fresh launch with no saved radio setup", wifi);
        check.that(!ble.contains("Wi-Fi") && !ble.contains("IPv4") && !ble.contains("Approve only")
                        && ble.contains("choose Paired RNode over Bluetooth LE and select your paired board.")
                        && ble.contains("Enter the permitted frequency in Hz, match the radio settings, confirm antenna and authorization, then tap Start radio.")
                        && ble.substring(ble.indexOf("4. ")).equals(wifi.substring(wifi.indexOf("4. "))),
                "the Bluetooth steps select a paired board before confirming its radio settings", ble);
        // No sentence may promise what only the user, the contact or the node can do.
        String all = wifi + " " + ble + " " + Ux.sessionEnded(MISSED) + " " + Ux.sessionEnded(TRIED) + " " + Ux.linkHistory(1, 720000, true);
        check.that(!all.matches("(?is).*\\b(delivered|will reconnect|reconnects automatically|will fetch|will resend|"
                        + "will retry|is reachable|restored now|safe to resend)\\b.*")
                        && Ux.sessionEnded(MISSED).length() <= 420 && wifi.length() <= 900
                        && "How to reconnect".equals(Ux.RECONNECT) && Ux.sessionEnded(TRIED).contains("Tap " + Ux.RECONNECT + " for the steps"),
                "no wording promises a reconnect, a fetch, a resend or a delivery, the inbox notice stays short, "
                        + "and it names the control it points to", all.length());
        check.that(Ux.linkHistory(0, 0, true) == null && Ux.linkHistory(1, 720000, false).equals(HISTORY)
                        && Ux.linkHistory(0, 130000, true).equals(Ux.linkHistory(0, 130000))
                        && Ux.linkHistory(2, 45400, true).startsWith("Not connected now. Link restored 2 times this session."),
                "only a restored link gets the ended wording. A gap alone, or a live session, reads as before",
                Ux.linkHistory(0, 130000, true));
    }

    public static void main(String[] args) {
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        long clock = SystemClock.offset;
        try {
            Build.VERSION.SDK_INT = 34;
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("ExpiredSession");
            words(check);
            terminal(check);
            nothingAutomatic(check);
            cancellation(check);
            rotation(check);
            staleDialogs(check);
            expiration(check);
            boardOrProfile(check);
            unread(check);
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        } finally {
            SystemClock.offset = clock;
        }
        System.exit(0);
    }
}
