package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.DRAFT;
import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.compose;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.session;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.status;
import static org.seaforged.rnode.messenger.MessengerHostTest.untouched;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ACTIVITY;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ENDED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.FAILED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ONLINE;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.RETRYING;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.away;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.elapse;

import android.content.Context;
import android.os.Handler;
import android.os.SystemClock;
import com.chaquo.python.Python;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Which status may show Online and enable Send or Announce. The real MessengerHost runs against the
 * scripted engine of MessengerHostTest, which reports the time of its last answered heartbeat as the
 * radio engine does. A sleep is simulated by moving Android's elapsed clock ahead of its uptime
 * clock. Real suspension, Samsung's freezer and the screens themselves need a handset.
 */
public final class LinkStatusTest {
    static final String WAIT = MessengerHost.UNCHECKED, LOST = "The radio link was lost.";
    static final String[] NAMES = {"TCP", "Wi-Fi", "Bluetooth"};

    static void sleep(long ms) { SystemClock.offset += ms; }

    /** An online status whose last heartbeat was answered at the given elapsed time. */
    static String heardAt(long at) { return ONLINE.replace("\"@now\"", String.valueOf(at)); }

    static MessengerHost online(int mode, boolean reconnect) throws InterruptedException {
        MessengerHost host;
        if (mode == MessengerHost.BLE) {
            host = new MessengerHost();
            host.foreground = true;
            host.listener = ACTIVITY;
            host.mode = mode;
            host.paired = new MessengerHostTest.Selected();
            replies.put("start_radio", ONLINE);
            host.startRadio("Test", host.paired, 915000000, 125000, 7, 5, 13, reconnect);
            settle();
        } else {
            host = session(mode, ONLINE, reconnect);
            host.listener = ACTIVITY;
        }
        compose(host, PEER);
        return host;
    }

    static boolean allowed(MessengerHost host) {
        return host.linkCurrent() && host.unavailable(false) == null && host.unavailable(true) == null;
    }

    /** Both controls refuse for this reason, a tap is refused too, and nothing reached the engine. */
    static boolean held(MessengerHost host, String why) {
        return !host.linkCurrent() && why.equals(host.unavailable(false)) && why.equals(host.unavailable(true))
                && why.equals(host.send(PEER, DRAFT)) && why.equals(host.announce()) && untouched(host, PEER);
    }

