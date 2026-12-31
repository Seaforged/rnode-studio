package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.DRAFT;
import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.compose;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.events;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.session;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.started;
import static org.seaforged.rnode.messenger.MessengerHostTest.status;
import static org.seaforged.rnode.messenger.MessengerHostTest.untouched;

import android.Manifest;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Context;
import android.os.Handler;
import android.os.SystemClock;
import com.chaquo.python.Python;
import java.util.ArrayList;
import java.util.List;

/**
 * Which session owns the background service. The real MessengerHost and SessionService run against
 * the scripted engine of MessengerHostTest. The test thread plays the Android main thread and
 * Lifecycle plays the Activity. Statuses carry the fields the radio engine reports. Android's own
 * scheduling, suspension and enforcement need a device check.
 */
public final class SessionOwnershipTest {
    static final String ONLINE = radio(true, false, ""), RETRYING = radio(false, true, ""),
            ENDED = radio(false, false, "Reconnect ended after 6 unsuccessful attempts."),
            // Missing fields: the engine's fallback send reply, and a reply without a session at all.
            PARTIAL = status(false, ",\"stamp\":\"ready\""), BARE = "{\"ok\":true}",
            FAILED = "{\"ok\":false,\"error\":\"Status unavailable.\"}";
    static final String OFF = "Background running is off. ", KEEP = " Keep Messenger open to receive.",
            ASK = OFF + "Allow notifications for RNode Messenger in Android settings first." + KEEP,
            OVER = OFF + "The radio session ended.",
            UNKNOWN = "Send result unknown. Check your inbox before resending.";
    static final MessengerHost.Listener ACTIVITY = events::add;
    static final NotificationManager notes = NotificationManager.shared;
    static SessionService service;

    static String radio(boolean connected, boolean reconnecting, String reason) {
        return status(connected, ",\"stamp\":\"ready\",\"reconnects\":0,\"reconnecting\":" + reconnecting
                + ",\"reconnect_error\":\"" + reason + "\"");
    }

    /** On screen: an online direct radio session, a draft and a promoted service. */
    static MessengerHost open(boolean retries) throws InterruptedException {
        notes.enabled = true;
        notes.channels.clear();
        Handler.delayed.clear();
        MessengerHost host = session(MessengerHost.WIFI, ONLINE, true);
        host.listener = ACTIVITY;
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        service = started(host);
        if (retries && !host.enableBackgroundRetry()) throw new AssertionError("no retry grant");
        compose(host, PEER);
        Context.services.clear();
        return host;
    }

    /** As open(), then behind Home or a dark screen. */
    static MessengerHost away(boolean retries) throws InterruptedException {
        MessengerHost host = open(retries);
        Lifecycle.pause(host, ACTIVITY);
        return host;
    }

    /** About three seconds pass while Android schedules the process: each armed timer fires once. */
    static void elapse() {
        for (Runnable timer : new ArrayList<>(Handler.delayed)) if (Handler.delayed.remove(timer)) timer.run();
    }

    static long stops() { return Context.services.stream().filter("stop SessionService"::equals).count(); }

