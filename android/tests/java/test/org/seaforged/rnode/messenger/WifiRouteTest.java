package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.compose;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.events;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.started;
import static org.seaforged.rnode.messenger.MessengerHostTest.untouched;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ENDED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.FAILED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ONLINE;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.OVER;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.PARTIAL;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.RETRYING;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.away;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.elapse;

import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.ParcelFileDescriptor;
import android.os.Build;
import android.os.Handler;
import android.os.SystemClock;
import com.chaquo.python.Python;
import java.util.List;

/**
 * Which Android Wi-Fi connection a direct session may use. The real MessengerHost and WifiRoute run
 * against fake Android networks and the scripted engine of MessengerHostTest. A rejoined network is
 * a new Network object, as on Android. bindWifi is called here as Python calls it for each socket.
 * Real routing, a real rejoin and the dialogs need a device check.
 */
public final class WifiRouteTest {
    static final ConnectivityManager android = ConnectivityManager.shared;
    static final String REFUSED = "Messenger cannot approve a Wi-Fi network now.";

    static Network wifi() { return new Network(NetworkCapabilities.TRANSPORT_WIFI); }

    static void connected(Network... now) {
        android.networks.clear();
        android.networks.addAll(List.of(now));
    }

    static MessengerHost setup() {
        MessengerHost host = new MessengerHost();
        host.foreground = true;
        host.listener = events::add;
        host.mode = MessengerHost.WIFI;
        Python.calls.clear();
        return host;
    }

    static void start(MessengerHost host, boolean reconnect) {
        host.startRadio("Test", "10.0.0.2", 915000000, 125000, 7, 5, 13, reconnect);
    }

    /** An online session on the approved connection, with a draft in the editor. */
    static MessengerHost online(Network approved, boolean reconnect) throws InterruptedException {
        connected(approved);
        MessengerHost host = setup();
        replies.put("start_radio", ONLINE);
        if (host.approveWifi(approved) != null) throw new AssertionError("no approval");
        start(host, reconnect);
        settle();
        compose(host, PEER);
        return host;
    }

    static boolean idle(MessengerHost host) { return !host.busy && Python.calls.isEmpty() && host.state == null; }

    static void setupApproval(Check check) throws InterruptedException {
        Network cell = new Network(NetworkCapabilities.TRANSPORT_CELLULAR);
        Network vpn = new Network(NetworkCapabilities.TRANSPORT_VPN, NetworkCapabilities.TRANSPORT_WIFI);
        Network a = wifi(), b = wifi();

        MessengerHost host = setup();
        connected(a);
        start(host, true);
        check.that(idle(host) && !host.bindWifi(40) && a.bound.isEmpty(),
                "a connected Wi-Fi network is not used before it is approved", Python.calls);

        connected(cell, vpn);
        WifiRoute none = WifiRoute.offer(host);
        String refusal = host.approveWifi(vpn);
        start(host, true);
        check.that(none.network == null && WifiRoute.NONE.equals(none.problem) && WifiRoute.NONE.equals(refusal)
                        && idle(host), "mobile data and a VPN are never offered or approved", none.problem);

        connected(cell, a, b);
        WifiRoute several = WifiRoute.offer(host);
        refusal = host.approveWifi(a);
        start(host, true);
        check.that(several.network == null && WifiRoute.SEVERAL.equals(several.problem)
                        && WifiRoute.SEVERAL.equals(refusal) && idle(host),
                "two connected Wi-Fi networks block the start instead of a guess", several.problem);

        connected(a);
        android.denied = true;
        WifiRoute denied = WifiRoute.offer(host);
        refusal = host.approveWifi(a);
        start(host, true);
        android.denied = false;
        check.that(denied.network == null && denied.problem != null && denied.problem.equals(refusal) && idle(host),
                "an unreadable network list blocks the start", denied.problem);

        connected(cell, vpn, a);
        WifiRoute offer = WifiRoute.offer(host);
        a.address = null;
        String bare = WifiRoute.offer(host).label;
        a.address = "10.0.0.7";
        check.that(offer.network == a && offer.problem == null
                        && "Wi-Fi wlan0 (this phone: 10.0.0.7/24)".equals(offer.label)
                        && "Wi-Fi wlan0 (no IPv4 address yet)".equals(bare),
                "the single Wi-Fi connection is offered with its interface and phone address", offer.label);

        a.address = "10.0.0.9";
        refusal = host.approveShownWifi(offer);
        check.that(WifiRoute.READDRESSED.equals(refusal) && idle(host) && !host.bindWifi(41) && a.bound.isEmpty(),
                "a setup tap cannot approve changed text on the same connection", refusal);
        a.address = "10.0.0.7";
        connected(cell, b);  // The dialog still names A.
        refusal = host.approveShownWifi(offer);
        start(host, true);
        check.that(WifiRoute.CHANGED.equals(refusal) && idle(host) && !host.bindWifi(41) && b.bound.isEmpty(),
                "a network replaced while the dialog was open is not approved", refusal);

        connected(a);
        host.foreground = false;
        refusal = host.approveWifi(a);
        host.foreground = true;
        check.that(REFUSED.equals(refusal) && !host.bindWifi(42), "nothing is approved from the background", refusal);

        replies.put("start_radio", ONLINE);
        refusal = host.approveShownWifi(offer);
        start(host, true);
        boolean bound = host.bindWifi(43);
        settle();
        check.that(refusal == null && bound && a.bound.equals(List.of(43)) && ParcelFileDescriptor.open == 0
                        && Python.calls.equals(List.of("radio_runtime.start_radio")) && host.state != null,
                "the approved connection starts one session and binds its socket", a.bound + " " + Python.calls);

        connected(cell, b);  // Lost and replaced after validation, before the dial.
        boolean later = host.bindWifi(44);
        connected(cell);
        check.that(!later && !host.bindWifi(45) && b.bound.isEmpty() && a.bound.equals(List.of(43))
                        && ParcelFileDescriptor.open == 0,
                "a lost or replaced connection binds no socket, on any network", a.bound + " " + b.bound);

        connected(a);
        MessengerHost failed = setup();
        replies.put("start_radio", "{\"ok\":false,\"error\":\"Could not connect.\",\"restart_required\":false}");
        failed.approveWifi(a);
        start(failed, true);
        settle();
        Python.calls.clear();
        start(failed, true);
        check.that(failed.error != null && idle(failed) && !failed.bindWifi(46) && !failed.reconnectChosen(),
                "a failed start ends the approval", failed.error);
    }

