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
import static org.seaforged.rnode.messenger.PeerListTest.heard;
import static org.seaforged.rnode.messenger.PeerListTest.lookup;
import static org.seaforged.rnode.messenger.PeerListTest.snapshot;

import android.os.Handler;
import com.chaquo.python.Python;
import java.util.List;

/**
 * The listening switch and the one explicit route lookup, through the real MessengerHost and its worker against a
 * scripted engine. Every reply is a synthetic snapshot written to the frozen contract: the engine half is another
 * lane's and is not present here. The test thread plays the Android main thread, and a tap is a direct call of the
 * method its handler calls. No Activity, phone, radio or network exists here. Synthetic addresses and text only.
 */
public final class DiscoveryTest {
    static final int[] MODES = {MessengerHost.TCP, MessengerHost.WIFI, MessengerHost.BLE};
    static final String[] NAMES = {"TCP", "Wi-Fi", "Bluetooth"};
    static final String OFF = snapshot(false, "null"), ON = snapshot(true, "null", heard(PEER)),
            NOTICE = "Synthetic notice of an earlier Send.";

    static long calls(String name) { return count("radio_runtime." + name) + count("messenger." + name); }
    static long acted() { return calls("send") + calls("announce"); }
    static long asked() { return calls("set_discovery") + calls("request_peer_path"); }

    /** The editor with a draft to PEER and a notice an earlier Send left, on a session that has just been checked. */
    static MessengerHost editor(int mode, String first) throws InterruptedException {
        MessengerHost host;
        if (mode == MessengerHost.BLE) {
            host = new MessengerHost();
            host.foreground = true;
            host.listener = events::add;
            host.mode = mode;
            host.paired = new MessengerHostTest.Selected();
            replies.put("start_radio", first);
            host.startRadio("Test", host.paired, 915000000, 125000, 7, 5, 13, false);
            settle();
        } else host = session(mode, first);
        poll(host, first);
        compose(host, PEER);
        host.error = NOTICE;
        return host;
    }

    static boolean kept(MessengerHost host) {
        return host.composing && DRAFT.equals(host.draft) && PEER.equals(host.recipient) && NOTICE.equals(host.error)
                && acted() == 0;
    }

    static void end(MessengerHost host) throws InterruptedException {
        replies.put("shutdown", "{\"ok\":true}");
        host.stop();
        if (host.busy) settle();
        Handler.posted.clear();
        replies.remove("set_discovery");
        replies.remove("request_peer_path");
    }