    static void afterSleep(Check check, int mode, boolean reconnect) throws InterruptedException {
        String name = NAMES[mode] + (reconnect ? ", retries allowed: " : ", connect once: ");
        MessengerHost host = online(mode, reconnect);
        long before = SystemClock.elapsedRealtime();
        check.that(allowed(host) && host.linkAgeSeconds() == 0, name + "a just-answered heartbeat enables Send and Announce",
                host.unavailable(false));

        sleep(4000);
        boolean brief = allowed(host);
        sleep(2100);
        check.that(brief && held(host, WAIT), name + "the same status counts for six seconds on the sleep-counting clock, "
                + "then holds both controls without any event", host.unavailable(false));

        poll(host, ONLINE);
        Lifecycle.pause(host, ACTIVITY);
        sleep(130000);
        Lifecycle.resume(host, ACTIVITY);
        check.that(host.state.optBoolean("connected") && host.statusError == null && held(host, WAIT)
                        && host.linkAgeSeconds() >= 130,
                name + "back from 130 s asleep, the connected snapshot is not current and the draft is kept",
                host.unavailable(false) + " " + host.linkAgeSeconds());

        // The first status after waking is new, but the engine has not checked the link since the sleep.
        poll(host, heardAt(before));
        check.that(held(host, WAIT), name + "a new status with a pre-sleep heartbeat still holds both controls",
                host.unavailable(false));

        poll(host, ONLINE);
        boolean fresh = allowed(host);
        sleep(130000);
        check.that(fresh && held(host, WAIT), name + "a heartbeat answered after waking enables them, until the next sleep",
                host.unavailable(false));

        // A callback computed before a sleep and delivered after it.
        poll(host, ONLINE);
        replies.put("status", ONLINE);
        host.poll();
        Runnable stale = Handler.posted.poll(10, TimeUnit.SECONDS);
        sleep(130000);
        stale.run();
        check.that(held(host, WAIT) && !host.polling,
                name + "a status callback delivered after a sleep cannot show the link as current", host.unavailable(false));

        // A tap behind a status that is still on the worker is judged by that status, not by the screen.
        poll(host, ONLINE);
        compose(host, PEER);
        replies.put("status", heardAt(before));
        host.poll();
        String tapped = host.send(PEER, DRAFT);
        settle();
        settle();
        check.that(tapped == null && count("radio_runtime.send") == 0 && DRAFT.equals(host.draft) && host.composing
                        && ("Message not sent. " + WAIT + " Your draft is kept.").equals(host.error) && !host.busy,
                name + "Send tapped behind a status with an old heartbeat reaches no engine and keeps the draft",
                host.error + " " + Python.calls);

        poll(host, ONLINE);
        compose(host, PEER);
        replies.put("status", ONLINE);
        replies.put("send", ONLINE);
        host.poll();
        tapped = host.send(PEER, DRAFT);
        settle();
        settle();
        check.that(tapped == null && count("radio_runtime.send") == 1 && host.draft.isEmpty() && allowed(host),
                name + "Send tapped behind a status with a current heartbeat is sent once", Python.calls);

        // The engine's fallback reply and any status without a heartbeat time prove nothing.
        compose(host, PEER);
        poll(host, ONLINE.replace(",\"link_heard_ms\":\"@now\"", ""));
        check.that(held(host, WAIT) && host.linkAgeSeconds() == -1,
                name + "a connected radio status without a heartbeat time is not current", host.unavailable(false));

        // A known loss or retry keeps its own reason. A stale check never hides it.
        sleep(130000);
        poll(host, reconnect ? RETRYING : ENDED);
        String reason = host.unavailable(false);
        poll(host, FAILED);
        check.that((reconnect ? "The radio is reconnecting." : LOST).equals(reason)
                        && "Connection status is unknown.".equals(host.unavailable(false)) && untouched(host, PEER),
                name + "a retry, a loss and an unknown status keep their own reasons", reason);

        // Normal Stop is never held back by an old check.
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        poll(host, ONLINE);
        sleep(130000);
        host.stop();
        settle();
        check.that(count("radio_runtime.shutdown") == 1 && host.state == null && host.stopWarning == null
                        && !host.linkCurrent() && "Messenger is stopping.".equals(host.unavailable(false)),
                name + "Stop works on a stale status and confirms standby", Python.calls);
    }

    static void blockedWorker(Check check) throws InterruptedException {
        MessengerHost host = online(MessengerHost.BLE, true);
        CountDownLatch release = new CountDownLatch(1);
        Python.reply = action -> {
            try {
                if (action.equals("status")) release.await();
            } catch (InterruptedException ignored) {
                // The reply below still ends the call.
            }
            return replies.getOrDefault(action, "{\"ok\":true}");
        };
        replies.put("status", ONLINE);
        host.poll();
        sleep(7000);  // As a recovery attempt inside the status call. No callback repaints the screen.
        boolean aged = host.polling && Handler.posted.isEmpty() && held(host, WAIT);
        release.countDown();
        settle();
        Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
        check.that(aged && allowed(host), "a status blocked on the worker ages the shown link without a callback, "
                + "and its reply restores it", host.unavailable(false));
    }

    /** Occupy the single worker, as a process frozen between a tap and its dispatch would. */
    static CountDownLatch stall(MessengerHost host) throws Exception {
        java.lang.reflect.Field field = MessengerHost.class.getDeclaredField("worker");
        field.setAccessible(true);
        CountDownLatch release = new CountDownLatch(1);
        ((java.util.concurrent.ExecutorService) field.get(host)).execute(() -> {
            try {
                release.await();
            } catch (InterruptedException ignored) {
                // Released either way.
            }
        });
        return release;
    }