    static void cpuBudget(Check check) throws InterruptedException {
        long saved = SystemClock.offset;
        try {
            MessengerHost host = open(false);
            check.that(service.power.last == null && host.powerHint().contains("30 min"),
                    "a visible session holds no CPU lock", host.powerHint());
            Lifecycle.pause(host, ACTIVITY);
            host.watchAccess();
            elapse();
            check.that(service.power.acquisitions == 1 && service.power.last.isHeld()
                            && service.power.last.timeout == 1800000L && !host.canReconnect(),
                    "retries off: promote once and do not renew the lock on access checks", host.powerHint());
            SystemClock.offset += 120000;
            Lifecycle.resume(host, ACTIVITY);
            check.that(!service.power.last.isHeld() && service.remainingMs() <= 1680000L
                            && service.sleepGapMs() >= 119990 && host.sleepWarning()
                            && host.powerHint().contains("missed messages") && host.powerHint().contains("28 min"),
                    "resume releases the lock and accounts for suspend", host.powerSummary());
            Lifecycle.pause(host, ACTIVITY);
            SessionService prior = service;
            service = started(host);
            prior.onDestroy();
            check.that(!prior.power.last.isHeld() && service.power.last.isHeld()
                            && service.power.last.timeout <= 1680000L && host.keepRunning,
                    "the replacement inherits only the remaining budget", service.power.last.timeout);
            SystemClock.offset += 1800000;
            elapse();
            Lifecycle.resume(host, ACTIVITY);
            Lifecycle.pause(host, ACTIVITY);
            check.that(!service.power.last.isHeld() && service.power.acquisitions == 1
                            && service.remainingMs() == 0 && host.sleepWarning() && host.powerHint().contains("ended")
                            && host.keepRunning && !host.canReconnect(),
                    "expiry leaves the service without renewing the lock", host.powerSummary());
            host.keepRunning(false);
            check.that(host.sleepWarning() && host.keepRunning(true) == null && !host.sleepWarning(),
                    "a fresh opt-in resets the previous session's sleep estimate", host.powerHint());
            host.keepRunning(false);
            host = open(true);
            service.power.deny = true;
            Lifecycle.pause(host, ACTIVITY);
            check.that(off(host) && !service.power.last.isHeld() && host.error.contains("CPU"),
                    "refused acquisition ends both opt-ins", host.error);
            host = away(true);
            host.keepRunning(false);
            check.that(off(host) && !service.power.last.isHeld(), "opt-out releases immediately", host.error);
            host = away(false);
            service.onDestroy();
            check.that(!service.power.last.isHeld() && !host.keepRunning,
                    "unexpected destruction releases immediately", host.error);
        } finally {
            SystemClock.offset = saved;
        }
    }

    /** Both opt-ins gone after exactly one service stop. A visible Activity keeps its own retry right. */
    static boolean off(MessengerHost host) {
        return !host.keepRunning && !host.retryInBackground() && (host.foreground || !host.canReconnect())
                && stops() == 1 && Handler.delayed.isEmpty();
    }

    /** Notification access disappears while the Activity is paused. */
    static void revocation(Check check) throws InterruptedException {
        for (boolean retries : new boolean[]{false, true}) {
            for (String cause : new String[]{"app notifications", "the channel", "the Android 13 permission"}) {
                MessengerHost host = away(retries);
                if (cause.startsWith("app")) notes.enabled = false;
                else if (cause.endsWith("channel")) notes.channels.put(SessionService.CHANNEL,
                        new NotificationChannel(SessionService.CHANNEL, "", NotificationManager.IMPORTANCE_NONE));
                else host.denied.add(Manifest.permission.POST_NOTIFICATIONS);
                elapse();
                boolean ended = off(host) && ASK.equals(host.error) && !service.power.last.isHeld();
                notes.enabled = true;
                notes.channels.clear();
                host.denied.clear();
                elapse();
                elapse();
                check.that(ended && off(host) && Python.calls.isEmpty() && untouched(host, PEER),
                        "retries " + (retries ? "on" : "off") + ": blocking " + cause
                                + " while paused ends the service and both opt-ins for good",
                        host.error + " " + Context.services + " " + Python.calls);
            }
        }

        MessengerHost shade = open(false);
        notes.enabled = false;  // From the notification shade. The Activity is not paused.
        Lifecycle.pause(shade, ACTIVITY);
        check.that(off(shade) && ASK.equals(shade.error) && Python.calls.isEmpty(),
                "a block made while visible ends the service on leaving the screen", shade.error + " " + Context.services);

        MessengerHost returning = away(false);
        notes.enabled = false;
        Lifecycle.resume(returning, ACTIVITY);
        check.that(off(returning) && ASK.equals(returning.error) && events.contains("resume") && untouched(returning, PEER),
                "returning to blocked notifications ends the service and says why", returning.error);
        notes.enabled = true;
    }

