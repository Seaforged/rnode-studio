package org.seaforged.rnode.messenger;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.content.Context;
import android.content.pm.ServiceInfo;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.Handler;
import com.chaquo.python.Python;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;

/**
 * Announce and Send dispatch through the real MessengerHost against a scripted engine. The test
 * thread plays the Android main thread. A "confirmation" is a later call made after the status
 * that enabled it has changed. Synthetic addresses and text only.
 */
public final class MessengerHostTest {
    static final Map<String, String> replies = new ConcurrentHashMap<>();
    static final List<String> events = new ArrayList<>();
    static final String PEER = "0123456789abcdef0123456789abcdef", DRAFT = "Synthetic draft\nsecond line";

    static String status(boolean connected, String extra) {
        // "@now": the scripted engine fills in a heartbeat answered as it replies. See the fake PyObject.
        return "{\"ok\":true,\"address\":\"fedcba9876543210fedcba9876543210\",\"messages\":[],\"connected\":"
                + connected + ",\"link_heard_ms\":\"@now\"" + extra + "}";
    }

    /** Run the single result the worker posts back to the main thread. */
    static void settle() throws InterruptedException {
        Runnable result = Handler.posted.poll(10, TimeUnit.SECONDS);
        if (result == null) throw new AssertionError("no engine reply");
        result.run();
    }

    static MessengerHost session(int mode, String reply) throws InterruptedException {
        return session(mode, reply, false);
    }

    static MessengerHost session(int mode, String reply, boolean reconnect) throws InterruptedException {
        MessengerHost host = new MessengerHost();
        host.foreground = true;
        host.listener = events::add;
        host.mode = mode;
        replies.put(mode == MessengerHost.TCP ? "start" : "start_radio", reply);
        if (mode == MessengerHost.TCP) host.start("server.invalid", 4242, "Test");
        else {
            if (mode == MessengerHost.WIFI) approve(host);
            host.startRadio("Test", "10.0.0.2", 915000000, 125000, 7, 5, 13, reconnect);
        }
        settle();
        return host;
    }

    /** A new Wi-Fi connection, approved on screen as the setup dialog does. Earlier sessions keep theirs. */
    static Network approve(MessengerHost host) {
        Network network = new Network(NetworkCapabilities.TRANSPORT_WIFI);
        List<Network> all = ConnectivityManager.shared.networks, earlier = new ArrayList<>(all);
        all.clear();
        all.add(network);
        String refused = host.approveWifi(network);
        all.addAll(earlier);
        if (refused != null) throw new AssertionError(refused);
        return network;
    }

    static void poll(MessengerHost host, String reply) throws InterruptedException {
        replies.put("status", reply);
        host.poll();
        settle();
    }

    static long count(String call) { return Python.calls.stream().filter(c -> c.startsWith(call)).count(); }

    /** Nothing reached the engine, the screen never showed busy, and the draft is exactly as typed. */
    static boolean untouched(MessengerHost host, String recipient) {
        return count("messenger.announce") + count("messenger.send") + count("radio_runtime.announce")
                + count("radio_runtime.send") == 0 && !events.contains("busy") && !host.busy
                && host.composing && DRAFT.equals(host.draft) && recipient.equals(host.recipient);
    }

    static void compose(MessengerHost host, String recipient) {
        host.composing = true;
        host.recipient = recipient;
        host.draft = DRAFT;
        Python.calls.clear();
        events.clear();
    }

    /** Hold the worker's result in Handler until the tap has passed the visible-state guard. */
    static void pendingPoll(Check check, MessengerHost host) throws InterruptedException {
        String exact = Ux.grouped(PEER);
        for (boolean failed : new boolean[]{false, true}) {
            for (boolean announce : new boolean[]{false, true}) {
                poll(host, status(true, ""));
                compose(host, exact);
                replies.put("status", failed ? "{\"ok\":false,\"error\":\"Status unavailable.\"}" : status(false, ""));
                host.poll();
                String reason = announce ? host.announce() : host.send(PEER, DRAFT);
                if (reason != null) throw new AssertionError("expected worker guard, got " + reason);
                settle();
                settle();
                check.that(Python.calls.equals(List.of("messenger.status")) && !host.busy && host.composing
                                && exact.equals(host.recipient) && DRAFT.equals(host.draft)
                                && host.error != null && host.error.contains(failed
                                ? "Connection status is unknown." : "The Reticulum server is not connected.")
                                && (failed ? host.statusError != null : !host.state.optBoolean("connected")),
                        "worker refuses " + (announce ? "Announce" : "Send")
                                + " after pending " + (failed ? "failed" : "offline") + " poll",
                        Python.calls + " / " + host.error);
            }
        }
    }

    /** A deterministic lifecycle change during GATT setup, before the port can be adopted. */
    static class Selected extends BluetoothDevice {
        Runnable duringConnect;

        Selected() { super(new BluetoothGatt.Peer().uart()); }

        @Override public BluetoothGatt connectGatt(Context context, boolean auto,
                android.bluetooth.BluetoothGattCallback callback, int transport) {
            BluetoothGatt next = super.connectGatt(context, auto, callback, transport);
            if (duringConnect != null) duringConnect.run();
            return next;
        }
    }

    static void bluetoothStartup(Check check) throws Exception {
        for (int scenario = 0; scenario < 4; scenario++) {
            MessengerHost host = new MessengerHost();
            Selected device = new Selected();
            try {
                host.mode = MessengerHost.BLE;
                host.foreground = true;
                host.paired = device;
                device.peer.firstDisconnectStatus = 133;
                boolean retry = scenario != 0;
                if (scenario == 1) {
                    // Simulate an immediate pause/resume, invisible to a boolean-only gate.
                    device.duringConnect = () -> { host.pauseSetup(); host.foreground = true; };
                } else if (scenario == 2) {
                    device.peer.linkStatus = 133;
                    device.peer.linkState = android.bluetooth.BluetoothProfile.STATE_DISCONNECTED;
                }
                replies.put("start_radio", status(true, ",\"stamp\":\"ready\""));
                Python.calls.clear();
                host.startRadio("Test", device, 915000000, 125000, 7, 5, 13, retry);
                settle();
                if (scenario == 3) {
                    check.that(device.connectCalls == 2 && host.state != null && host.reconnectChosen()
                                    && Python.calls.equals(List.of("radio_runtime.start_radio"))
                                    && device.peer.first.closed && device.peer.first.writes.isEmpty(),
                            "one radio start after local Bluetooth retry", Python.calls);
                    host.stop();
                    settle();
                } else {
                    check.that(device.connectCalls == (scenario == 2 ? 2 : 1)
                                    && Python.calls.isEmpty() && !host.busy && !host.reconnectChosen()
                                    && host.state == null && !host.restartRequired && host.error != null
                                    && (scenario == 1 || host.error.contains("133"))
                                    && host.error.contains("No radio settings were sent.")
                                    && device.peer.last.closed && device.peer.last.writes.isEmpty(),
                            "failed or paused start cannot enter the engine " + scenario, host.error);
                }
            } finally {
                device.peer.thread.shutdownNow();
                Python.calls.clear();
            }
        }
    }