    /** A tap delayed on the worker, with or without a status ahead of it that answers after wake. */
    static void delayedDispatch(Check check, int mode, boolean afterPoll) throws Exception {
        for (boolean announce : new boolean[]{false, true}) {
            String name = NAMES[mode] + (announce ? " Announce" : " Send")
                    + (afterPoll ? " behind a fresh poll: " : " outside a poll: ");
            String call = announce ? ".announce" : ".send";
            MessengerHost host = online(mode, true);
            host.draftRecipient.observe(PEER, DRAFT);
            replies.put("send", ONLINE);
            replies.put("announce", ONLINE);
            replies.put("status", ONLINE);

            CountDownLatch release = stall(host);
            if (afterPoll) host.poll();
            String tapped = announce ? host.announce() : host.send(PEER, DRAFT);
            // The screen rotates while the tap waits. The host keeps the draft, not the Activity.
            java.util.List<String> rotated = new java.util.ArrayList<>();
            Lifecycle.pause(host, ACTIVITY);
            Lifecycle.resume(host, rotated::add);
            sleep(130000);
            release.countDown();
            if (afterPoll) settle();
            settle();
            String why = afterPoll ? "The request expired. Tap again." : WAIT;
            String refusal = announce ? "Announce not requested. " + why : "Message not sent. " + why + " Your draft is kept.";
            check.that(tapped == null && count("radio_runtime" + call) + count("messenger" + call) == 0
                            && (!afterPoll || allowed(host))
                            && refusal.equals(host.error) && !host.busy && host.composing && DRAFT.equals(host.draft)
                            && PEER.equals(host.recipient) && PEER.equals(host.draftRecipient.original())
                            && host.draftRecipient.sendPrompt(PEER) == null && rotated.contains(announce ? "announce" : "send"),
                    name + "a tap delayed by 130 s of sleep reaches no engine "
                            + "and keeps the draft and recipient through a rotation", host.error + " " + Python.calls);

            Python.calls.clear();
            poll(host, ONLINE);
            boolean idle = allowed(host) && count("radio_runtime" + call) + count("messenger" + call) == 0;
            String again = announce ? host.announce() : host.send(PEER, DRAFT);
            settle();
            check.that(idle && again == null && count("radio_runtime" + call) + count("messenger" + call) == 1
                            && (announce || host.draft.isEmpty()),
                    name + "nothing is resent when the link is checked again, and a new tap dispatches once", Python.calls);

            compose(host, PEER);
            release = stall(host);
            if (afterPoll) {
                sleep(4000);
                host.poll();
            }
            tapped = announce ? host.announce() : host.send(PEER, DRAFT);
            if (afterPoll) sleep(3000);  // The shown status ages out, but the tap and the poll reply are fresh.
            release.countDown();
            if (afterPoll) settle();
            settle();
            check.that(tapped == null && count("radio_runtime" + call) + count("messenger" + call) == 1 && host.error == null,
                    name + "a worker that is only slow still dispatches while the link check is current", host.error);
        }
    }

    static void tcp(Check check) throws InterruptedException {
        MessengerHost host = session(MessengerHost.TCP, status(true, ",\"destination_stamp\":null"));
        compose(host, PEER);
        boolean first = allowed(host);
        sleep(130000);
        boolean stale = held(host, WAIT) && host.linkAgeSeconds() >= 130;
        poll(host, status(true, ",\"destination_stamp\":null"));
        check.that(first && stale && allowed(host), "a TCP status counts from its arrival and is not current after a sleep",
                host.unavailable(false));
        host.poll();
        Runnable late = Handler.posted.poll(10, TimeUnit.SECONDS);
        sleep(130000);
        late.run();
        check.that(held(host, WAIT), "a TCP status counts from when the engine answered, not from a late callback",
                host.unavailable(false));
        poll(host, status(false, ""));
        check.that("The Reticulum server is not connected.".equals(host.unavailable(false)),
                "a TCP disconnection keeps its own reason", host.unavailable(false));
    }

    static void background(Check check) throws InterruptedException {
        // Retries on: the opted-in service polls while Android schedules it. A sleep stops that too.
        MessengerHost host = away(true);
        replies.put("status", ONLINE);
        elapse();
        settle();
        Lifecycle.resume(host, ACTIVITY);
        boolean awake = allowed(host) && !host.sleepWarning();
        check.that(host.wifiIdleSummary().equals("No idle detected in sampled checks"),
                "a live check cannot establish what happened between checks", host.wifiIdleSummary());
        Lifecycle.pause(host, ACTIVITY);
        sleep(130000);
        Lifecycle.resume(host, ACTIVITY);
        boolean stale = held(host, WAIT) && host.sleepWarning() && host.keepRunning && host.retryInBackground();
        poll(host, ONLINE);
        check.that(host.wifiIdleSummary().equals("Idle status unknown during sleep"),
                "a successful poll after sleep cannot rule out idle restrictions", host.wifiIdleSummary());
        check.that(awake && stale && allowed(host) && host.sleepWarning() && host.retryInBackground(),
                "retries on: background polls keep the status current while awake. After a sleep a visible service and "
                        + "its grant prove nothing, and the sleep warning stays after the link is checked again",
                awake + " " + stale + " " + host.unavailable(false) + " " + host.powerHint());

        // Retries off: nothing polls while away. The opt-in for retries needs a current link as well.
        host = away(false);
        sleep(130000);
        Lifecycle.resume(host, ACTIVITY);
        boolean refused = held(host, WAIT) && !host.canEnableBackgroundRetry() && !host.enableBackgroundRetry();
        poll(host, ONLINE);
        boolean granted = host.canEnableBackgroundRetry() && host.enableBackgroundRetry();
        check.that(refused && granted, "retries off: the stale status neither sends nor grants background retries "
                + "until the link is checked", host.unavailable(false));

        // Opt-out works on a stale status and leaves the session and draft alone.
        sleep(130000);
        Context.services.clear();
        String off = host.keepRunning(false);
        check.that(off == null && !host.keepRunning && !host.retryInBackground() && host.state != null
                        && SessionOwnershipTest.stops() == 1 && untouched(host, PEER) && held(host, WAIT),
                "switching background running off works on a stale status", Context.services);
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        host.stop();
        settle();
    }

