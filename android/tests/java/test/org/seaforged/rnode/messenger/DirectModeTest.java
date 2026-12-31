package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.DRAFT;
import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.compose;
import static org.seaforged.rnode.messenger.MessengerHostTest.events;
import static org.seaforged.rnode.messenger.MessengerHostTest.session;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.untouched;

import android.app.NotificationManager;
import android.content.Context;
import android.net.ConnectivityManager;
import android.os.Handler;
import com.chaquo.python.Python;

/**
 * The Direct build only: compiled with BuildConfig.DIRECT true, as -PstudioMode=direct does. Every
 * mailbox and background entry of the real MessengerHost and SessionService is called the way the
 * Private screens call it, and must do nothing. The engine is scripted and the Android classes are
 * fakes. No Activity, phone, radio or network exists here. Synthetic addresses and text only.
 */
public final class DirectModeTest {
    static final String NODE = "abcdef00000000000000000000abcdef";
    /** The status on which the Private build grants both opt-ins. See SessionOwnershipTest.open. */
    static final String ONLINE = SessionOwnershipTest.ONLINE;

    /** Nothing a background opt-in leaves behind: no service call, grant, warning or redraw. */
    static boolean idle(MessengerHost host) {
        return !host.keepRunning && !host.retryInBackground() && !host.canEnableBackgroundRetry()
                && Context.services.isEmpty() && host.error == null && host.retryNote == null
                && host.powerSummary().isEmpty() && events.isEmpty();
    }

    static void background(Check check) throws Exception {
        NotificationManager.shared.enabled = true;
        // Wi-Fi with automatic recovery chosen: the session on which the Private build offers both switches.
        MessengerHost host = session(MessengerHost.WIFI, ONLINE, true);
        compose(host, PEER);
        Context.services.clear();
        int queued = Handler.delayed.size();
        String why = host.keepRunning(true);
        check.that(Ux.DIRECT_ONLY.equals(why) && idle(host) && untouched(host, PEER) && Handler.delayed.size() == queued,
                "Keep running is refused before any service start, state change or warning", why + " " + Context.services);

        boolean retries = host.enableBackgroundRetry();
        check.that(!retries && idle(host) && Handler.delayed.size() == queued,
                "background retries are refused and schedule nothing", retries);

        // A start request that Android could only deliver to a build that declares the service.
        SessionService service = new SessionService();
        service.application = host;
        int result = service.onStartCommand(null, 0, 1);
        check.that(result == android.app.Service.START_NOT_STICKY && service.stopped && service.foreground == null
                        && idle(host), "a delivered service start ends without a notification", service.foreground);

        // State left by nothing the Direct build can do. Even then no promotion or grant follows.
        host.keepRunning = true;
        SessionService stale = new SessionService();
        stale.application = host;
        stale.onStartCommand(null, 0, 2);
        host.promoted(stale);
        boolean granted = host.enableBackgroundRetry();
        check.that(stale.stopped && stale.foreground == null && !granted && !host.retryInBackground()
                        && !host.canEnableBackgroundRetry() && host.powerSummary().isEmpty() && Context.services.isEmpty(),
                "a stale opt-in flag promotes nothing and grants no retries", host.powerSummary());

        // Even with a promoted service in memory, which no Direct code path can produce, no grant follows.
        java.lang.reflect.Field promoted = MessengerHost.class.getDeclaredField("promoted");
        promoted.setAccessible(true);
        promoted.set(host, stale);
        boolean forced = host.enableBackgroundRetry();
        check.that(!forced && !host.retryInBackground() && Handler.delayed.size() == queued,
                "a promoted service left in memory grants no retries either", forced);
        promoted.set(host, null);

        String off = host.keepRunning(false);
        check.that(off == null && !host.keepRunning && host.error == null
                        && Context.services.equals(java.util.List.of("stop SessionService")),
                "switching off stays available and only stops", off + " " + Context.services);
        Context.services.clear();
        String again = host.keepRunning(false);
        check.that(again == null && Context.services.isEmpty() && untouched(host, PEER),
                "switching off twice does nothing more", again);

        // Leaving and returning never starts background work either.
        Lifecycle.pause(host, events::add);
        Lifecycle.resume(host, events::add);
        check.that(!host.keepRunning && Context.services.isEmpty() && !host.retryInBackground(),
                "a pause and a return start nothing", Context.services);
    }