    /** What a paused process asks, and of whom. */
    static void polling(Check check) throws InterruptedException {
        MessengerHost quiet = away(false);
        replies.put("status", ENDED);  // What the engine would say, if anything asked.
        for (int i = 0; i < 5; i++) elapse();
        check.that(Python.calls.isEmpty() && !quiet.polling && quiet.keepRunning && stops() == 0
                        && Handler.delayed.size() <= 1 && untouched(quiet, PEER),
                "retries off: a paused app never calls the engine, so it cannot see a lost link", Python.calls);
        Lifecycle.resume(quiet, ACTIVITY);
        quiet.poll();  // The Activity's own status tick.
        settle();
        check.that(off(quiet) && OVER.equals(quiet.error) && events.contains("status") && untouched(quiet, PEER),
                "retries off: the first status after returning ends the service of a finished session", quiet.error);

        MessengerHost retrying = away(true);
        replies.put("status", ONLINE);
        for (int i = 0; i < 2; i++) {
            elapse();
            settle();
        }
        check.that(count("radio_runtime.status") == 2 && Python.calls.size() == 2 && retrying.keepRunning
                        && Handler.delayed.size() <= 2 && untouched(retrying, PEER),
                "retries on: one status poll per interval and nothing else", Python.calls);
    }

    static void disconnects(Check check) throws InterruptedException {
        MessengerHost seen = open(false);
        seen.error = UNKNOWN;
        for (String reply : new String[]{RETRYING, PARTIAL, FAILED, BARE,
                status(false, ",\"reconnecting\":null"), status(false, ",\"reconnecting\":42"),
                status(false, ",\"reconnecting\":\"false\"")}) poll(seen, reply);
        check.that(seen.keepRunning && stops() == 0 && UNKNOWN.equals(seen.error) && untouched(seen, PEER),
                "a retry in progress and an unknown or partial status keep the service", seen.error + " " + Context.services);
        poll(seen, ENDED);
        poll(seen, ENDED);
        check.that(off(seen) && (UNKNOWN + "\n\n" + OVER).equals(seen.error) && seen.backgroundIssue() != null
                        && untouched(seen, PEER),
                "a terminal session ends the service once and keeps the draft and unknown-send warning",
                seen.error + " " + Context.services);
        String again = seen.keepRunning(true);
        check.that(again != null && off(seen) && !Context.services.contains("start SessionService"),
                "a finished session cannot opt in again", again);
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":false}");
        seen.stop();
        settle();
        check.that(stops() == 1 && seen.state == null && seen.stopWarning != null && seen.stopWarning.contains("standby"),
                "Stop after a finished session still warns about standby, with one service stop", seen.stopWarning);