    static void bondedRecovery(Check check) throws Exception {
        MessengerHost host = new MessengerHost();
        Selected selected = new Selected(), other = new Selected();
        host.mode = MessengerHost.BLE;
        host.foreground = true;
        host.paired = selected;
        replies.put("start_radio", status(true, ",\"stamp\":\"ready\""));
        host.startRadio("Test", selected, 915000000, 125000, 7, 5, 13, true);
        settle();
        // No worker action is in flight during the following synchronous bridge calls.
        check.that(host.state != null && selected.connectCalls == 1, "start with the selected bond", host.error);
        host.paired = other;
        BluetoothGatt first = selected.peer.last;
        boolean refused = false;
        long deadline = android.os.SystemClock.elapsedRealtime() + 120000;
        try { host.reopenBonded(deadline); } catch (IOException expected) { refused = true; }
        check.that(refused && !first.closed && selected.connectCalls == 1, "no replacement of a live port", null);
        first.drop();
        selected.peer.thread.submit(() -> {}).get(3, TimeUnit.SECONDS); // Drain the disconnect callback.
        check.that(host.reopenBonded(android.os.SystemClock.elapsedRealtime()) == null && selected.connectCalls == 1,
                "expired Bluetooth retry never dials", selected.connectCalls);
        host.foreground = false;
        check.that(first.closed && host.reopenBonded(deadline) == null && selected.connectCalls == 1,
                "background suppresses Bluetooth reopen", selected.connectCalls);
        host.foreground = true;
        host.bluetooth.adapter.enabled = false;
        check.that(host.reopenBonded(deadline) == null && selected.connectCalls == 1,
                "Bluetooth disabled waits without pairing", selected.connectCalls);
        host.bluetooth.adapter.enabled = true;
        selected.duringConnect = () -> host.foreground = false;
        check.that(host.reopenBonded(deadline) == null && selected.connectCalls == 2 && selected.peer.last.closed,
                "pause during GATT setup closes the unused port", selected.connectCalls);
        host.foreground = true;
        selected.duringConnect = () -> host.nearbyGranted = false;
        refused = false;
        try { host.reopenBonded(deadline); } catch (IOException expected) { refused = true; }
        check.that(refused && selected.connectCalls == 3 && selected.peer.last.closed,
                "permission revoked during setup closes the unused port", selected.connectCalls);
        host.nearbyGranted = true;
        selected.duringConnect = null;
        BlePort adopted = host.reopenBonded(deadline);
        check.that(adopted != null && adopted.isOpen() && selected.connectCalls == 4 && other.connectCalls == 0,
                "reopen uses only the original bond despite a changed picker", selected.connectCalls);
        BluetoothGatt current = selected.peer.last;
        host.stop();
        settle();
        check.that(current.closed && !host.canReconnect(), "Stop closes the adopted replacement", host.error);
        refused = false;
        try { host.reopenBonded(deadline); } catch (IOException expected) { refused = true; }
        check.that(refused && selected.connectCalls == 4 && other.connectCalls == 0,
                "Stop retires Bluetooth reconnect consent", selected.connectCalls);
        selected.peer.thread.shutdownNow();
        other.peer.thread.shutdownNow();
    }

    /** Android delivers the start later, on the main thread. Every result must forbid a restart. */
    static SessionService started(MessengerHost host) {
        SessionService service = new SessionService();
        service.application = host;
        if (service.onStartCommand(null, 0, 1) != Service.START_NOT_STICKY) throw new AssertionError("restartable service");
        return service;
    }

    /** The opt-in service through its whole session. Android's own enforcement needs a device check. */
    static void background(Check check) throws InterruptedException {
        NotificationManager notes = NotificationManager.shared;
        String off = "Background running is off. ", refused = "Android did not allow it.";
        MessengerHost tcp = session(MessengerHost.TCP, status(true, ""));
        compose(tcp, PEER);
        Context.services.clear();
        String why = tcp.keepRunning(true);
        check.that(why != null && !tcp.keepRunning && Context.services.isEmpty() && tcp.error.startsWith(off)
                && untouched(tcp, PEER), "a TCP session cannot opt in", why);

        MessengerHost radio = session(MessengerHost.WIFI, status(true, ",\"stamp\":\"ready\""));
        compose(radio, PEER);
        Context.services.clear();
        notes.enabled = false;
        String blocked = radio.keepRunning(true);
        notes.enabled = true;
        notes.channels.put(SessionService.CHANNEL, new NotificationChannel(SessionService.CHANNEL, "",
                NotificationManager.IMPORTANCE_NONE));
        String channel = radio.keepRunning(true);
        notes.channels.clear();
        radio.denied.add(Manifest.permission.POST_NOTIFICATIONS);
        String permission = radio.keepRunning(true);
        radio.denied.clear();
        Context.refuseStart = new IllegalStateException("not allowed in the background");
        String start = radio.keepRunning(true);
        Context.refuseStart = null;
        check.that(blocked != null && blocked.equals(channel) && blocked.equals(permission) && refused.equals(start)
                        && !radio.keepRunning && Context.services.isEmpty()
                        && (off + refused + " Keep Messenger open to receive.").equals(radio.error) && untouched(radio, PEER),
                "blocked notifications or a refused start leave it off with a reason", blocked + " / " + radio.error);
        String unknown = "Send result unknown. Check your inbox before resending.";
        radio.error = unknown;
        notes.enabled = false;
        radio.keepRunning(true);
        radio.keepRunning(true);
        notes.enabled = true;
        check.that(radio.error.equals(unknown + "\n\n" + off + blocked + " Keep Messenger open to receive."),
                "a refusal keeps an unknown send warning and states its own reason once", radio.error);

        radio.error = null;
        check.that(radio.keepRunning(true) == null && radio.keepRunning(true) == null && radio.keepRunning
                && Context.services.equals(List.of("start SessionService")), "one start for a repeated opt-in", Context.services);
        SessionService service = started(radio);
        Notification note = service.foreground;
        String shown = note == null ? "" : note.title + " " + note.text;
        check.that(!service.stopped && service.foregroundType == ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
                        && note.ongoing && note.contentIntent != null && note.contentIntent.intent.component.startsWith("launcher")
                        && (note.contentIntent.flags & PendingIntent.FLAG_IMMUTABLE) != 0
                        && notes.channels.get(SessionService.CHANNEL).getImportance() == NotificationManager.IMPORTANCE_LOW
                        && !shown.contains(PEER) && !shown.contains("fedcba98") && !shown.contains("Synthetic")
                        && !shown.contains("Test") && !shown.contains("10.0.0.2") && Python.calls.isEmpty(),
                "a generic connected-device notification that returns through the launcher", shown);

        // Home: the service alone never allows recovery, polls or resends.
        check.that(!radio.enableBackgroundRetry() && Handler.delayed.isEmpty() && !radio.canReconnect(),
                "Connect once denies background retries even after promotion", Python.calls);
        radio.foreground = false;
        radio.listener = null;
        check.that(radio.keepRunning && !radio.canReconnect() && Python.calls.isEmpty() && DRAFT.equals(radio.draft),
                "leaving the screen keeps the draft without reconnect rights or engine calls", Python.calls);
        radio.listener = events::add;
        radio.foreground = true;
        // No retry field, so this status cannot show a finished session. SessionOwnershipTest covers one.
        poll(radio, status(false, ",\"stamp\":\"ready\""));
        check.that(radio.keepRunning && Context.services.size() == 1 && radio.backgroundIssue() != null
                        && Python.calls.equals(List.of("radio_runtime.status")) && untouched(radio, PEER),
                "a lost link without retry details keeps the open session's service and draft", Context.services);
        radio.keepRunning(false);
        check.that(!radio.keepRunning && radio.error == null && Context.services.get(1).equals("stop SessionService")
                        && untouched(radio, PEER), "switching off stops only the service", Context.services);

        // A start that arrives after opting out, or in a restarted process, shows nothing and starts nothing.
        SessionService late = started(radio), restarted = started(new MessengerHost());
        check.that(late.stopped && late.foreground == null && restarted.stopped && restarted.foreground == null
                        && radio.error == null && Python.calls.equals(List.of("radio_runtime.status")),
                "a late or restarted start ends without a notification", Python.calls);

        // The link drops between the tap and the start, or Android refuses the promotion.
        for (boolean promotion : new boolean[]{false, true}) {
            MessengerHost host = session(MessengerHost.WIFI, status(true, ",\"stamp\":\"ready\""));
            compose(host, PEER);
            host.keepRunning(true);
            if (!promotion) poll(host, status(false, ",\"stamp\":\"ready\""));
            SessionService next = new SessionService();
            next.application = host;
            next.refuseForeground = promotion ? new SecurityException("missing type prerequisite") : null;
            next.onStartCommand(null, 0, 1);
            check.that(next.stopped && next.foreground == null && !host.keepRunning && events.contains("background")
                            && host.error.contains(promotion ? refused : "The radio link was lost.")
                            && Context.services.get(Context.services.size() - 1).equals("stop SessionService")
                            && untouched(host, PEER),
                    (promotion ? "a refused promotion" : "loss before the start") + " fails closed with a reason", host.error);
        }

        // Android 8 and 9 have no service types.
        Build.VERSION.SDK_INT = 28;
        MessengerHost oreo = session(MessengerHost.WIFI, status(true, ",\"stamp\":\"ready\""));
        oreo.denied.add(Manifest.permission.POST_NOTIFICATIONS);  // Not a runtime permission before Android 13.
        oreo.keepRunning(true);
        SessionService legacy = started(oreo);
        Build.VERSION.SDK_INT = 34;
        check.that(legacy.foreground != null && legacy.foregroundType == 0 && !legacy.stopped,
                "Android 8 and 9 use the untyped promotion", legacy.foregroundType);

        // Stop: the service outlives the pending shutdown, then ends once, after a single engine shutdown.
        MessengerHost closing = session(MessengerHost.WIFI, status(true, ",\"stamp\":\"ready\""));
        closing.keepRunning(true);
        compose(closing, PEER);
        Context.services.clear();
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        closing.stop();
        closing.stop();
        boolean during = closing.keepRunning && Context.services.isEmpty();
        settle();
        check.that(during && !closing.keepRunning && Context.services.equals(List.of("stop SessionService"))
                        && Python.calls.equals(List.of("radio_runtime.shutdown")) && closing.state == null,
                "Stop ends the service after one shutdown", Context.services + " " + Python.calls);
    }