    static void recoveryDetails(Check check) throws InterruptedException {
        MessengerHost host = online(MessengerHost.WIFI, true);
        check.that(!host.powerSummary().contains("Last local recovery"),
                "no recovery label at startup", host.powerSummary());
        long restored = SystemClock.elapsedRealtime();
        String times = ",\"reconnects\":1,\"restored_at_ms\":" + restored + ",\"recovery_ms\":8000";
        poll(host, status(true, times));
        sleep(MessengerHost.CHECK_MS);
        check.that(host.wifiIdleSummary().equals("Idle unknown during unchecked intervals"),
                "an unanswered radio check leaves idle unknown without a sleep estimate", host.wifiIdleSummary());
        poll(host, status(true, times + ",\"link_gap_ms\":720000"));
        check.that(host.wifiIdleSummary().equals("Idle unknown during unchecked intervals")
                        && !host.sleepWarning() && !host.wifiIdleObserved() && host.linkCurrent(),
                "a fresh reply after a 12 minute gap proves neither idle nor CPU sleep", host.wifiIdleSummary());
        poll(host, status(true, times + ",\"link_gap_ms\":5999"));
        check.that(host.wifiIdleSummary().equals("Idle not sampled"),
                "a sub-threshold radio delay does not imply missed checks", host.wifiIdleSummary());
        sleep(130000 - MessengerHost.CHECK_MS);
        poll(host, status(true, times));
        String details = host.powerSummary();
        check.that(details.contains("Last local recovery") && details.contains("8 s after detection")
                        && details.matches("(?s).*13[0-2] s ago.*"),
                "local recovery age counts sleep and ignores later heartbeats", details);
        poll(host, status(true, ",\"reconnects\":1"));
        check.that(!host.powerSummary().contains("Last local recovery"),
                "missing recovery time is never guessed", host.powerSummary());

        // The service's existing scheduled permission check can run during USB Doze
        // without a retry consent, CPU suspend or radio call.
        host = away(false);
        host.power.idle = true;
        int count = Handler.delayed.size();
        elapse();
        host.power.idle = false;
        boolean passive = !host.polling && !host.busy && !host.retryInBackground()
                && Handler.delayed.size() == count;
        Lifecycle.resume(host, ACTIVITY);
        poll(host, status(true, times + ",\"link_gap_ms\":720000"));
        check.that(passive && host.wifiIdleSummary().equals("Deep Doze observed")
                        && host.linkCurrent() && !host.sleepWarning(),
                "a deep idle observation survives wake without a new retry or timer", host.wifiIdleSummary());
        host.keepRunning(false);

        int sdk = android.os.Build.VERSION.SDK_INT;
        try {
            android.os.Build.VERSION.SDK_INT = 33;
            host = away(false);
            host.power.lightIdle = true;
            elapse();
            boolean light = host.wifiIdleSummary().equals("Light idle observed");
            host.power.lightIdle = false;
            host.power.idle = true;
            elapse();
            boolean bounded = host.wifiIdleSummary().equals("Light idle observed");
            sleep(15000);
            elapse();
            check.that(light && bounded && host.wifiIdleSummary().equals("Deep Doze observed")
                            && !host.retryInBackground() && !host.wifiIdleObserved(),
                    "a later deep sample supersedes light idle without granting any retry", host.wifiIdleSummary());
            host.keepRunning(false);
            // On the S20 a light-idle sample preceded a 720 s gap. Android
            // later entered deep Doze without a corresponding app sample.
            host = away(false);
            host.power.lightIdle = true;
            elapse();
            host.power.lightIdle = false;
            Lifecycle.resume(host, ACTIVITY);
            poll(host, status(true, times + ",\"link_gap_ms\":720000"));
            check.that(host.wifiIdleSummary().equals("Light idle observed. Idle during gaps is unknown.")
                            && !host.wifiIdleObserved() && !host.retryInBackground(),
                    "a light sample cannot describe idle during a later gap", host.wifiIdleSummary());
            host.keepRunning(false);

            android.os.Build.VERSION.SDK_INT = 32;
            host = away(false);
            host.power.lightIdle = true;
            elapse();
            check.that(host.wifiIdleSummary().equals("No idle detected in sampled checks"),
                    "pre-33 checks do not call the light idle API", host.wifiIdleSummary());
            host.keepRunning(false);
        } finally {
            android.os.Build.VERSION.SDK_INT = sdk;
        }
    }