    static void recovery(Check check) throws InterruptedException {
        Network a = wifi(), b = wifi(), c = wifi();
        MessengerHost host = online(a, true);
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        SessionService service = started(host);
        if (!host.enableBackgroundRetry()) throw new AssertionError("no retry grant");
        poll(host, RETRYING);
        boolean visible = host.canReconnect() && host.wifiResume() == null && host.bindWifi(50);
        host.foreground = false;
        boolean granted = host.canReconnect();
        host.foreground = true;
        check.that(visible && granted && a.bound.equals(List.of(50)),
                "an idle drop on the same connection retries under the existing consent, on screen or away", a.bound);

        connected();
        WifiRoute gone = host.wifiResume();
        check.that(!host.canReconnect() && !host.bindWifi(51) && gone != null && gone.network == null
                        && WifiRoute.NONE.equals(gone.problem) && host.state.optBoolean("reconnecting"),
                "a lost connection pauses retries and says to rejoin", gone == null ? null : gone.problem);

        connected(b);  // The same address may now be another device, or the same network rejoined.
        WifiRoute resume = host.wifiResume();
        boolean blocked = !host.canReconnect() && !host.bindWifi(52) && host.retryInBackground();
        host.foreground = false;
        String away = host.approveWifi(b);
        boolean hidden = !host.canReconnect() && !host.bindWifi(53);
        host.foreground = true;
        check.that(blocked && hidden && REFUSED.equals(away) && b.bound.isEmpty() && resume != null
                        && resume.network == b && resume.problem == null && untouched(host, PEER),
                "a replacement connection is never used without a tap on screen, even with background retries on",
                b.bound + " " + away);

        connected(b, c);
        WifiRoute two = host.wifiResume();
        String guess = host.approveWifi(b);
        check.that(two != null && two.network == null && WifiRoute.SEVERAL.equals(two.problem)
                        && WifiRoute.SEVERAL.equals(guess) && !host.canReconnect() && !host.bindWifi(54),
                "two candidate connections cannot be approved", guess);

        connected(c);  // The dialog still names B.
        String stale = host.approveWifi(b);
        check.that(WifiRoute.CHANGED.equals(stale) && !host.canReconnect() && !host.bindWifi(55)
                        && c.bound.isEmpty() && b.bound.isEmpty(),
                "an approval for a connection that has since changed is refused", stale);

        connected(b);
        String approved = host.approveWifi(b);
        boolean resumed = host.canReconnect() && host.wifiResume() == null && host.bindWifi(56);
        check.that(approved == null && resumed && b.bound.equals(List.of(56)) && a.bound.equals(List.of(50))
                        && ParcelFileDescriptor.open == 0 && untouched(host, PEER)
                        && host.state.optBoolean("reconnecting") && host.keepRunning,
                "a tap approves the new connection and only it is bound, with the draft and session kept",
                approved + " " + b.bound + " " + Python.calls);

        connected(a, b);  // Online again on B. The earlier connection cannot come back as the route.
        poll(host, ONLINE);
        connected(a);
        String early = host.approveWifi(a);
        check.that(REFUSED.equals(early) && host.wifiResume() == null && !host.bindWifi(57) && a.bound.size() == 1,
                "no approval is offered or taken while the session is not retrying", early);
        connected(b);

        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        poll(host, RETRYING);
        host.stop();  // Stop while a retry may be setting up on the worker.
        boolean stopped = !host.canReconnect() && !host.bindWifi(58) && host.wifiResume() == null
                && REFUSED.equals(host.approveWifi(b));
        settle();
        service.onDestroy();
        check.that(stopped && !host.bindWifi(59) && b.bound.equals(List.of(56)) && host.state == null,
                "Stop ends the approval before shutdown returns", b.bound);

        host = online(a, true);
        poll(host, RETRYING);
        connected(b);
        poll(host, ENDED);
        String late = host.approveWifi(b);
        connected(a);
        check.that(REFUSED.equals(late) && host.wifiResume() == null && !host.bindWifi(60) && !host.canReconnect()
                        && untouched(host, PEER),
                "a finished session ends the approval and offers no new one", late);

        host = online(a, false);
        boolean once = host.bindWifi(61);
        poll(host, RETRYING);  // The engine never retries a Connect once session. The host refuses anyway.
        connected(b);
        check.that(once && host.wifiResume() == null && REFUSED.equals(host.approveWifi(b)) && !host.bindWifi(62)
                        && !host.canReconnect(), "Connect once never resumes on another connection", b.bound);
    }