    static void mailbox(Check check) throws InterruptedException {
        for (int mode : new int[]{MessengerHost.TCP, MessengerHost.WIFI}) {
            String name = mode == MessengerHost.TCP ? "TCP" : "Wi-Fi";
            MessengerHost host = session(mode, ONLINE);
            compose(host, PEER);
            Python.imports.clear();
            int watches = ConnectivityManager.shared.callbacks.size(), queued = Handler.delayed.size();
            // Exactly what the Private panel sends for a valid, current, foreground request.
            String why = host.checkMailbox(host.listener, host.state.optString("address"), PEER, NODE, true, false, 0);
            check.that(Ux.DIRECT_ONLY.equals(why) && !host.checkingMailbox() && host.mailboxNote == null
                            && host.mailboxResult == null && untouched(host, PEER)
                            && !Python.imports.contains("mailbox_api") && Python.calls.isEmpty()
                            && ConnectivityManager.shared.callbacks.size() == watches
                            && Handler.delayed.size() == queued && Handler.posted.isEmpty(),
                    name + ": a mailbox check is refused before any grant, busy state, work or import",
                    why + " " + Python.imports + " " + Python.calls);
            String more = host.checkMailbox(host.listener, host.state.optString("address"), PEER, NODE, false, true, 0);
            check.that(Ux.DIRECT_ONLY.equals(more) && !host.busy && Python.imports.isEmpty(),
                    name + ": the next-page request is refused the same way", more);
        }

        // A result no Direct build can produce, as if left in memory. It is never acknowledged or shown at Stop.
        MessengerHost host = session(MessengerHost.WIFI, ONLINE);
        host.mailboxNote = "Synthetic stale result";
        host.mailboxOutcome = 7;
        boolean acknowledged = host.acknowledgeMailbox(host.listener, 7);
        host.cancelMailbox();
        check.that(!acknowledged && !host.checkingMailbox() && !host.busy, "a stale result cannot be acknowledged", acknowledged);
        host.stop();
        settle();
        check.that(host.stopping && (host.stopWarning == null || !host.stopWarning.toLowerCase().contains("mailbox")),
                "Stop shows no mailbox line", host.stopWarning);
    }

    static void words(Check check) {
        String all = Ux.BUILD_NOTE + Ux.RETRY_SCOPE + Ux.DRAFT_LIFETIME + Ux.reconnectSteps(true) + Ux.reconnectSteps(false)
                + Ux.setupChecklist(MessengerHost.TCP) + Ux.setupChecklist(MessengerHost.WIFI)
                + Ux.setupChecklist(MessengerHost.BLE) + Ux.sessionEnded("Radio link lost.");
        String lower = all.toLowerCase();
        check.that(!lower.contains("mailbox") && !lower.contains("retrieve mail") && !lower.contains("fetch")
                        && !lower.contains("background retr") && !lower.contains("notification"),
                "no setup, recovery or editor text mentions the mailbox or background options", all);
        check.that("Not available in the Direct preview. Nothing was started.".equals(Ux.DIRECT_ONLY),
                "a refusal says the Direct preview started nothing", Ux.DIRECT_ONLY);
        check.that(Ux.BUILD_NOTE.startsWith("Direct preview.") && Ux.BUILD_NOTE.contains("Leaving the app does not end")
                        && Ux.BUILD_NOTE.contains("Tap Stop"), "the setup screen names the Direct preview and how a session ends",
                Ux.BUILD_NOTE);
        check.that(Ux.RETRY_SCOPE.equals("Retries last up to 2 minutes while Messenger is open."),
                "the reconnect choice describes foreground retries only", Ux.RETRY_SCOPE);
        for (boolean wifi : new boolean[]{true, false}) {
            String steps = Ux.reconnectSteps(wifi);
            check.that(steps.startsWith("1. Choose a Stop option below.") && steps.contains("\n\n4. Keep Messenger open until Online.")
                            && steps.contains("ask your contact to announce again")
                            && steps.endsWith("Nothing is resent automatically. Pending messages may not arrive."),
                    (wifi ? "Wi-Fi" : "Bluetooth") + " reconnect steps keep four steps and end without a mailbox hint", steps);
        }
    }

    public static void main(String[] args) throws Exception {
        Check check = new Check("DirectModeTest");
        try {
            Python.reply = action -> MessengerHostTest.replies.getOrDefault(action, "{\"ok\":true}");
            check.that(BuildConfig.DIRECT, "this suite runs in the Direct build only", BuildConfig.DIRECT);
            background(check);
            mailbox(check);
            words(check);
        } catch (Throwable problem) {
            problem.printStackTrace(System.out);
            check.that(false, "suite completed", problem);
        }
        check.done();
        System.exit(0);
    }
}