    static void savedAndOffline(Check check) throws InterruptedException {
        MessengerHost host = new MessengerHost();
        host.foreground = true;
        host.listener = ACTIVITY;
        host.mode = MessengerHost.BLE;
        sleep(130000);
        replies.put("saved_messages", "{\"ok\":true,\"messages\":[]}");
        host.readSaved();
        settle();
        check.that(host.saved != null && host.savedProblem == null && !host.linkCurrent() && host.state == null
                        && "Messenger is not connected.".equals(host.unavailable(false)),
                "saved messages open after a sleep and claim no link", host.savedProblem);

        host.saved = null;
        replies.put("prepare", "{\"ok\":true,\"address\":\"fedcba9876543210fedcba9876543210\",\"messages\":[],"
                + "\"connected\":false,\"offline\":true,\"stamp\":\"working\"}");
        host.prepare("Test");
        settle();
        sleep(130000);
        check.that(host.state != null && "Messenger is not connected.".equals(host.unavailable(false))
                        && "Messenger is not connected.".equals(host.unavailable(true)),
                "offline preparation keeps its own reason after a sleep", host.unavailable(false));

        // The preparation screen's display hold: a visible Activity whose newest whole status is fresh and working.
        String stamp = "{\"ok\":true,\"address\":\"fedcba9876543210fedcba9876543210\",\"messages\":[],"
                + "\"connected\":false,\"offline\":true,\"stamp\":\"%s\"}";
        String working = String.format(stamp, "working");
        check.that(!host.stampHold(), "a working stamp status from before a sleep holds no display", null);
        poll(host, working);
        boolean fresh = host.stampHold();
        sleep(28000);
        boolean aging = host.stampHold();
        sleep(2000);
        check.that(fresh && aging && !host.stampHold(),
                "a working stamp holds the display until its status is 30 s old", fresh + " " + aging);
        poll(host, working);
        host.foreground = false;
        boolean paused = host.stampHold();
        host.foreground = true;
        check.that(!paused && host.stampHold(), "a paused preparation screen holds no display", paused);
        for (String state : new String[]{"ready", "unsaved", "failed", "", "unknown"}) {
            poll(host, working);
            boolean before = host.stampHold();
            poll(host, String.format(stamp, state));
            check.that(before && !host.stampHold(), "a stamp reported as '" + state + "' releases the display", before);
        }
        String[][] unknown = {{"a failed status", "{\"ok\":false,\"error\":\"Status unavailable.\"}"},
                {"an incomplete status", "{\"ok\":true,\"stamp\":\"working\"}"},
                {"a radio session's working stamp", status(true, ",\"stamp\":\"working\"")}};
        for (String[] reply : unknown) {
            poll(host, working);
            boolean before = host.stampHold();
            poll(host, reply[1]);
            check.that(before && !host.stampHold(), reply[0] + " releases the display", before);
        }
        // A count with no status behind it. Time away is not counted, and only a working stamp can go silent.
        poll(host, working);
        long shown = SystemClock.elapsedRealtime();
        boolean fresh2 = host.stampSilent(shown);
        sleep(29000);
        boolean nearly = host.stampSilent(shown);
        sleep(1000);
        check.that(!fresh2 && !nearly && host.stampSilent(shown) && !host.stampHold(),
                "a working stamp with no status for 30 s is reported as silent, not as progress", fresh2 + " " + nearly);
        sleep(600000);
        long back = SystemClock.elapsedRealtime();
        boolean returned = host.stampSilent(back);
        sleep(29000);
        boolean waiting = host.stampSilent(back);
        sleep(1000);
        check.that(!returned && !waiting && host.stampSilent(back),
                "time away is not silence: the 30 s start again when the screen returns", returned + " " + waiting);
        host.foreground = false;
        boolean hidden = host.stampSilent(back);
        host.foreground = true;
        poll(host, working);
        check.that(!hidden && !host.stampSilent(back) && host.stampHold(),
                "a paused screen reports no silence and a new status ends it", hidden);
        for (String state : new String[]{"ready", "unsaved", "failed", ""}) {
            poll(host, String.format(stamp, state));
            sleep(40000);
            check.that(!host.stampSilent(0), "a stamp reported as '" + state + "' never goes silent", null);
        }
        for (String[] reply : unknown) {
            poll(host, working);
            poll(host, reply[1]);
            sleep(40000);
            check.that(!host.stampSilent(0), reply[0] + " is not reported as a silent stamp", null);
        }
        poll(host, working);
        boolean beforeStop = host.stampHold();
        host.stop();
        boolean stopping = host.stampHold();
        settle();
        check.that(beforeStop && !stopping && !host.stampHold(), "Close Messenger releases the display at the tap", stopping);
        // A second preparation, closed after its status went quiet: the tap ends the notice, not the reply.
        MessengerHost late = new MessengerHost();
        late.foreground = true;
        late.listener = ACTIVITY;
        late.mode = MessengerHost.BLE;
        late.prepare("Test");
        settle();
        sleep(40000);
        boolean quiet = late.stampSilent(0);
        late.stop();
        boolean closing = late.stampSilent(0);
        settle();
        check.that(quiet && !closing && !late.stampSilent(0), "a closing preparation screen reports no silence",
                quiet + " " + closing);
    }