    /** The Wi-Fi approval while a foreground retry waits, as the Direct build has it: no background grant anywhere. */
    static void resumeOffer(Check check) throws InterruptedException {
        Network a = wifi(), b = wifi(), c = wifi();
        MessengerHost host = online(a, true);
        poll(host, RETRYING);
        connected();
        WifiRoute none = host.wifiResume();
        connected(b);
        WifiRoute shown = host.wifiResume();  // What an open approval dialog names.
        check.that(none != null && none.network == null && !none.names(shown) && shown != null && shown.network == b
                        && shown.names(shown) && host.wifiResume().names(shown) && !shown.names(null) && !shown.names(none),
                "an open Wi-Fi approval stays only while the same connection is still the one offered", shown.label);
        connected(c);  // The phone rejoined: same interface name and address, a new connection.
        WifiRoute now = host.wifiResume();
        String stale = host.approveWifi(shown.network);
        check.that(now != null && now.network == c && shown.label.equals(now.label) && !now.names(shown)
                        && WifiRoute.CHANGED.equals(stale) && !host.canReconnect() && !host.bindWifi(70)
                        && b.bound.isEmpty() && c.bound.isEmpty(),
                "a rejoined connection with the same label retires the open approval, and its tap approves nothing", stale);
        connected(b, c);
        WifiRoute two = host.wifiResume();
        check.that(two != null && two.network == null && !two.names(shown) && !two.names(now),
                "two connections retire the open approval", two == null ? null : two.problem);
        connected(c);
        String approved = host.approveWifi(now.network);
        String again = host.approveWifi(now.network);  // A second tap after the first was taken.
        check.that(approved == null && REFUSED.equals(again) && host.wifiResume() == null && host.canReconnect()
                        && host.bindWifi(71) && c.bound.equals(List.of(71)) && b.bound.isEmpty() && untouched(host, PEER),
                "one tap approves the connection shown, a repeated tap approves nothing more", approved + " " + again);
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        host.stop();
        settle();
    }