        MessengerHost unseen = away(true);
        replies.put("status", RETRYING);
        elapse();
        settle();
        check.that(unseen.keepRunning && unseen.retryInBackground() && unseen.canReconnect() && stops() == 0
                        && unseen.error == null, "both opt-ins survive a paused retry", unseen.error);
        replies.put("status", ENDED);
        elapse();
        settle();
        elapse();
        elapse();
        check.that(off(unseen) && OVER.equals(unseen.error) && Python.calls.equals(
                        List.of("radio_runtime.status", "radio_runtime.status")) && untouched(unseen, PEER),
                "a terminal status seen while paused ends the service, both opt-ins and the polling",
                unseen.error + " " + Context.services + " " + Python.calls);
    }

    static void staleCallbacks(Check check) throws InterruptedException {
        MessengerHost host = open(false);
        replies.put("status", ENDED);
        host.poll();
        host.keepRunning(false);
        settle();
        check.that(off(host) && host.error == null,
                "a terminal status queued before opt-out adds no second stop or reason", host.error + " " + Context.services);

        host = open(false);
        host.poll();
        host.keepRunning(false);
        host.keepRunning(true);  // The screen still shows the last online status.
        settle();
        boolean ended = !host.keepRunning && stops() == 2 && OVER.equals(host.error);
        SessionService late = started(host);
        check.that(ended && late.stopped && late.foreground == null && OVER.equals(host.error),
                "a terminal status queued across opt-out and opt-in ends the new opt-in without a notification",
                host.error + " " + Context.services);

        for (boolean retries : new boolean[]{false, true}) {
            host = away(retries);
            SessionService first = service;
            List<Runnable> stale = new ArrayList<>(Handler.delayed);
            Lifecycle.resume(host, ACTIVITY);
            host.keepRunning(false);
            host.keepRunning(true);
            SessionService next = started(host);
            if (retries) host.enableBackgroundRetry();
            Lifecycle.pause(host, ACTIVITY);
            int armed = Handler.delayed.size();
            for (Runnable timer : stale) timer.run();
            first.onDestroy();
            check.that(host.keepRunning && host.retryInBackground() == retries && !next.stopped && next.foreground != null
                            && Handler.delayed.size() == armed && Python.calls.isEmpty() && host.error == null,
                    "retries " + (retries ? "on" : "off") + ": timers and a service left from a replaced opt-in change nothing",
                    host.error + " " + Handler.delayed.size() + "/" + armed + " " + Python.calls);
        }
    }

    static void lifecycle(Check check) throws InterruptedException {
        MessengerHost host = open(false);
        for (int i = 0; i < 3; i++) {  // Rotation and quick trips away.
            Lifecycle.pause(host, ACTIVITY);
            Lifecycle.resume(host, ACTIVITY);
        }
        boolean single = Handler.delayed.size() <= 1;
        elapse();
        check.that(single && Handler.delayed.isEmpty() && host.keepRunning && stops() == 0 && Python.calls.isEmpty()
                        && untouched(host, PEER), "recreation leaves no timer running while visible", Handler.delayed.size());
        host.keepRunning(false);
        Lifecycle.pause(host, ACTIVITY);
        notes.enabled = false;
        elapse();
        notes.enabled = true;
        check.that(off(host) && host.error == null && untouched(host, PEER),
                "after opt-out a later block gives no reason and no second stop", host.error);

        notes.channels.clear();
        Handler.delayed.clear();
        MessengerHost slow = session(MessengerHost.WIFI, ONLINE, true);
        slow.listener = ACTIVITY;
        compose(slow, PEER);
        Context.services.clear();
        slow.keepRunning(true);
        Lifecycle.pause(slow, ACTIVITY);  // Home before Android delivers the start.
        SessionService promoted = started(slow);
        check.that(promoted.power.last.isHeld(), "late promotion while away acquires the lock", slow.error);
        notes.enabled = false;
        elapse();
        notes.enabled = true;
        check.that(promoted.foreground != null && off(slow) && ASK.equals(slow.error) && Python.calls.isEmpty(),
                "a service promoted after leaving the screen is watched too", slow.error + " " + Context.services);
    }

    /** An explicit Stop owns the service until its shutdown returns, whatever else is observed. */
    static void deferredStop(Check check) throws InterruptedException {
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":false}");
        MessengerHost host = away(true);
        replies.put("status", ENDED);
        elapse();  // A background status poll is now in flight.
        Lifecycle.resume(host, ACTIVITY);
        host.stop();
        boolean held = host.keepRunning && stops() == 0;
        settle();  // The terminal status lands while Stop is pending.
        held &= host.keepRunning && stops() == 0;
        settle();
        check.that(held && off(host) && host.state == null && host.error == null && host.stopWarning != null
                        && host.stopWarning.contains("standby") && Python.calls.equals(
                        List.of("radio_runtime.status", "radio_runtime.shutdown")),
                "a terminal status during a pending Stop leaves the service until shutdown returns",
                Context.services + " " + Python.calls);

        host = away(false);
        Lifecycle.resume(host, ACTIVITY);
        host.stop();
        notes.enabled = false;
        Lifecycle.pause(host, ACTIVITY);
        elapse();
        Lifecycle.resume(host, ACTIVITY);
        held = host.keepRunning && stops() == 0;
        settle();
        notes.enabled = true;
        check.that(held && off(host) && host.state == null && host.error == null && host.stopWarning != null
                        && Python.calls.equals(List.of("radio_runtime.shutdown")) && DRAFT.equals(host.draft),
                "blocked notifications during a pending Stop leave the service until shutdown returns",
                host.error + " " + Context.services);
    }

    public static void main(String[] args) {
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("SessionOwnership");
            cpuBudget(check);
            revocation(check);
            polling(check);
            disconnects(check);
            staleCallbacks(check);
            lifecycle(check);
            deferredStop(check);
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