    static void pathRecovery(Check check, int mode) throws InterruptedException {
        MessengerHost host = online(mode, false);
        String peer = ",\"path_peer\":\"" + PEER + "\"";
        String pending = peer + ",\"path_state\":\"missing_path\"";
        String known = peer + ",\"path_state\":\"known\"";
        replies.put("send", "{\"ok\":false,\"error\":\"Path requested.\"" + pending + "}");
        check.that(host.send(PEER, DRAFT) == null, "manual send may reach path lookup", null);
        settle();
        check.that(host.error != null && host.error.contains("not submitted")
                        && host.composing && DRAFT.equals(host.draft), "missing path keeps the draft", host.error);
        poll(host, status(true, known));
        check.that(host.error != null && host.error.contains("Path found") && host.error.contains("Send")
                        && host.error.contains("not submitted"), "known path still requires a new tap", host.error);
        poll(host, status(true, pending));
        check.that(host.error != null && !host.error.contains("Path found"),
                "route loss removes the cached path notice", host.error);
        host.recipient = "b".repeat(32);
        poll(host, status(true, known));
        check.that(host.error == null && DRAFT.equals(host.draft) && host.composing,
                "a previous recipient cannot report a path for the new one", host.error);
        host.recipient = PEER;
        host.send(PEER, DRAFT);
        settle();
        sleep(31000);
        poll(host, status(true, known));
        check.that(host.error != null && !host.error.contains("Path found")
                        && host.error.contains("again") && DRAFT.equals(host.draft)
                        && count("radio_runtime.send") + count("messenger.send") == 2
                        && count("radio_runtime.announce") + count("messenger.announce") == 0,
                "old lookup results expire without resubmission or announcement", host.error);
        // The engine reports a lookup for 30 seconds. Checking a full address can take longer than what is left.
        for (boolean lost : new boolean[]{false, true}) {
            host.send(PEER, DRAFT);
            settle();
            sleep(20000);
            poll(host, status(true, known));
            long sent = count("radio_runtime.send") + count("messenger.send");
            boolean found = host.error != null && host.error.contains("Path found");
            sleep(11000);
            poll(host, status(!lost, ""));
            check.that(found && host.error != null && host.error.startsWith("Text not submitted.")
                            && host.error.contains("path was found") != lost
                            && host.error.contains("tap Send message") != lost
                            && host.error.contains("when the recipient is online") == lost
                            && DRAFT.equals(host.draft) && PEER.equals(host.recipient)
                            && count("radio_runtime.send") + count("messenger.send") == sent,
                    lost ? "a found path is not offered once the link is gone"
                            : "a path found in time is not reported as missing when the lookup window ends", host.error);
            poll(host, status(true, ""));
        }
        replies.remove("send");
    }