    /** Drive the real main-thread timer deterministically, without waking a device. */
    static void tick() {
        if (Handler.delayed.size() != 1) throw new AssertionError("expected a single background callback");
        Handler.delayed.remove().run();
    }

    static void backgroundRecovery(Check check) throws Exception {
        MessengerHost absent = new MessengerHost();
        absent.mode = MessengerHost.WIFI;
        Python.calls.clear();
        for (boolean reconnect : new boolean[]{false, true}) {
            absent.startRadio("Test", "10.0.0.2", 915000000, 125000, 7, 5, 13, reconnect);
        }
        check.that(!absent.busy && !absent.reconnectChosen() && Python.calls.isEmpty(),
                "a background activity cannot start a new radio session", Python.calls);

        String online = status(true, ",\"stamp\":\"ready\"");
        MessengerHost radio = session(MessengerHost.WIFI, online, true);
        compose(radio, PEER);
        radio.keepRunning(true);
        check.that(radio.canReconnect() && !radio.enableBackgroundRetry() && Handler.delayed.isEmpty(),
                "a pending service start grants foreground recovery only", Python.calls);
        SessionService first = started(radio);
        radio.foreground = false;
        check.that(!radio.canReconnect() && !radio.enableBackgroundRetry() && Handler.delayed.isEmpty(),
                "promoted service still needs separate visible consent", Python.calls);
        radio.foreground = true;
        check.that(radio.enableBackgroundRetry() && radio.enableBackgroundRetry(), "explicit opt-in", radio.error);
        tick();
        check.that(!radio.polling && Python.calls.isEmpty(), "no extra poll while visible", Python.calls);

        radio.foreground = false;
        replies.put("status", status(false, ",\"reconnecting\":true"));
        tick();
        tick(); // The first response remains in the main queue.
        settle();
        check.that(radio.canReconnect() && radio.retryInBackground() && radio.state.optBoolean("reconnecting")
                        && Python.calls.equals(List.of("radio_runtime.status")) && untouched(radio, PEER),
                "one status poll survives link loss with draft untouched and no send", Python.calls);
        replies.put("status", online);
        tick();
        settle();
        Runnable stale = Handler.delayed.element();
        radio.cancelBackgroundRetry();
        check.that(!radio.canReconnect() && Handler.delayed.isEmpty() && radio.keepRunning,
                "switching off recovery leaves the existing service running", radio.error);
        radio.foreground = true;
        radio.enableBackgroundRetry();
        radio.foreground = false;
        stale.run();
        check.that(!radio.polling && Handler.delayed.size() == 1 && count("radio_runtime.status") == 2,
                "an earlier grant cannot poll or arm a second timer", Python.calls);
        first.onDestroy();
        check.that(!radio.canReconnect() && Handler.delayed.isEmpty() && !radio.keepRunning,
                "service loss immediately revokes recovery", radio.error);

        radio.foreground = true;
        radio.keepRunning(true);
        SessionService second = started(radio);
        radio.enableBackgroundRetry();
        first.onDestroy();
        radio.foreground = false;
        check.that(radio.canReconnect(), "a stale service cannot retire the new grant", radio.error);
        NotificationManager.shared.enabled = false;
        check.that(!radio.canReconnect(), "worker denies blocked notifications before next tick", radio.error);
        tick();
        NotificationManager.shared.enabled = true;
        check.that(!radio.canReconnect() && !radio.keepRunning && !radio.retryInBackground()
                        && Handler.delayed.isEmpty() && !radio.polling && untouched(radio, PEER),
                "restoring notification settings never renews a revoked grant", Python.calls);
        second.onDestroy();

        for (String reply : new String[]{status(false, ""), "{\"ok\":false,\"error\":\"Status unavailable.\"}"}) {
            MessengerHost wifi = session(MessengerHost.WIFI, online, true);
            wifi.keepRunning(true);
            started(wifi);
            wifi.enableBackgroundRetry();
            wifi.foreground = false;
            replies.put("status", reply);
            tick();
            settle();
            check.that(!wifi.canReconnect() && Handler.delayed.isEmpty() && !wifi.retryInBackground(),
                    "terminal or unknown status retires recovery", reply);
            wifi.keepRunning(false);
        }

        MessengerHost ble = new MessengerHost();
        Selected paired = new Selected();
        ble.foreground = true;
        ble.mode = MessengerHost.BLE;
        ble.paired = paired;
        replies.put("start_radio", online);
        ble.startRadio("Test", paired, 915000000, 125000, 7, 5, 13, true);
        settle();
        ble.keepRunning(true);
        started(ble);
        ble.enableBackgroundRetry();
        ble.foreground = false;
        paired.peer.last.drop();
        paired.peer.thread.submit(() -> {}).get(3, TimeUnit.SECONDS);
        paired.duringConnect = () -> ble.keepRunning(false);
        long deadline = android.os.SystemClock.elapsedRealtime() + 120000;
        check.that(ble.reopenBonded(deadline) == null && paired.connectCalls == 2 && paired.peer.last.closed
                        && !ble.canReconnect() && Handler.delayed.isEmpty(),
                "service opt-out during background BLE setup closes the new port", paired.connectCalls);
        ble.foreground = true;
        ble.keepRunning(true);
        started(ble);
        ble.enableBackgroundRetry();
        ble.foreground = false;
        paired.duringConnect = null;
        check.that(ble.reopenBonded(deadline) != null && paired.connectCalls == 3,
                "background BLE recovery reopens only the chosen bond", paired.connectCalls);
        Python.calls.clear();
        replies.put("status", online);
        tick();
        ble.stop();
        check.that(ble.keepRunning && !ble.canReconnect() && Handler.delayed.isEmpty(),
                "Stop revokes retries immediately while retaining shutdown protection", Python.calls);
        settle();
        settle();
        check.that(!ble.keepRunning && paired.peer.last.closed && Python.calls.equals(
                        List.of("radio_runtime.status", "radio_runtime.shutdown")),
                "an in-flight tick cannot restart, send or keep the service alive after Stop", Python.calls);
        paired.peer.thread.shutdownNow();
    }