    static void run() throws Exception {
        Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
        Check check = new Check("Discovery");
        for (int m = 0; m < MODES.length; m++) {
            String name = NAMES[m] + ": ", module = MODES[m] == MessengerHost.TCP ? "messenger." : "radio_runtime.";

            MessengerHost host = editor(MODES[m], OFF);
            for (int i = 0; i < 3; i++) poll(host, ON.replace("\"discovery_enabled\":true", "\"discovery_enabled\":false"));
            check.that(asked() == 0 && !PeerList.listening(host.state) && PeerList.peers(host.state) == null && kept(host),
                    name + "listening starts off and no status asks the engine for it", Python.calls);

            replies.put("set_discovery", ON);
            String refused = host.setDiscovery(true), second = host.setDiscovery(true);
            boolean busy = host.busy;
            settle();
            check.that(refused == null && busy && second != null && calls("set_discovery") == 1
                            && count(module + "set_discovery") == 1 && Boolean.TRUE.equals(Python.args[0])
                            && PeerList.listening(host.state) && PeerList.listed(host.state, PEER) && !host.busy
                            && host.linkCurrent() && host.statusError == null && host.peerNote == null && kept(host),
                    name + "two quick taps turn listening on once, on the worker, and keep the draft and its notice",
                    Python.calls + " / " + second + " / " + host.error);

            Python.calls.clear();
            for (int i = 0; i < 3; i++) poll(host, ON);
            check.that(asked() == 0 && calls("status") == 3 && kept(host),
                    name + "a listed address without a route is never looked up by a status", Python.calls);

            // One reviewed lookup: a route request and nothing else.
            Python.calls.clear();
            replies.put("request_peer_path", snapshot(true, lookup(PEER, "waiting", 30, true, false), heard(PEER)));
            MessengerHost.RouteReview review = new MessengerHost.RouteReview(host, PEER);
            refused = host.requestRoute(review, false);
            second = host.requestRoute(review, false);
            settle();
            String line = host.routeNote(PEER);
            check.that(refused == null && second != null && Python.calls.equals(List.of(module + "request_peer_path"))
                            && PEER.equals(Python.args[0]) && Boolean.FALSE.equals(Python.args[1]) && Python.args.length == 2
                            && line != null && line.startsWith("Route requested.") && host.peerNote == null && kept(host),
                    name + "two quick taps request one route, with no message, announce or retry",
                    Python.calls + " / " + second + " / " + line);
            poll(host, snapshot(true, lookup(PEER, "known", 0, true, false), heard(PEER)));
            poll(host, snapshot(true, lookup(PEER, "expired", 0, true, false), heard(PEER)));
            check.that(calls("request_peer_path") == 1 && acted() == 0 && host.routeNote(PEER).startsWith("No route was found.")
                            && kept(host), name + "a found or expired lookup is followed by no request and no send", Python.calls);

            Python.calls.clear();
            replies.put("request_peer_path", snapshot(true, lookup(PEER, "waiting", 30, true, true), heard(PEER)));
            refused = host.requestRoute(new MessengerHost.RouteReview(host, PEER), true);
            settle();
            check.that(refused == null && calls("request_peer_path") == 1 && Boolean.TRUE.equals(Python.args[1])
                            && host.routeNote(PEER).startsWith("Stored route forgotten.") && kept(host),
                    name + "a forced refresh is its own tap and says what it did", Python.calls);

            // What the question showed has to hold still.
            Python.calls.clear();
            review = new MessengerHost.RouteReview(host, PEER);
            host.recipient = "cc".repeat(16);
            boolean edited = host.requestRoute(review, false) != null;
            host.recipient = PEER;
            poll(host, ON.replace("\"reconnects\":0", "\"reconnects\":1"));
            boolean recovered = host.requestRoute(review, false) != null;
            review = new MessengerHost.RouteReview(host, PEER);
            host.composing = false;
            boolean left = host.requestRoute(review, false) != null;
            host.composing = true;
            host.foreground = false;
            boolean away = host.requestRoute(review, false) != null;
            host.foreground = true;
            host.recipient = PeerListTest.OWN;
            boolean own = host.requestRoute(new MessengerHost.RouteReview(host, PeerListTest.OWN), false) != null;
            host.recipient = PEER;
            check.that(edited && recovered && left && away && own && asked() == 0 && !host.busy && kept(host),
                    name + "an edited address, a recovered radio, a closed editor, a pause and this phone's own address refuse",
                    edited + " " + recovered + " " + left + " " + away + " " + own + " " + Python.calls);

            // The engine's refusal belongs to the lookup. The Send notice stays as it was.
            replies.put("request_peer_path", "{\"ok\":false,\"error\":\"A message for this recipient is still queued.\"}");
            host.requestRoute(new MessengerHost.RouteReview(host, PEER), false);
            settle();
            check.that("A message for this recipient is still queued.".equals(host.routeNote(PEER))
                            && host.routeNote("cc".repeat(16)) == null && host.statusError == null
                            && PeerList.listening(host.state) && kept(host),
                    name + "an engine refusal is said under the address and leaves the session as it was", host.routeNote(PEER));
            Python.reply = action -> {
                if (action.equals("request_peer_path")) throw new IllegalStateException("synthetic missing engine call");
                return replies.getOrDefault(action, "{\"ok\":true}");
            };
            host.requestRoute(new MessengerHost.RouteReview(host, PEER), false);
            settle();
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            check.that(host.routeNote(PEER) != null && host.routeNote(PEER).startsWith("The message engine could not")
                            && !host.busy && kept(host), name + "an engine without the call fails closed", host.routeNote(PEER));

            // A reply that says ok without being this session's snapshot authorizes nothing.
            replies.put("set_discovery", "{\"ok\":true,\"discovery_enabled\":false,\"nearby_peers\":[]}");
            host.setDiscovery(false);
            settle();
            check.that(host.statusError != null && PeerList.listening(host.state) && host.unavailable(false) != null
                            && host.setDiscovery(false) != null, name + "a bare reply is not adopted and blocks the next tap",
                    host.statusError);
            poll(host, ON);

            // A status still on its way decides. The tap that passed the screen's rule is judged again on the worker.
            Python.calls.clear();
            replies.put("status", ON.replace("\"connected\":true", "\"connected\":false")
                    .replace("\"reconnecting\":false", "\"reconnecting\":true"));
            host.poll();
            refused = host.requestRoute(new MessengerHost.RouteReview(host, PEER), false);
            settle();
            settle();
            check.that(refused == null && asked() == 0 && host.routeNote(PEER) != null
                            && host.routeNote(PEER).startsWith("Route not requested.") && !host.busy,
                    name + "a lookup queued behind a status that lost the link is refused on the worker",
                    Python.calls + " / " + host.routeNote(PEER));
            poll(host, ON);
            host.error = NOTICE;
            LinkStatusTest.sleep(7000);
            boolean stale = host.requestRoute(new MessengerHost.RouteReview(host, PEER), false) != null
                    && host.setDiscovery(false) != null;
            poll(host, ON);
            host.error = NOTICE;

            // Stop ends both.
            Python.calls.clear();
            review = new MessengerHost.RouteReview(host, PEER);
            replies.put("shutdown", "{\"ok\":true}");
            host.stop();
            boolean stopping = host.requestRoute(review, false) != null && host.setDiscovery(false) != null;
            settle();
            boolean stopped = host.requestRoute(review, true) != null && host.setDiscovery(true) != null;
            check.that(stale && stopping && stopped && asked() == 0 && acted() == 0,
                    name + "an old link check and Stop refuse both, before and after shutdown", stale + " " + stopping + " " + Python.calls);
            end(host);
        }

        // The Send notice of an existing lookup is the old fields' business. The new field never rewrites it.
        MessengerHost host = session(MessengerHost.TCP, OFF);
        compose(host, PEER);
        replies.put("send", "{\"ok\":false,\"error\":\"Path requested.\",\"path_peer\":\"" + PEER
                + "\",\"path_state\":\"missing_path\"}");
        host.send(PEER, DRAFT);
        settle();
        String waiting = host.error;
        poll(host, snapshot(true, lookup(PEER, "known", 0, true, false)).replace("\"peer_lookup\"",
                "\"path_peer\":\"" + PEER + "\",\"path_state\":\"missing_path\",\"peer_lookup\""));
        check.that(waiting != null && waiting.contains("Text not submitted.") && waiting.equals(host.error)
                        && host.routeNote(PEER).startsWith("A route to this address is stored.") && calls("send") == 1,
                "a stored route in the new field neither ends the Send notice nor sends the draft", host.error);
        replies.remove("send");
        end(host);
        check.done();
    }

    public static void main(String[] args) {
        // The production worker is non-daemon. End the JVM even if a failed test throws.
        try { run(); }
        catch (Throwable failure) { failure.printStackTrace(); System.exit(1); }
        System.exit(0);
    }
}