    /** Home or a dark screen during a lookup. Simulated: the pause, the sleep and the engine's replies. */
    static void pathWhileAway(Check check, int mode) throws InterruptedException {
        String name = NAMES[mode] + ": ", peer = ",\"path_peer\":\"" + PEER + "\",\"path_state\":\"";
        replies.put("send", "{\"ok\":false,\"error\":\"Path requested.\"" + peer + "missing_path\"}");
        for (boolean found : new boolean[]{true, false}) for (long away : new long[]{10000, 40000}) {
            MessengerHost host = online(mode, false);
            Python.calls.clear();
            host.send(PEER, DRAFT);
            settle();
            poll(host, status(true, peer + (found ? "known\"" : "missing_path\"")));
            long before = SystemClock.elapsedRealtime();
            Lifecycle.pause(host, ACTIVITY);
            sleep(away);
            Lifecycle.resume(host, ACTIVITY);
            boolean expired = away >= 30000;
            String late = expired ? "" : peer + (found ? "known\"" : "missing_path\"");
            // The first status after waking still carries the heartbeat from before the sleep.
            poll(host, status(true, late).replace("\"@now\"", String.valueOf(before)));
            String first = String.valueOf(host.error);
            boolean held = host.unavailable(false) != null;
            poll(host, status(true, late));
            check.that(held && host.error != null && host.error.contains("Text not submitted.")
                            && (!found || !first.contains("recipient is online"))
                            && host.error.contains("recipient is online") == (expired && !found)
                            && host.error.contains("found") == found
                            && DRAFT.equals(host.draft) && PEER.equals(host.recipient) && host.composing
                            && count("radio_runtime.send") == 1,
                    name + (found ? "a path found" : "no path") + " before " + away / 1000
                            + " s away is reported truthfully on return and sends nothing", first + " | " + host.error);
        }
        // The link did not come back. An earlier route must not invite a send.
        MessengerHost host = online(mode, false);
        host.send(PEER, DRAFT);
        settle();
        poll(host, status(true, peer + "known\""));
        Lifecycle.pause(host, ACTIVITY);
        sleep(40000);
        Lifecycle.resume(host, ACTIVITY);
        poll(host, status(false, ",\"reconnecting\":false"));
        check.that(host.endedReason() != null && !host.error.contains("found") && !host.error.contains("tap Send")
                        && DRAFT.equals(host.draft) && PEER.equals(host.recipient) && host.composing,
                name + "a session that ended while away offers no send", host.error);
        replies.remove("send");
    }

    /** A retry question or card lookup left for Home. The original changes, or does not, before the return. */
    static void retryWhileAway(Check check, int mode) throws InterruptedException {
        String name = NAMES[mode] + ": ", id = "a".repeat(64);
        String row = "\"messages\":[{\"id\":\"" + id + "\",\"peer\":\"" + PEER + "\",\"outgoing\":true,\"text\":\"Original\","
                + "\"state\":\"unconfirmed\",\"retry_ts\":123.5}]";
        String live = status(true, "").replace("\"messages\":[]", row);
        for (String back : new String[]{live, live.replace("unconfirmed", "delivered"), live.replace(id, "b".repeat(64))}) {
            MessengerHost host = online(mode, false);
            host.composing = false;
            host.draft = host.recipient = "";
            host.draftRecipient.clear();
            poll(host, live);
            Python.calls.clear();
            MessengerHost.CardRetry offer = new MessengerHost.CardRetry(host, PEER, "Original", id);
            boolean open = offer.current(host);
            Lifecycle.pause(host, ACTIVITY);
            boolean away = !offer.current(host) && host.retryCard(offer) != null;
            sleep(20000);
            Lifecycle.resume(host, ACTIVITY);
            boolean unchecked = host.retryCard(offer) != null;
            poll(host, back);
            boolean same = back.equals(live);
            String why = host.retryCard(offer);
            check.that(open && away && unchecked && (why == null) == same && host.draft.isEmpty() && host.recipient.isEmpty(),
                    name + "a card retry left for Home needs a current check and the same unconfirmed row", why);
            if (same) settle();
            check.that(count("radio_runtime.send") == (same ? 1 : 0), name + "one deliberate retry is one request, a changed row none",
                    Python.calls.toString());

            // The same question from the editor. The draft stays, and a changed row asks before a new message.
            host = online(mode, false);
            host.draft = "Original";
            poll(host, live);
            Python.calls.clear();
            boolean asked = id.equals(host.reviewRetry(PEER, "Original"));
            Lifecycle.pause(host, ACTIVITY);
            sleep(20000);
            Lifecycle.resume(host, ACTIVITY);
            poll(host, back);
            check.that(asked && "Original".equals(host.draft) && PEER.equals(host.recipient) && host.composing
                            && host.draftSendPrompt(PEER, "Original") != null && count("radio_runtime.send") == 0,
                    name + "an editor retry left for Home keeps its draft and recipient and sends nothing", host.retryTarget(PEER, "Original"));
        }
    }