    public static void main(String[] args) throws Exception {
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try { run(); }
        catch (Throwable failure) { failure.printStackTrace(); System.exit(1); }
        System.exit(0);
    }

    static void savedMessages(Check check) throws Exception {
        for (int mode : new int[]{ MessengerHost.TCP, MessengerHost.BLE, MessengerHost.WIFI }) {
            MessengerHost host = new MessengerHost();
            host.mode = mode;
            host.foreground = true;
            host.draft = DRAFT;
            host.recipient = PEER;
            host.error = "Check standby.";
            Python.calls.clear();
            replies.put("saved_messages", "{\"ok\":true,\"messages\":[{\"state\":\"unconfirmed\"}]}");
            host.readSaved();
            host.readSaved();
            host.start("server.invalid", 4242, "Test");
            host.foreground = false;
            settle();
            host.foreground = true;
            host.poll();
            host.prepare("Test");
            host.start("server.invalid", 4242, "Test");
            host.startRadio("Test", "10.0.0.2", 915000000, 125000, 7, 5, 13, true);
            check.that(host.saved != null && host.saved.length() == 1 && !host.readingSaved
                            && host.state == null && !host.busy && !host.keepRunning && !host.reconnectChosen()
                            && host.send(PEER, DRAFT) != null && host.announce() != null
                            && host.draft.equals(DRAFT) && host.recipient.equals(PEER)
                            && "Check standby.".equals(host.error)
                            && Python.calls.equals(List.of("messenger.saved_messages")),
                    "saved rows isolated from active sessions in mode " + mode, Python.calls);
            host.saved = null;
            for (String bad : List.of("broken", "{\"ok\":true}", "{\"ok\":false,\"error\":\"Unreadable\"}")) {
                replies.put("saved_messages", bad);
                host.readSaved();
                settle();
                check.that(host.saved == null && host.savedProblem != null && !host.restartRequired
                                && host.state == null && !host.busy, "history errors leave setup usable", host.savedProblem);
            }
            replies.put("saved_messages", "{\"ok\":true,\"messages\":[]}");
            host.readSaved();
            settle();
            check.that(host.savedProblem == null && host.saved.length() == 0, "empty snapshot", host.savedProblem);
            host.saved = null;
            host.mode = MessengerHost.TCP;
            replies.put("start", status(true, ""));
            host.start("server.invalid", 4242, "Test");
            settle();
            host.readSaved();
            check.that(host.state != null && host.saved == null && !host.busy
                            && Python.calls.get(Python.calls.size()-1).equals("radio_runtime.start"),
                    "normal startup after viewing history blocks a fresh read", Python.calls);
        }
        Python.calls.clear();
    }

    static void cardRetry(Check check) throws Exception {
        String id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
        String text = "Original text";
        String row = "{\"id\":\"" + id + "\",\"peer\":\"" + PEER + "\",\"outgoing\":true,"
                + "\"text\":\"" + text + "\",\"state\":\"unconfirmed\",\"retry_ts\":123.5}";
        String live = status(true, ",\"reconnects\":0").replace("\"messages\":[]", "\"messages\":[" + row + "]");
        MessengerHost host = session(MessengerHost.TCP, live);
        MessengerHost.CardRetry offer = new MessengerHost.CardRetry(host, PEER, text, id);
        Python.calls.clear();
        check.that(offer.current(host)
                        && !new MessengerHost.CardRetry(host, PEER, text + " ", id).current(host)
                        && !new MessengerHost.CardRetry(host, PEER, text, "a" + id.substring(1)).current(host),
                "only the exact live message is offered", null);
        host.recipient = PEER;
        check.that(host.retryCard(offer) != null && PEER.equals(host.recipient), "recipient untouched", null);
        host.recipient = "";
        host.draft = DRAFT;
        check.that(host.retryCard(offer) != null && DRAFT.equals(host.draft), "draft untouched", null);
        host.draft = "";
        host.foreground = false;
        check.that(host.retryCard(offer) != null, "background cannot submit a card", null);
        host.foreground = true;
        poll(host, live.replace("unconfirmed", "delivered"));
        check.that(host.retryCard(offer) != null, "late receipt cancels card retry", null);
        poll(host, live.replace("\"reconnects\":0", "\"reconnects\":1"));
        check.that(host.retryCard(offer) != null && count("messenger.send") == 0,
                "recovered session invalidates the earlier tap", Python.calls);
        offer = new MessengerHost.CardRetry(host, PEER, text, id);
        replies.put("send", live.replace("unconfirmed", "delivered").replace("\"reconnects\":0", "\"reconnects\":1"));
        check.that(host.retryCard(offer) == null && host.retryCard(offer) != null, "one dispatch only", null);
        settle();
        check.that(java.util.Arrays.equals(Python.args, new Object[]{PEER, text, id})
                        && host.retryCard(offer) != null && count("messenger.send") == 1
                        && host.draft.isEmpty() && host.recipient.isEmpty() && !host.composing,
                "one retry uses the reviewed ID with no draft left behind", Python.calls);
    }

    /** The question opened by Send message in the editor. */
    static void editorRetry(Check check) throws Exception {
        String id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
        String row = "{\"id\":\"" + id + "\",\"peer\":\"" + PEER + "\",\"outgoing\":true,"
                + "\"text\":\"" + DRAFT + "\",\"state\":\"unconfirmed\",\"retry_ts\":123.5}";
        String live = status(true, ",\"reconnects\":0").replace("\"messages\":[]", "\"messages\":[" + row + "]");
        String[] later = {live.replace("unconfirmed", "delivered"), live.replace("[" + row + "]", "[]")};
        for (String change : later) {
            MessengerHost host = session(MessengerHost.TCP, live);
            host.composing = true;
            host.draft = DRAFT;
            host.recipient = PEER;
            Python.calls.clear();
            check.that(id.equals(host.reviewRetry(PEER, DRAFT)), "the editor offers the original ID", null);
            MessengerHost.CardRetry offer = new MessengerHost.CardRetry(host, PEER, DRAFT, id);
            check.that(offer.current(host), "an open editor question is current", null);
            poll(host, change);
            check.that(!offer.current(host) && host.send(PEER, DRAFT, id) != null && count("messenger.send") == 0,
                    "a late receipt or an evicted row closes the editor question", Python.calls);
            String again = host.draftSendPrompt(PEER, DRAFT);
            check.that(again != null && again.contains("duplicate") && again.contains(Ux.grouped(PEER)),
                    "the next Send of a reviewed text asks first, never a silent second message", again);
        }
        MessengerHost host = session(MessengerHost.TCP, live);
        host.composing = true;
        host.draft = DRAFT;
        host.recipient = PEER;
        MessengerHost.CardRetry offer = new MessengerHost.CardRetry(host, PEER, DRAFT, id);
        host.draft = DRAFT + " ";
        check.that(!offer.current(host), "an edited draft is a different question", null);
        host.draft = DRAFT;
        host.recipient = "b".repeat(32);
        check.that(!offer.current(host), "another recipient is a different question", null);
        host.recipient = PEER;
        host.composing = false;
        check.that(!offer.current(host), "leaving the editor ends its question", null);
        host.composing = true;
        poll(host, live.replace("\"reconnects\":0", "\"reconnects\":1"));
        check.that(!offer.current(host), "a recovered session ends the editor question", null);
        check.that(host.reviewRetry("b".repeat(32), DRAFT) == null && host.draftSendPrompt(PEER, "Other") == null,
                "a first message to someone else needs no question", null);
    }