    /** Why an open approval closes, in each order the phone can change under it. The host is the production one. */
    static void openApproval(Check check) throws InterruptedException {
        Network a = wifi(), b = wifi(), c = wifi();
        MessengerHost host = online(a, true);
        poll(host, RETRYING);
        connected(b);
        WifiRoute shown = host.wifiResume();  // The dialog opens on B.
        check.that(WifiRoute.stale(shown, host.wifiResume()) == null && WifiRoute.stale(shown, shown) == null,
                "an open approval stands while Android reports the same connection with the same text", shown.label);

        connected();  // Lost, and nothing has replaced it when the screen next looks.
        String lost = WifiRoute.stale(shown, host.wifiResume());
        String tapLost = host.approveWifi(shown.network);
        check.that(WifiRoute.NONE.equals(lost) && WifiRoute.NONE.equals(tapLost) && !host.canReconnect()
                        && !host.bindWifi(80) && b.bound.isEmpty(),
                "a loss with no new connection closes the approval with what to do, and a tap approves nothing", lost);

        connected(c);  // Then a connection appears. The closed dialog is not brought back for it.
        String replaced = WifiRoute.stale(shown, host.wifiResume());
        connected(b, c);
        String several = WifiRoute.stale(shown, host.wifiResume());
        android.denied = true;
        String unreported = WifiRoute.stale(shown, host.wifiResume());
        android.denied = false;
        check.that(WifiRoute.CHANGED.equals(replaced) && WifiRoute.SEVERAL.equals(several)
                        && "Android did not report its Wi-Fi networks.".equals(unreported)
                        && !host.canReconnect() && b.bound.isEmpty() && c.bound.isEmpty(),
                "a different connection, two connections and no report each close the approval with their own reason",
                replaced + " | " + several + " | " + unreported);

        connected(b);
        String atTap = WifiRoute.stale(shown, host.wifiResume());
        b.address = "10.0.0.9";  // The same connection with another address for this phone.
        String atHost = host.approveShownWifi(shown);
        check.that(atTap == null && WifiRoute.READDRESSED.equals(atHost) && !host.canReconnect()
                        && !host.bindWifi(81) && b.bound.isEmpty() && untouched(host, PEER),
                "the final host lookup refuses a change after the dialog's own check", atHost);
        WifiRoute moved = host.wifiResume();
        String readdressed = WifiRoute.stale(shown, moved);
        b.address = null;
        String pending = WifiRoute.stale(shown, host.wifiResume());
        check.that(moved.names(shown) && !moved.label.equals(shown.label) && moved.label.contains("10.0.0.9")
                        && WifiRoute.READDRESSED.equals(readdressed) && WifiRoute.READDRESSED.equals(pending)
                        && !host.canReconnect() && b.bound.isEmpty(),
                "a new address on the same connection closes the approval, whose text no longer describes it",
                shown.label + " -> " + moved.label);

        String byHost = host.approveShownWifi(host.wifiResume());
        check.that(byHost == null && host.canReconnect() && WifiRoute.WITHDRAWN.equals(WifiRoute.stale(shown, host.wifiResume()))
                        && REFUSED.equals(host.approveWifi(shown.network)) && untouched(host, PEER),
                "a new approval works on current text and withdraws the offer", byHost);

        poll(host, ENDED);
        check.that(host.wifiResume() == null && WifiRoute.WITHDRAWN.equals(WifiRoute.stale(shown, host.wifiResume()))
                        && REFUSED.equals(host.approveWifi(shown.network)),
                "an ended session withdraws the open approval", host.endedReason());
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        host.stop();
        boolean stopping = WifiRoute.WITHDRAWN.equals(WifiRoute.stale(shown, host.wifiResume()));
        settle();
        check.that(stopping, "Stop withdraws the open approval", null);
    }