    static void wording(Check check) {
        String soon = Ux.linkWait(false, 131, false), stuck = Ux.linkWait(false, 131, true),
                server = Ux.linkWait(true, 20, true), bare = Ux.linkWait(false, -1, false),
                route = Ux.routeWait(false), routeStuck = Ux.routeWait(true);
        check.that(route.equals("The approved Wi-Fi connection is gone. Send and Announce stay off. "
                        + "Messenger is waiting for the radio status.")
                        && routeStuck.equals("The approved Wi-Fi connection is gone. Send and Announce stay off. "
                        + "The radio has not reported a loss. Tap Stop, check standby on the board and reopen "
                        + "Messenger on the RNode’s network."),
                "a connected status without its approved Wi-Fi connection says so and, once overdue, how to recover",
                routeStuck);
        check.that(soon.equals("Checking the connection… The last local radio check was about 2 min ago. "
                        + "Send and Announce wait for a new one.")
                        && stuck.equals("No current local radio check. The last local radio check was about 2 min ago. "
                        + "Send and Announce stay off. Keep Messenger open near the radio. If this does not clear, "
                        + "tap Stop, check standby on the board and reopen Messenger.")
                        && server.equals("No current server status. The last server status was less than a minute ago. "
                        + "Send and Announce stay off. Keep Messenger open and check the network. If this does not clear, "
                        + "tap Stop and reopen Messenger.")
                        && bare.startsWith("Checking the connection… This status has no local radio check."),
                "a stale status says what is missing and, once overdue, how to recover", stuck);
        // Unchanged within a minute: the text is a live region and must not be re-read every two seconds.
        check.that(Ux.linkWait(false, 61, false).equals(Ux.linkWait(false, 119, false))
                        && Ux.linkWait(false, 0, true).equals(Ux.linkWait(false, 59, true)),
                "the wait text is steady between polls", Ux.linkWait(false, 61, false));

        String once = Ux.linkHistory(1, 138000), twice = Ux.linkHistory(2, 45400), gap = Ux.linkHistory(0, 130000);
        check.that(Ux.linkHistory(0, 0) == null
                        && once.equals("Link restored once this session. About 2 min without a local radio check. "
                        + "Reception was not continuous.")
                        && twice.equals("Link restored 2 times this session. About 45 s without a local radio check. "
                        + "Reception was not continuous.")
                        && gap.equals("About 2 min without a local radio check this session. "
                        + "Reception may not have been continuous.")
                        && Ux.linkHistory(1, 0).equals("Link restored once this session. Reception was not continuous."),
                "a past recovery or unchecked gap is described as the past, apart from the current link", once);
        boolean neutral = true;
        for (String text : new String[]{soon, stuck, server, bare, once, twice, gap, WAIT, route, routeStuck}) {
            String lower = text.toLowerCase(java.util.Locale.ROOT);
            for (String claim : new String[]{"deliver", "lost", "missed", "resend", "inbox", "arriv", "online"}) {
                neutral &= !lower.contains(claim);
            }
        }
        check.that(neutral, "no link text claims that a message was delivered, lost or missed", null);
    }

    public static void main(String[] args) {
        long saved = SystemClock.offset;
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("LinkStatus");
            for (int mode : new int[]{MessengerHost.BLE, MessengerHost.WIFI}) {
                afterSleep(check, mode, true);
                afterSleep(check, mode, false);
            }
            blockedWorker(check);
            for (int mode : new int[]{MessengerHost.BLE, MessengerHost.WIFI, MessengerHost.TCP}) {
                delayedDispatch(check, mode, false);
                delayedDispatch(check, mode, true);
                pathRecovery(check, mode);
            }
            for (int mode : new int[]{MessengerHost.BLE, MessengerHost.WIFI}) {
                pathWhileAway(check, mode);
                retryWhileAway(check, mode);
            }
            tcp(check);
            // The Direct build has no background or mailbox option. Its refusals are in DirectModeTest.
            if (!BuildConfig.DIRECT) {
                background(check);
                recoveryDetails(check);
            }
            savedAndOffline(check);
            wording(check);
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        } finally {
            SystemClock.offset = saved;
        }
        System.exit(0);
    }
}