    /** Review A, decline a matching B, then return to A after its receipt. No Retry or Send is approved. */
    static void declinedRetarget(Check check) throws Exception {
        String other = "b".repeat(32), idA = "1".repeat(64), idB = "2".repeat(64);
        String text = DRAFT.replace("\n", "\\n");
        for (String stateB : new String[]{"unconfirmed", "queued"}) {
            String older = "{\"id\":\"" + idB + "\",\"peer\":\"" + other + "\",\"outgoing\":true,"
                    + "\"text\":\"" + text + "\",\"state\":\"" + stateB + "\",\"retry_ts\":123.5}";
            String queued = "{\"id\":\"" + idA + "\",\"peer\":\"" + PEER + "\",\"outgoing\":true,"
                    + "\"text\":\"" + text + "\",\"state\":\"queued\"}";
            String live = status(true, ",\"reconnects\":0").replace("\"messages\":[]",
                    "\"messages\":[" + older + "," + queued + "]");
            MessengerHost host = session(MessengerHost.TCP, live);
            compose(host, PEER);
            host.draftRecipient.observe(PEER, host.draft);
            check.that("queued".equals(host.reviewRetry(PEER, host.draft)) && untouched(host, PEER),
                    "the queued A copy blocks a fresh send before changing to " + stateB + " B", Python.calls);

            host.recipient = other;
            host.draftRecipient.observe(other, host.draft);
            String expected = stateB.equals("queued") ? "queued" : idB;
            String target = host.reviewRetry(other, host.draft);
            // Cancel (or Back to draft for queued B) submits nothing and does not approve the new address.
            check.that(expected.equals(target) && PEER.equals(host.draftRecipient.original()) && untouched(host, other),
                    "declining " + stateB + " B leaves the draft bound to A", target);

            poll(host, live.replace(queued, queued.replace("queued", "delivered")));
            host.recipient = PEER;
            host.draftRecipient.observe(PEER, host.draft);
            String retry = host.reviewRetry(PEER, host.draft);
            String prompt = host.draftSendPrompt(PEER, host.draft);
            org.json.JSONObject received = host.state.optJSONArray("messages").optJSONObject(1);
            check.that(received != null && idA.equals(received.optString("id")) && "delivered".equals(received.optString("state"))
                            && retry == null && expected.equals(host.retryTarget(other, host.draft))
                            && prompt != null && prompt.contains("duplicate") && prompt.contains(Ux.grouped(PEER))
                            && !prompt.contains(Ux.grouped(other)) && untouched(host, PEER),
                    "late receipt for A after declining " + stateB + " B still requires confirmation", prompt);
            host.draftRecipient.clear();
            host.draftRecipient.observe(PEER, DRAFT);
            check.that(host.draftSendPrompt(PEER, DRAFT) == null,
                    "an explicitly discarded draft leaves no stale warning from " + stateB + " B", null);
        }
    }

    /** The restored screen of a session whose process is gone. Simulated with a new host. */
    static void closedEarly(Check check) throws Exception {
        MessengerHost fresh = new MessengerHost();
        fresh.closedEarly(true, true, false, false, false, false);
        String radio = fresh.error;
        check.that(radio != null && radio.contains("Radio off not confirmed. Check standby on the board")
                        && radio.contains("draft text may be missing") && radio.contains("Nothing is resent automatically.")
                        && radio.contains("Saved messages") && fresh.state == null && fresh.draft.isEmpty(),
                "a session that ended without Stop is reported on setup with what to check", radio);
        fresh = new MessengerHost();
        fresh.closedEarly(false, false, false, false, false, false);
        check.that(fresh.error != null && !fresh.error.contains("board") && !fresh.error.contains("draft"),
                "a TCP session without a draft names neither", fresh.error);
        MessengerHost live = session(MessengerHost.TCP, status(true, ""));
        live.closedEarly(true, true, false, false, false, false);
        check.that(live.error == null, "a rotation with the session still running reports nothing", live.error);
        fresh = new MessengerHost();
        fresh.error = "Earlier";
        fresh.closedEarly(true, true, false, false, false, false);
        check.that("Earlier".equals(fresh.error), "an existing startup error is not replaced", fresh.error);
        MessengerHost doubted = new MessengerHost(), plain = new MessengerHost();
        doubted.closedEarly(true, false, false, false, true, true);
        plain.closedEarly(true, false, false, false, true, false);
        doubted.foreground = true;
        replies.put("saved_messages", "{\"ok\":true,\"messages\":[]}");
        doubted.readSaved();
        settle();
        check.that(doubted.saved != null && doubted.savedIncomplete() && !plain.savedIncomplete()
                        && !new MessengerHost().savedIncomplete(),
                "Saved messages is marked incomplete only after a history failure", doubted.error);
    }

    /** Android may save an open editor before the main thread accepts a successful send reply. */
    static void closedDuringSend(Check check, int mode) throws Exception {
        MessengerHost host = session(mode, status(true, ""));
        compose(host, PEER);
        host.draft = "Synthetic";
        String row = "{\"id\":\"" + "a".repeat(64) + "\",\"peer\":\"" + PEER + "\",\"outgoing\":true,"
                + "\"text\":\"Synthetic\",\"state\":\"delivered\"}";
        replies.put("send", status(true, "").replace("\"messages\":[]", "\"messages\":[" + row + "]"));
        String refusal = host.send(PEER, host.draft);
        Runnable accepted = Handler.posted.poll(10, TimeUnit.SECONDS);
        if (accepted == null) throw new AssertionError("missing send reply");
        // What MainActivity.onSaveInstanceState stores while the callback is queued.
        boolean[] open = host.openSession();
        boolean session = open != null, radio = host.mode != MessengerHost.TCP, draft = session && open[1];
        boolean inFlight = refusal == null && host.busy && session && draft;
        accepted.run();
        replies.remove("send");
        MessengerHost restored = new MessengerHost();
        if (session) restored.closedEarly(open[0], draft, open[2], open[3], open[4], open[5]);
        String notice = restored.error;
        check.that(inFlight && host.draft.isEmpty() && host.state.optJSONArray("messages").length() == 1
                        && "delivered".equals(host.state.optJSONArray("messages").optJSONObject(0).optString("state"))
                        && count(radio ? "radio_runtime.send" : "messenger.send") == 1
                        && notice != null && notice.contains("draft text may be missing")
                        && notice.contains("it may have arrived") && !notice.contains("unsent")
                        && notice.contains("Nothing is resent automatically.")
                        && notice.contains("Check Saved messages before sending again."),
                (radio ? "Wi-Fi" : "TCP") + " a saved draft flag cannot establish non-delivery", notice);
    }