    /** A tap on Approve while the host waits for a status. The refusal passes, and the dialog it came from stays true. */
    static void approvalWaits(Check check) throws InterruptedException {
        Network a = wifi(), b = wifi();
        MessengerHost host = online(a, true);
        poll(host, RETRYING);
        connected(b);
        WifiRoute shown = host.wifiResume();
        replies.put("status", RETRYING);
        host.poll();  // A status call is in flight when the tap lands.
        String during = host.approveWifi(shown.network);
        boolean kept = WifiRoute.stale(shown, host.wifiResume()) == null && !host.canReconnect() && !host.bindWifi(90);
        settle();
        check.that(!host.polling && MessengerHost.WIFI_WAIT.equals(during)
                        && "Wait for a connection update and try again.".equals(during) && kept && b.bound.isEmpty()
                        && untouched(host, PEER),
                "Approve during a status call is refused for now, approves nothing and leaves the approval valid", during);
        check.that(!host.canReconnect() && !host.bindWifi(91) && host.wifiResume() != null,
                "the status that follows approves nothing by itself", b.bound);

        poll(host, "{\"ok\":true}");  // A reply that is not a whole snapshot.
        if (host.statusError == null) throw new AssertionError("expected a status problem");
        String unknown = host.approveWifi(shown.network);
        check.that(MessengerHost.WIFI_WAIT.equals(unknown) && !host.canReconnect() && b.bound.isEmpty()
                        && WifiRoute.stale(shown, host.wifiResume()) == null,
                "Approve after a failed status is refused the same way", host.statusError);

        poll(host, RETRYING);
        String again = host.approveWifi(shown.network);  // The second tap, in the same dialog.
        check.that(again == null && host.canReconnect() && host.bindWifi(92) && b.bound.equals(List.of(92))
                        && a.bound.isEmpty() && untouched(host, PEER),
                "a second tap after the update approves the connection shown, and only then is it bound", again + " " + b.bound);
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        host.stop();
        settle();
    }

    static void changesInFlight(Check check) throws InterruptedException {
        Network a = wifi(), b = wifi();
        MessengerHost host = online(a, true);
        connected(b);
        check.that(host.send(PEER, host.draft) != null && host.announce() != null && untouched(host, PEER),
                "a stale online status cannot submit after Wi-Fi replacement", Python.calls);
        connected(a);
        android.afterQuery = () -> connected(b);
        if (host.send(PEER, host.draft) != null) throw new AssertionError("tap should pass the old UI check");
        settle();
        check.that(Python.calls.isEmpty() && host.error.contains("draft is kept")
                        && host.composing && MessengerHostTest.DRAFT.equals(host.draft),
                "worker rejects a network lost between tap and dispatch", host.error);
        poll(host, RETRYING);
        host.poll();
        boolean blocked = host.approveWifi(b) != null && !host.bindWifi(67);
        settle();
        check.that(blocked && host.approveWifi(b) == null && host.bindWifi(68) && b.bound.equals(List.of(68)),
                "only the next settled status permits Wi-Fi reapproval", b.bound);
        b.transports[0] = NetworkCapabilities.TRANSPORT_CELLULAR;
        check.that(!host.bindWifi(69) && !host.canReconnect() && b.bound.equals(List.of(68)),
                "transport changes block an otherwise bindable socket", b.bound);
        b.transports[0] = NetworkCapabilities.TRANSPORT_WIFI;
        android.afterQuery = host::stop;
        check.that(!host.canReconnect() && host.stopping,
                "Stop during a capability query invalidates its result", host.error);
        settle();
    }

    /** Everything the screen derives from a connected status whose approved connection is gone. */
    static boolean off(MessengerHost host) {
        return !host.linkCurrent() && host.wifiGone() && !host.canEnableBackgroundRetry()
                && WifiRoute.GONE.equals(host.unavailable(false)) && WifiRoute.GONE.equals(host.unavailable(true))
                && WifiRoute.GONE.equals(host.send(PEER, host.draft)) && WifiRoute.GONE.equals(host.announce())
                && untouched(host, PEER);
    }

    /** MainActivity shows Online by linkCurrent(). It must agree with Send, Announce and the retry opt-in. */
    static void visibleState(Check check) throws InterruptedException {
        Network a = wifi(), b = wifi();
        MessengerHost host = online(a, true);
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        SessionService service = started(host);
        compose(host, PEER);
        boolean before = host.linkCurrent() && !host.wifiGone() && host.canEnableBackgroundRetry()
                && host.unavailable(false) == null;
        connected(b);
        boolean same = off(host) && !host.enableBackgroundRetry();
        poll(host, ONLINE);  // The old socket still answers heartbeats, so the engine reports no loss.
        check.that(before && same && off(host) && !host.enableBackgroundRetry() && host.state.optBoolean("connected"),
                "a connected status without its approved connection is not Online, grants no background retries "
                        + "and sends nothing", host.unavailable(false));

        check.that(REFUSED.equals(host.approveWifi(b)) && host.wifiResume() == null && !host.bindWifi(70)
                        && b.bound.isEmpty() && off(host),
                "the replacement is neither offered nor approved before the session reports a loss", b.bound);

        connected(a);
        poll(host, ONLINE);
        boolean back = host.linkCurrent() && !host.wifiGone() && host.unavailable(false) == null
                && host.enableBackgroundRetry();
        connected(b);
        boolean kept = host.retryInBackground() && !host.canReconnect() && off(host);
        host.cancelBackgroundRetry();
        String ended = host.keepRunning(false);
        check.that(back && kept && !host.retryInBackground() && ended == null && !host.keepRunning
                        && host.state != null && untouched(host, PEER),
                "the same connection reported again needs no new approval, and both background switches "
                        + "can be turned off while it is gone", ended);

        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        Python.calls.clear();
        host.stop();
        settle();
        service.onDestroy();
        check.that(Python.calls.equals(List.of("radio_runtime.shutdown")) && host.state == null
                        && host.stopWarning == null, "Stop works without the approved connection", Python.calls);
    }