    /** Separate this session's unresolved sends from old history and path lookup state. */
    static void closureSends(Check check, int mode) throws Exception {
        String link = LinkStatusTest.NAMES[mode] + ": ";
        String older = "a".repeat(64), fresh = "b".repeat(64);
        String old = "{\"id\":\"" + older + "\",\"peer\":\"" + PEER + "\",\"text\":\"Old\","
                + "\"outgoing\":true,\"state\":\"unconfirmed\",\"timestamp\":1,\"retry_ts\":1.25}";
        String first = old.replace(older, fresh).replace("Old", "Fresh");
        String initial = status(true, "").replace("\"messages\":[]", "\"messages\":[" + old + "]");
        String both = initial.replace(old, old + "," + first);
        MessengerHost host = LinkStatusTest.online(mode, false);
        host.composing = false;
        host.draft = host.recipient = "";
        host.draftRecipient.clear();
        poll(host, initial);
        check.that(!host.openSession()[2], link + "older history alone is silent", host.error);
        replies.put("send", "{\"ok\":false,\"error\":\"Path requested.\",\"path_peer\":\"" + PEER
                + "\",\"path_state\":\"missing_path\"}");
        String problem = host.retryCard(new MessengerHost.CardRetry(host, PEER, "Old", older));
        boolean waiting = problem == null && host.openSession()[2];
        settle();
        check.that(waiting && host.error.contains("Retry not submitted.") && !host.openSession()[2],
                link + "a pending retry warrants caution only until refused", host.error);
        replies.put("send", both.replace(first, first.replace("unconfirmed", "queued")));
        compose(host, PEER);
        host.draft = "Fresh";
        problem = host.send(PEER, host.draft);
        if (problem != null) throw new AssertionError(problem);
        settle();
        boolean queued = host.openSession()[2] && host.draft.isEmpty();
        poll(host, both.replace("\"connected\":true", "\"connected\":false"));
        boolean interrupted = host.openSession()[2];
        poll(host, both);
        check.that(queued && interrupted && host.openSession()[2],
                link + "unconfirmed still names a submission after disconnect or proof exhaustion", host.error);
        poll(host, both.replace(first, first.replace("unconfirmed", "delivered")));
        check.that(!host.openSession()[2], link + "a receipt retires only the new submission", host.error);
        replies.put("send", initial);
        problem = host.retryCard(new MessengerHost.CardRetry(host, PEER, "Old", older));
        if (problem != null) throw new AssertionError(problem);
        settle();
        boolean retried = host.openSession()[2];
        poll(host, initial.replace("unconfirmed", "failed"));
        check.that(retried && !host.openSession()[2], link + "an accepted retry is tracked until terminal", host.error);

        String x = old.replace(older, "c".repeat(64)).replace("Old", "One");
        String y = old.replace(older, "d".repeat(64)).replace("Old", "Two");
        String one = initial.replace(old, x), two = initial.replace(old, x + "," + y);
        for (String body : new String[]{"One", "Two"}) {
            replies.put("send", body.equals("One") ? one : two);
            compose(host, PEER);
            host.draft = body;
            problem = host.send(PEER, body);
            if (problem != null) throw new AssertionError(problem);
            settle();
        }
        poll(host, two.replace(y, y.replace("unconfirmed", "delivered")));
        boolean another = host.openSession()[2];
        poll(host, status(true, ""));
        check.that(another && !host.openSession()[2],
                link + "proof for the latest preserves the prior send until history eviction", host.error);
        // A poll can be the first trusted view of the send. No earlier queued row was visible.
        poll(host, one.replace("unconfirmed", "queued"));
        host.draft = "Another";
        boolean during = host.openSession()[1] && host.openSession()[2];
        poll(host, one);
        boolean after = host.openSession()[1] && host.openSession()[2];
        poll(host, one.replace("unconfirmed", "delivered"));
        check.that(during && after && host.openSession()[1] && !host.openSession()[2],
                link + "a polled queue survives proof exhaustion alongside a new draft until receipt", host.error);
    }

    /** A card retry can find no path. Its notice follows the lookup without an editor. */
    static void cardPath(Check check) throws Exception {
        String id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
        String row = "{\"id\":\"" + id + "\",\"peer\":\"" + PEER + "\",\"outgoing\":true,"
                + "\"text\":\"Original text\",\"state\":\"unconfirmed\",\"retry_ts\":123.5}";
        String live = status(true, ",\"reconnects\":0,\"path_peer\":\"" + PEER + "\",\"path_state\":\"missing_path\"")
                .replace("\"messages\":[]", "\"messages\":[" + row + "]");
        String known = live.replace("missing_path", "known");
        MessengerHost host = session(MessengerHost.TCP, live);
        Python.calls.clear();
        replies.put("send", "{\"ok\":false,\"error\":\"Path requested.\",\"path_peer\":\"" + PEER
                + "\",\"path_state\":\"missing_path\"}");
        host.retryCard(new MessengerHost.CardRetry(host, PEER, "Original text", id));
        settle();
        check.that(host.error != null && host.error.contains("Path requested. Retry not submitted."),
                "a pending lookup makes no claim about the original delivery", host.error);
        poll(host, known);
        check.that(host.error != null && host.error.contains("Path found for the last request. Retry not submitted.")
                        && host.error.contains("Tap the message")
                        && !host.error.contains("Send message") && count("messenger.send") == 1,
                "a found path sends nothing and names the card", host.error);
        LinkStatusTest.sleep(31000);
        poll(host, known);
        check.that(host.error != null && !host.error.contains("Path found") && !host.error.contains("Path requested")
                        && count("messenger.send") == 1, "an expired card lookup stops waiting", host.error);
        check.that(host.error != null && host.error.contains("path was found") && host.error.contains("Check the message’s status")
                        && !host.error.contains("Send message"),
                "a path found for a card names the card after the lookup window ends", host.error);
        poll(host, known.replace("unconfirmed", "delivered"));
        check.that(host.error != null && host.error.startsWith("Retry not submitted.")
                        && !host.error.contains("tap it again") && count("messenger.send") == 1,
                "a proof after expiry leaves no instruction to tap a delivered card", host.error);
        host = session(MessengerHost.TCP, live);
        host.retryCard(new MessengerHost.CardRetry(host, PEER, "Original text", id));
        settle();
        host.error = null;  // showEditor and showInbox clear it.
        host.composing = true;
        poll(host, known);
        check.that(host.error == null, "a card lookup never reports into an editor", host.error);

        for (boolean foundFirst : new boolean[]{false, true}) {
            host = session(MessengerHost.TCP, live);
            Python.calls.clear();
            host.retryCard(new MessengerHost.CardRetry(host, PEER, "Original text", id));
            settle();
            if (foundFirst) poll(host, known);
            poll(host, live);
            LinkStatusTest.sleep(31000);
            poll(host, known);
            check.that(host.error != null && host.error.startsWith("Retry not submitted. Check the address")
                            && !host.error.contains("found") && count("messenger.send") == 1,
                    "a missing or lost path stays lost at expiry without another submission", host.error);
            poll(host, known.replace("unconfirmed", "delivered"));
            check.that(host.error != null && host.error.contains("status")
                            && !host.error.contains("try again") && !host.error.contains("Tap the message")
                            && host.retryTarget(PEER, "Original text") == null && count("messenger.send") == 1,
                    "a proof after a failed lookup leaves no instruction to retry", host.error);
        }

        // A path request refused this retry. An older attempt can still acquire a proof under the same ID.
        for (String changed : new String[]{known.replace("unconfirmed", "delivered"),
                known.replace(id, "b".repeat(64))}) {
            host = session(MessengerHost.TCP, live);
            Python.calls.clear();
            host.retryCard(new MessengerHost.CardRetry(host, PEER, "Original text", id));
            settle();
            poll(host, known);
            boolean offered = host.error != null && host.error.contains("Tap the message");
            poll(host, changed);
            check.that(offered && host.error != null && host.error.contains("Retry not submitted")
                            && !host.error.contains("Tap the message") && count("messenger.send") == 1,
                    "a receipt or replacement row cancels the card lookup guidance", host.error);
            LinkStatusTest.sleep(31000);
            poll(host, changed);
            check.that(host.error != null && host.error.contains("Retry not submitted")
                            && !host.error.contains("tap it again") && count("messenger.send") == 1,
                    "lookup expiry cannot re-offer an obsolete card", host.error);
        }
        replies.remove("send");
    }

    static void run() throws Exception {
        Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
        Check check = new Check("MessengerHost");
        savedMessages(check);
        String offline = "The Reticulum server is not connected.", unknown = "Connection status is unknown.",
                pending = "Wait for the current operation to finish.", lost = "The radio link was lost.";

        // A stale confirmation must be refused before reaching the engine.
        MessengerHost tcp = session(MessengerHost.TCP, status(true, ",\"destination_stamp\":null"));
        check.that(tcp.unavailable(true) == null && tcp.unavailable(false) == null, "TCP controls available while connected",
                tcp.unavailable(true));
        String grouped = Ux.grouped(PEER);  // The exact text the user typed, not the normalized address.
        compose(tcp, grouped);
        poll(tcp, status(false, ",\"destination_stamp\":null"));
        String announce = tcp.announce(), send = tcp.send(PEER, DRAFT);
        check.that(offline.equals(announce) && tcp.error == null && untouched(tcp, grouped),
                "an Announce confirmation left open across a TCP disconnect is refused", announce + " " + Python.calls);
        check.that(offline.equals(send) && untouched(tcp, grouped),
                "Send after loss while composing keeps the exact recipient and draft", send + " " + Python.calls);
        poll(tcp, "{\"ok\":false,\"error\":\"Status unavailable.\"}");
        announce = tcp.announce();
        send = tcp.send(PEER, DRAFT);
        check.that(unknown.equals(announce) && unknown.equals(send) && untouched(tcp, grouped),
                "an uncertain status refuses both, keeping the draft", announce + " / " + send);
        poll(tcp, status(true, ",\"destination_stamp\":null"));
        check.that(tcp.statusError == null && tcp.unavailable(false) == null && untouched(tcp, grouped),
                "status recovery re-enables both without announcing or sending", Python.calls);

        // A fresh tap after recovery. A repeated tap while it is pending is refused, so the engine sees one call.
        replies.put("announce", status(true, ",\"destination_stamp\":\"pending\""));
        announce = tcp.announce();
        String again = tcp.announce();
        settle();
        check.that(announce == null && pending.equals(again) && count("messenger.announce") == 1 && tcp.tcpAnnounceAt >= 0,
                "one explicit TCP announce for a repeated tap", again + " " + Python.calls);
        check.that(tcp.unavailable(true) == null, "TCP still allows an explicit announce while its stamp is pending",
                tcp.unavailable(true));

        // A status poll already in flight does not block Send. The worker keeps their order.
        replies.put("send", status(true, ",\"destination_stamp\":\"pending\""));
        Python.calls.clear();
        tcp.poll();
        send = tcp.send(PEER, DRAFT);
        again = tcp.send(PEER, DRAFT);
        settle();
        settle();
        check.that(send == null && pending.equals(again) && count("messenger.send " + PEER + " " + DRAFT) == 1
                        && Python.calls.indexOf("messenger.status") < Python.calls.indexOf("messenger.send " + PEER + " " + DRAFT),
                "one explicit send of the exact text, after the pending status", Python.calls);
        check.that(tcp.draft.isEmpty() && tcp.recipient.isEmpty() && !tcp.composing,
                "an accepted send still clears the draft", tcp.draft);
        pendingPoll(check, tcp);

        // Radio: stamp and write gating, then loss while a confirmation or draft is open.
        MessengerHost radio = session(MessengerHost.WIFI, status(true, ",\"stamp\":\"working\",\"awaiting_write\":false"));
        compose(radio, PEER);
        announce = radio.announce();
        check.that("The address stamp is not ready.".equals(announce) && radio.unavailable(false) == null && untouched(radio, PEER),
                "a pending stamp refuses Announce but not Send", announce);
        poll(radio, status(true, ",\"stamp\":\"ready\",\"awaiting_write\":false"));
        check.that(radio.unavailable(true) == null, "a ready stamp allows Announce", radio.unavailable(true));
        replies.put("announce", status(true, ",\"stamp\":\"ready\",\"awaiting_write\":true"));
        announce = radio.announce();
        again = radio.announce();
        settle();
        String waiting = radio.announce();
        check.that(announce == null && pending.equals(again) && count("radio_runtime.announce") == 1
                        && "The previous announcement is still waiting for a local write.".equals(waiting),
                "one radio announce for repeated taps, then held for its local write", waiting + " " + Python.calls);
        poll(radio, status(true, ",\"stamp\":\"ready\",\"awaiting_write\":false,\"write_unconfirmed\":true"));
        check.that(radio.unavailable(true) == null, "an unconfirmed write still allows a deliberate retry", radio.unavailable(true));
        compose(radio, PEER);
        poll(radio, status(false, ",\"stamp\":\"ready\",\"awaiting_write\":false"));
        announce = radio.announce();
        send = radio.send(PEER, DRAFT);
        check.that(lost.equals(announce) && lost.equals(send) && untouched(radio, PEER),
                "radio loss refuses a stale confirmation and keeps the draft", announce + " / " + send);
        poll(radio, status(true, ",\"stamp\":\"ready\",\"reconnecting\":true"));
        announce = radio.announce();
        send = radio.send(PEER, DRAFT);
        check.that(announce != null && send != null && untouched(radio, PEER),
                "reconnecting overrides stale connected for both controls", announce + " / " + send);
        poll(radio, status(true, ",\"stamp\":\"ready\",\"reconnecting\":false"));
        check.that(radio.unavailable(true) == null && radio.unavailable(false) == null && untouched(radio, PEER),
                "reconnect completion enables the controls without dispatch", Python.calls);
        for (boolean isAnnounce : new boolean[]{false, true}) {
            poll(radio, status(true, ",\"stamp\":\"ready\",\"reconnects\":2"));
            compose(radio, grouped);
            replies.put("status", status(true, ",\"stamp\":\"ready\",\"reconnects\":3"));
            radio.poll();
            String reason = isAnnounce ? radio.announce() : radio.send(PEER, DRAFT);
            if (reason != null) throw new AssertionError("expected radio worker guard, got " + reason);
            settle();
            settle();
            check.that(Python.calls.equals(List.of("radio_runtime.status"))
                            && !radio.busy && radio.composing && DRAFT.equals(radio.draft) && grouped.equals(radio.recipient)
                            && radio.error != null && radio.error.contains("The radio session changed."),
                    (isAnnounce ? "Announce" : "Send") + " cannot cross a completed recovery",
                    radio.error + " / " + Python.calls);
        }

        // The link drops after the last status but before dispatch. The engine refuses and the draft stays.
        MessengerHost late = session(MessengerHost.WIFI,status(true, ",\"stamp\":\"ready\",\"awaiting_write\":false"));
        compose(late, PEER);
        replies.put("send", "{\"ok\":false,\"error\":\"Radio offline.\"}");
        check.that(late.send(PEER, DRAFT) == null, "dispatch under the last known status", null);
        settle();
        check.that("Radio offline.".equals(late.error) && late.composing && DRAFT.equals(late.draft) && PEER.equals(late.recipient),
                "an engine refusal keeps the draft", late.error);
        replies.put("send", "not JSON");
        late.send(PEER, DRAFT);
        settle();
        check.that(late.error != null && late.error.startsWith("Send result unknown") && DRAFT.equals(late.draft),
                "an unknown result keeps the draft and the duplicate warning", late.error);

        // The list on screen decides whether the same text is a repeat. Only a row without a receipt counts.
        String other = "11223344556677889900aabbccddeeff";
        StringBuilder rows = new StringBuilder();
        String[][] history = {{"a", PEER, "true", "Same text", "unconfirmed"}, {"b", PEER, "false", "Heard", "received"},
                {"c", PEER, "true", "Acknowledged", "delivered"}, {"d", PEER, "true", "Twice", "failed"},
                {"e", PEER, "true", "Twice", "delivered"}, {"f", PEER, "true", "Waiting", "queued"},
                {"g", PEER, "true", "Lost", "failed"}, {"h", PEER, "false", "Echo", "received"},
                // The contact quoting the lost text back is not a receipt for it.
                {"i", PEER, "false", "Lost", "received"}};
        for (String[] row : history) {
            rows.append(rows.length() == 0 ? "" : ",").append("{\"id\":\"").append(row[0]).append("\",\"peer\":\"")
                    .append(row[1]).append("\",\"outgoing\":").append(row[2]).append(",\"text\":\"").append(row[3])
                    .append("\",\"state\":\"").append(row[4]).append("\",\"timestamp\":1}");
        }
        String liveRows = status(true, ",\"stamp\":\"ready\",\"awaiting_write\":false").replace("\"messages\":[]",
                "\"messages\":[" + rows + "]");
        poll(late, liveRows);
        check.that("unconfirmed".equals(late.unconfirmedCopy(PEER, "Same text")) && "queued".equals(late.unconfirmedCopy(PEER, "Waiting"))
                        && "failed".equals(late.unconfirmedCopy(PEER, "Lost")),
                "the same text to the same address without a receipt is found, whatever left it unconfirmed", null);
        check.that(late.unconfirmedCopy(PEER, "Same text ") == null && late.unconfirmedCopy(PEER, "same text") == null
                        && late.unconfirmedCopy(other, "Same text") == null && late.unconfirmedCopy(PEER, "New text") == null
                        && late.unconfirmedCopy(PEER, "Acknowledged") == null && late.unconfirmedCopy(PEER, "Heard") == null
                        && late.unconfirmedCopy(PEER, "Echo") == null && late.unconfirmedCopy(PEER, "Twice") == null,
                "a fresh text, another address, an acknowledged copy and an incoming message never count as a repeat", null);
        check.that(new MessengerHost().unconfirmedCopy(PEER, "Same text") == null, "no list, no repeat", null);
        long sendsBefore = count("radio_runtime.send");
        check.that("unknown".equals(late.retryTarget(PEER, "Same text"))
                        && "queued".equals(late.retryTarget(PEER, "Waiting"))
                        && late.retryTarget(PEER, "Lost") == null
                        && late.retryTarget(PEER, "Heard") == null,
                "legacy and pending sends cannot silently create another message ID", null);
        String retryKey = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
        String withRetry = liveRows.replace("\"id\":\"a\"", "\"retry_ts\":123.5,\"id\":\"" + retryKey + "\"");
        poll(late, withRetry);
        check.that(retryKey.equals(late.retryTarget(PEER, "Same text")) && late.retryTarget(other, "Same text") == null
                        && late.retryTarget(PEER, "Same text ") == null && late.send(PEER, "Same text") != null
                        && late.send(PEER, "Same text", "bad") != null && count("radio_runtime.send") == sendsBefore,
                "an explicit retry is bound to the exact peer, text and original ID", null);
        String uncertainCopy = late.draftSendPrompt(PEER, "Same text");
        check.that(uncertainCopy.contains("could not confirm") && uncertainCopy.contains("Delivery unconfirmed"),
                "a lost bridge reply and a matching row both remain visible", uncertainCopy);
        late.draftRecipient.restore(other, false);
        String pendingCopy = late.draftSendPrompt(PEER, "Same text");
        check.that(pendingCopy.contains(Ux.grouped(other)) && pendingCopy.contains(Ux.grouped(PEER))
                        && pendingCopy.contains("duplicate") && !pendingCopy.contains("could not confirm"),
                "a manual redirect to a repeated message reviews both risks", pendingCopy);
        poll(late, liveRows.replace("\"unconfirmed\"", "\"delivered\""));
        String afterReceipt = late.draftSendPrompt(PEER, "Same text");
        check.that(late.retryTarget(PEER, "Same text") == null && late.send(PEER, "Same text", retryKey) != null,
                "a late receipt closes the manual retry route", null);
        check.that(!pendingCopy.equals(afterReceipt) && afterReceipt.equals(late.draftRecipient.sendPrompt(PEER))
                        && !afterReceipt.contains("duplicate"), "a late receipt invalidates the earlier combined question", afterReceipt);
        late.draftRecipient.approve(PEER);
        check.that(late.draftSendPrompt(PEER, "Same text") == null && count("radio_runtime.send") == sendsBefore,
                "after approval and receipt no warning remains, and neither one sends", null);

        // Shutdown and its pending operation. Nothing else reaches the engine.
        MessengerHost closing = session(MessengerHost.TCP, status(true, ""));
        compose(closing, PEER);
        replies.put("shutdown", "{\"ok\":true}");
        closing.stop();
        events.clear();
        announce = closing.announce();
        send = closing.send(PEER, DRAFT);
        settle();
        String after = closing.announce();
        check.that("Messenger is stopping.".equals(announce) && "Messenger is stopping.".equals(send) && "Messenger is stopping.".equals(after)
                        && Python.calls.equals(List.of("radio_runtime.shutdown")),
                "Stop refuses confirmations before and after shutdown", Python.calls);

        // Offline preparation and a consumed RNS process never dispatch either action.
        MessengerHost prepared = new MessengerHost();
        prepared.mode = MessengerHost.BLE;
        replies.put("prepare", "{\"ok\":true,\"address\":\"fedcba9876543210fedcba9876543210\",\"messages\":[],"
                + "\"connected\":false,\"offline\":true,\"stamp\":\"working\"}");
        prepared.prepare("Test");
        settle();
        MessengerHost failed = new MessengerHost();
        replies.put("start", "{\"ok\":false,\"error\":\"Refused.\",\"restart_required\":true}");
        failed.start("server.invalid", 4242, "Test");
        settle();
        Python.calls.clear();
        check.that("Messenger is not connected.".equals(prepared.announce()) && "Messenger is not connected.".equals(failed.send(PEER, DRAFT))
                        && failed.restartRequired && Python.calls.isEmpty(),
                "offline preparation and a required restart dispatch nothing", Python.calls);
        bluetoothStartup(check);
        bondedRecovery(check);
        // The Direct build has no background or mailbox option. Its refusals are in DirectModeTest.
        if (!BuildConfig.DIRECT) {
            background(check);
            backgroundRecovery(check);
        }
        cardRetry(check);
        editorRetry(check);
        declinedRetarget(check);
        cardPath(check);
        closureSends(check, MessengerHost.BLE);
        closureSends(check, MessengerHost.WIFI);
        closedEarly(check);
        closedDuringSend(check, MessengerHost.TCP);
        closedDuringSend(check, MessengerHost.WIFI);
        check.done();
    }
}