    static void otherTransports(Check check) throws Exception {
        connected();
        MessengerHostTest.Selected paired = new MessengerHostTest.Selected();
        MessengerHost ble = new MessengerHost();
        ble.mode = MessengerHost.BLE;
        ble.foreground = true;
        ble.paired = paired;
        replies.put("start_radio", ONLINE);
        ble.startRadio("Test", paired, 915000000, 125000, 7, 5, 13, true);
        settle();
        poll(ble, RETRYING);
        check.that(ble.state != null && ble.canReconnect() && ble.wifiResume() == null && !ble.bindWifi(70)
                        && REFUSED.equals(ble.approveWifi(wifi())),
                "Bluetooth starts and retries without any Wi-Fi connection or approval", ble.error);
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        ble.stop();
        settle();

        MessengerHost tcp = new MessengerHost();
        tcp.foreground = true;
        tcp.mode = MessengerHost.TCP;
        replies.put("start", MessengerHostTest.status(true, ""));
        tcp.start("server.invalid", 4242, "Test");
        settle();
        check.that(tcp.state != null && !tcp.bindWifi(71) && tcp.wifiResume() == null,
                "a Reticulum TCP server session needs no Wi-Fi approval", tcp.error);
    }

    /** Background retries that end without a tap say why. An explicit choice or a finished session does not add to it. */
    static void retryReason(Check check) throws InterruptedException {
        for (String reply : new String[]{FAILED, PARTIAL}) {
            MessengerHost host = away(true);
            replies.put("status", reply);
            elapse();
            settle();
            String why = reply.equals(FAILED) ? "Connection status was unknown." : "The radio link state was incomplete.";
            String note = host.retryNote;
            boolean kept = host.keepRunning && !host.retryInBackground() && host.error == null;
            Lifecycle.resume(host, SessionOwnershipTest.ACTIVITY);
            poll(host, ONLINE);
            boolean again = host.enableBackgroundRetry();
            check.that(kept && note != null && note.startsWith("Background retries are off. " + why) && again
                            && host.retryNote == null && untouched(host, PEER),
                    "retries withdrawn on " + (reply.equals(FAILED) ? "an unknown" : "a partial")
                            + " status say why until they are granted again", note);
        }

        MessengerHost ended = away(true);
        replies.put("status", ENDED);
        elapse();
        settle();
        check.that(ended.retryNote == null && OVER.equals(ended.error) && !ended.retryInBackground(),
                "a finished session gives its own reason only", ended.retryNote + " / " + ended.error);

        MessengerHost chosen = away(true);
        chosen.cancelBackgroundRetry();
        replies.put("status", FAILED);
        chosen.poll();
        settle();
        check.that(chosen.retryNote == null && chosen.keepRunning && !chosen.retryInBackground(),
                "switching retries off by hand adds no reason", chosen.retryNote);

        MessengerHost blocked = away(true);
        replies.put("status", FAILED);
        elapse();
        settle();
        boolean noted = blocked.retryNote != null;
        blocked.keepRunning(false);
        check.that(noted && blocked.retryNote == null && blocked.error == null,
                "ending background running clears the retry reason", blocked.retryNote);
    }

    static void queuedBeforeIdle(Check check, boolean duringQuery) throws Exception {
        Network a = wifi();
        MessengerHost host = online(a, true);
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        started(host);
        if (!host.enableBackgroundRetry()) throw new AssertionError("no retry grant");
        String draft = host.draft;
        java.util.concurrent.CountDownLatch release = LinkStatusTest.stall(host);
        try {
            if (host.send(PEER, draft) != null) throw new AssertionError("tap not accepted");
            host.foreground = false;
            if (duringQuery) android.afterQuery = () -> host.power.lightIdle = true;
            else host.power.lightIdle = true;
        } finally {
            release.countDown();
        }
        settle();
        check.that(host.wifiIdleSummary().equals("Idle restriction detected"),
                "a sampled restriction is distinct from an unobserved sleep gap", host.wifiIdleSummary());
        check.that(!host.busy && host.wifiIdleObserved() && host.wifiBlocks() == 0
                        && draft.equals(host.draft) && PEER.equals(host.recipient)
                        && count("radio_runtime.send") == 0,
                "idle " + (duringQuery ? "during" : "before") + " a route check stops a queued send", Python.calls);
        host.power.lightIdle = false;
        host.foreground = true;
        poll(host, ONLINE);
        check.that(host.linkCurrent() && count("radio_runtime.send") == 0
                        && draft.equals(host.draft) && PEER.equals(host.recipient),
                "returning from idle does not replay a refused send", Python.calls);
        host.keepRunning(false);
    }

    static void accessDuringQuery(Check check) throws Exception {
        Network a = wifi();
        MessengerHost host = online(a, true);
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        started(host);
        if (!host.enableBackgroundRetry()) throw new AssertionError("no retry grant");
        ConnectivityManager.NetworkCallback cb = android.callbacks.get(android.callbacks.size() - 1);
        java.util.concurrent.CountDownLatch release = LinkStatusTest.stall(host);
        try {
            if (host.announce() != null) throw new AssertionError("announcement not accepted");
            android.afterQuery = () -> cb.onBlockedStatusChanged(a, true);
        } finally {
            release.countDown();
        }
        settle();
        check.that(host.wifiBlocked() && count("radio_runtime.announce") == 0,
                "a Wi-Fi block during the worker's route check stops a queued announcement", Python.calls);
        cb.onBlockedStatusChanged(a, false);
        replies.put("status", ONLINE);
        Handler.posted.remove().run();
        settle();
        check.that(host.linkCurrent() && count("radio_runtime.announce") == 0,
                "an unblock only checks status and never replays an announcement", Python.calls);

        long token = host.wifiWakeGrant();
        android.afterQuery = () -> SessionOwnershipTest.notes.enabled = false;
        try {
            check.that(!host.canWakeWifi(token) && host.canReconnect(),
                    "even on screen a wake retry needs visible notifications", null);
        } finally {
            SessionOwnershipTest.notes.enabled = true;
        }
        Runnable idle = () -> host.power.lightIdle = true;
        host.foreground = false;
        android.afterQuery = idle;
        check.that(!host.linkCurrent(), "a fresh heartbeat does not override idle during a route check", null);
        host.power.lightIdle = false;
        android.afterQuery = idle;
        check.that(!host.canReconnect(), "a retry observes idle beginning during the route check", null);
        host.power.lightIdle = false;
        android.afterQuery = idle;
        check.that(!host.canWakeWifi(token), "a wake retry observes idle beginning during the route check", null);
        host.power.lightIdle = false;
        android.afterQuery = idle;
        check.that(!host.bindWifi(103) && a.bound.isEmpty(),
                "idle arriving during the route check prevents even a socket bind", a.bound);
        host.power.lightIdle = false;
        check.that(host.canWakeWifi(token), "the same grant is usable once access returns", token);
        android.afterQuery = () -> {
            host.cancelBackgroundRetry();
            host.foreground = true;
            if (!host.enableBackgroundRetry()) throw new AssertionError("no replacement grant");
            host.foreground = false;
        };
        check.that(!host.canReconnect() && !host.canWakeWifi(token) && host.canReconnect(),
                "a delayed retry cannot borrow a new background grant", host.wifiWakeGrant());
        host.cancelBackgroundRetry();
        host.foreground = true;
        android.afterQuery = () -> host.foreground = false;
        check.that(!host.canReconnect(), "a paused Activity cannot authorize an ungranted retry", null);
        host.keepRunning(false);
    }

    static void wifiAccess(Check check) throws InterruptedException {
        Network a = wifi();
        MessengerHost host = online(a, true);
        if (host.keepRunning(true) != null) throw new AssertionError(host.error);
        started(host);
        if (!host.enableBackgroundRetry()) throw new AssertionError("no retry grant");
        if (android.callbacks.isEmpty()) throw new AssertionError("missing access monitor");
        ConnectivityManager.NetworkCallback cb = android.callbacks.get(android.callbacks.size() - 1);
        long token = host.wifiWakeGrant();
        check.that(token > 0 && host.canWakeWifi(token), "a Wi-Fi retry grant is tied to its service", token);
        cb.onBlockedStatusChanged(a, true);
        cb.onBlockedStatusChanged(a, true);
        check.that(host.wifiBlocks() == 1 && !host.linkCurrent() && host.unavailable(false) != null && host.unavailable(true) != null
                        && !host.canReconnect() && !host.bindWifi(101) && host.wifiResume() == null,
                "blocked approval pauses actions and dials without offering another network", a.bound);
        host.foreground = false;
        replies.put("status", ONLINE);
        cb.onBlockedStatusChanged(a, false);
        Handler.posted.remove().run();
        settle();
        check.that(host.canReconnect() && Python.calls.contains("radio_runtime.status") && untouched(host, PEER),
                "unblocking checks the link without sending the draft", Python.calls);
        int sdk = Build.VERSION.SDK_INT;
        try {
            Build.VERSION.SDK_INT = 33;
            host.power.lightIdle = true;
            check.that(host.wifiBlocked() && !host.canWakeWifi(token) && !host.canReconnect()
                            && !host.bindWifi(102) && host.wifiWakeGrant() == token,
                    "light idle pauses an optimized background retry without a network callback", token);
            host.power.exempt = true;
            check.that(!host.wifiBlocked() && host.canReconnect(),
                    "do not assume a network block for an exempt app", token);
            cb.onBlockedStatusChanged(a, true);
            check.that(host.wifiBlocked() && !host.canReconnect(),
                    "an explicit network block still takes precedence", token);
            cb.onBlockedStatusChanged(a, false);
            host.power.exempt = false;
            Build.VERSION.SDK_INT = 32;
            check.that(!host.wifiBlocked(), "light idle is not queryable before API 33", token);
            host.power.idle = true;
            check.that(host.wifiBlocked() && !host.canReconnect(),
                    "deep idle pauses background attempts on older Android too", token);
            host.power.idle = host.power.lightIdle = false;
            check.that(!host.wifiBlocked() && host.canWakeWifi(token),
                    "the same grant survives a pause until access returns", token);
        } finally {
            Build.VERSION.SDK_INT = sdk;
            host.power.idle = host.power.lightIdle = host.power.exempt = false;
        }
        host.foreground = true;
        host.cancelBackgroundRetry();
        check.that(!host.canWakeWifi(token) && host.enableBackgroundRetry() && !host.canWakeWifi(token),
                "foreground and a new opt-in cannot revive an earlier grant", token);
        long replacement = host.wifiWakeGrant();
        long startOffset = SystemClock.offset;
        try {
            host.foreground = false;
            SystemClock.offset = startOffset + 30 * 60_000L;
            check.that(host.wifiWakeGrant() == replacement && !host.canWakeWifi(replacement),
                    "a maintenance window after 30 minutes cannot use the delayed try", replacement);
            SystemClock.offset = startOffset + 62 * 60_000L;
            check.that(host.wifiWakeGrant() == replacement && !host.canWakeWifi(replacement),
                    "the background poll still waits for Messenger to resume", replacement);
            host.foreground = true;
            check.that(host.canWakeWifi(replacement) && !host.canWakeWifi(token),
                    "only the same consent can cover an hour asleep", replacement);
            SystemClock.offset = startOffset + 90 * 60_000L;
            check.that(!host.canWakeWifi(replacement) && host.wifiWakeGrant() == 0,
                    "the wake exception expires on elapsed time even with a live service", replacement);
        } finally {
            host.foreground = true;
            SystemClock.offset = startOffset;
        }
        host.foreground = false;
        host.keepRunning(false);
        check.that(!android.callbacks.contains(cb) && !host.canReconnect(),
                "service withdrawal retires the monitor", android.callbacks);
    }

    public static void main(String[] args) {
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("WifiRoute");
            setupApproval(check);
            resumeOffer(check);
            openApproval(check);
            approvalWaits(check);
            changesInFlight(check);
            otherTransports(check);
            // The Direct build has no background or mailbox option. Its refusals are in DirectModeTest.
            if (!BuildConfig.DIRECT) {
                recovery(check);
                visibleState(check);
                retryReason(check);
                wifiAccess(check);
                queuedBeforeIdle(check, false);
                queuedBeforeIdle(check, true);
                accessDuringQuery(check);
            }
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
