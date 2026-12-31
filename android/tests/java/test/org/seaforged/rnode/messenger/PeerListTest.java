package org.seaforged.rnode.messenger;

import java.util.ArrayList;
import java.util.List;
import org.json.JSONObject;

/**
 * The Discovered peers list and the route lookup line, read from explicitly synthetic snapshots written to the
 * frozen contract. No engine produced them: nothing here shows what messenger.py returns, and nothing was heard
 * on a radio. Every address and name is synthetic.
 */
public final class PeerListTest {
    static final String OWN = "fedcba9876543210fedcba9876543210", A = "aa".repeat(16), B = "bb".repeat(16);

    static String peer(String address, String name, long age, String path, String hops, boolean response) {
        return "{\"address\":\"" + address + "\",\"display_name\":" + name + ",\"age_seconds\":" + age
                + ",\"path_state\":\"" + path + "\",\"hops\":" + hops + ",\"is_path_response\":" + response + "}";
    }

    static String heard(String address) { return peer(address, "null", 5, "missing_path", "null", false); }

    static String lookup(String address, String status, int left, boolean sent, boolean refreshed) {
        return "{\"address\":\"" + address + "\",\"status\":\"" + status + "\",\"remaining_seconds\":" + left
                + ",\"request_sent\":" + sent + ",\"refreshed\":" + refreshed + "}";
    }

    /** A whole ordinary snapshot with the four contract fields. "@now" is the scripted engine's heartbeat time. */
    static String snapshot(boolean on, String lookup, String... peers) {
        return "{\"ok\":true,\"address\":\"" + OWN + "\",\"messages\":[],\"connected\":true,\"link_heard_ms\":\"@now\","
                + "\"stamp\":\"ready\",\"reconnects\":0,\"reconnecting\":false,\"reconnect_error\":\"\","
                + "\"discovery_enabled\":" + on + ",\"discovery_ttl_seconds\":600,\"nearby_peers\":["
                + String.join(",", peers) + "],\"peer_lookup\":" + lookup + "}";
    }

    static JSONObject state(String json) { return new JSONObject(json.replace("\"@now\"", "1")); }

    static List<PeerList.Peer> peers(String... rows) { return PeerList.peers(state(snapshot(true, "null", rows))); }

    public static void main(String[] args) {
        Check check = new Check("PeerList");
        JSONObject older = state("{\"ok\":true,\"address\":\"" + OWN + "\",\"messages\":[],\"connected\":true}");
        check.that(!PeerList.listening(older) && PeerList.peers(older) == null && PeerList.lookup(older, A) == null
                        && PeerList.empty(older).startsWith("Listening is off."),
                "a snapshot without the fields is listening off with nothing listed", PeerList.empty(older));
        JSONObject off = state(snapshot(false, "null", heard(A)));
        check.that(!PeerList.listening(off) && PeerList.peers(off) == null && !PeerList.listed(off, A),
                "rows beside listening off are not offered", null);
        check.that(!PeerList.listening(state(snapshot(true, "null").replace("\"discovery_enabled\":true",
                        "\"discovery_enabled\":\"true\""))), "only the engine's own true turns listening on", null);

        List<PeerList.Peer> two = peers(peer(A, "\"Synthetic Ada\"", 400, "known", "2", false),
                peer(B, "null", 7, "missing_path", "null", true));
        String first = two == null ? "" : PeerList.row(two.get(0)), second = two == null ? "" : PeerList.row(two.get(1));
        check.that(two != null && two.size() == 2 && B.equals(two.get(0).address) && A.equals(two.get(1).address),
                "the address heard last is first", two);
        check.that(first.startsWith(Ux.grouped(B) + "\n") && second.startsWith(Ux.grouped(A) + "\n")
                        && A.equals(Ux.address(second.split("\n")[0])),
                "each row leads with its full address, in the form the editor accepts back", second);
        check.that(second.contains("Unverified name: Synthetic Ada") && first.contains("No name shown"),
                "a name is marked unverified and its absence is said", first + " / " + second);
        check.that(second.contains("Heard 6 min ago") && second.contains("route known, 2 hops")
                        && first.contains("In a route reply 7 s ago") && first.contains("no route stored"),
                "age, source and route observation are worded per row", first + " / " + second);
        check.that(!(first + second + PeerList.ABOUT).matches("(?s).*(?i:trusted|nearby|delivered|contact).*")
                        && PeerList.ABOUT.contains("not verified") && PeerList.ABOUT.contains("sends nothing"),
                "no row claims trust, nearness, a contact or delivery", PeerList.ABOUT);
        JSONObject both = state(snapshot(true, "null", heard(A), heard(B)));
        check.that(PeerList.listed(both, A) && !PeerList.listed(both, OWN) && !PeerList.listed(both, "cc".repeat(16))
                        && PeerList.addresses(both).equals(List.of(A, B)),
                "an address is listed only while the current snapshot lists it", PeerList.addresses(both));

        List<String> many = new ArrayList<>();
        for (int i = 0; i < 33; i++) many.add(heard(String.format("%032x", i + 1)));
        List<PeerList.Peer> full = peers(many.subList(0, 32).toArray(new String[0]));
        check.that(full != null && full.size() == 32 && peers(many.toArray(new String[0])) == null,
                "32 rows are listed and a 33rd makes the list unreadable", null);
        String[][] broken = {
                {"its own address", heard(OWN)},
                {"an upper case address", heard(A.toUpperCase(java.util.Locale.ROOT))},
                {"a short address", heard("aa".repeat(8))},
                {"the same address twice", heard(A) + "," + heard(A)},
                {"a negative age", peer(A, "null", -1, "known", "null", false)},
                {"text for the age", heard(A).replace("\"age_seconds\":5", "\"age_seconds\":\"5\"")},
                {"an unknown route state", peer(A, "null", 5, "nearby", "null", false)},
                {"negative hops", peer(A, "null", 5, "known", "-1", false)},
                {"a number for the name", peer(A, "7", 5, "known", "null", false)},
                {"no source flag", heard(A).replace(",\"is_path_response\":false", "")},
                {"a row that is not an object", "42"},
        };
        for (String[] fault : broken) {
            JSONObject bad = state(snapshot(true, "null", heard(B), fault[1]));
            check.that(PeerList.peers(bad) == null && !PeerList.listed(bad, B) && PeerList.empty(bad).contains("could not read"),
                    "a list with " + fault[0] + " offers no row", PeerList.peers(bad));
        }
        check.that(PeerList.peers(state(snapshot(true, "null").replace("\"nearby_peers\":[],", ""))) == null,
                "listening on without a list offers no row", null);
        String[][] names = {
                {"49 characters", "\"" + "n".repeat(49) + "\""}, {"a line break", "\"Synthetic\\nSecond line\""},
                {"a direction override", "\"Synthetic\\u202eadA\""}, {"spaces only", "\"   \""},
                {"a control character", "\"Synthetic\\u0007\""},
        };
        for (String[] name : names) {
            List<PeerList.Peer> shown = peers(peer(A, name[1], 5, "known", "null", false));
            check.that(shown != null && shown.size() == 1 && shown.get(0).name == null
                            && PeerList.row(shown.get(0)).split("\n").length == 3,
                    "a name of " + name[0] + " is not shown and the address still is", shown);
        }
        List<PeerList.Peer> longest = peers(peer(A, "\"" + "n".repeat(48) + "\"", 5, "known", "0", false));
        check.that(longest != null && ("n".repeat(48)).equals(longest.get(0).name)
                        && PeerList.row(longest.get(0)).contains("route known, 0 hops"), "a 48 character name is shown", longest);
        check.that(PeerList.empty(state(snapshot(true, "null"))).startsWith("Nobody heard yet."),
                "listening on with nobody heard says so", null);

        // The explicit lookup: one line per engine status, only under the address it names.
        String[][] words = {{"waiting", "Route requested. Waiting up to 28 s"}, {"known", "A route to this address is stored."},
                {"expired", "No route was found."}, {"offline", "Messenger was offline."}, {"blocked", "Route not requested."}};
        for (String[] word : words) {
            JSONObject seen = state(snapshot(true, lookup(A, word[0], 28, true, false)));
            String line = PeerList.lookup(seen, A);
            check.that(line != null && line.startsWith(word[1]) && PeerList.lookup(seen, B) == null
                            && !line.matches("(?s).*(?i:delivered|is online|reachable|nearby).*"),
                    "a lookup that is " + word[0] + " is said under its own address only", line);
        }
        String known = PeerList.lookup(state(snapshot(true, lookup(A, "known", 0, true, true))), A);
        check.that(known != null && known.contains("not delivery"), "a stored route is never called delivery", known);
        String again = PeerList.lookup(state(snapshot(true, lookup(A, "waiting", 30, false, false))), A);
        String fresh = PeerList.lookup(state(snapshot(true, lookup(A, "waiting", 30, true, true))), A);
        check.that(again != null && again.startsWith("No new request was sent.") && fresh != null
                        && fresh.startsWith("Stored route forgotten. Route requested."),
                "a repeated tap and a forced refresh are told apart", again + " / " + fresh);
        String[] odd = {lookup(A, "found", 5, true, false), lookup(A, "waiting", 31, true, false),
                lookup(A, "waiting", -1, true, false), lookup(A.toUpperCase(java.util.Locale.ROOT), "known", 0, true, false),
                lookup(A, "known", 0, true, false).replace("\"request_sent\":true", "\"request_sent\":1"), "7"};
        for (String value : odd) {
            String line = PeerList.lookup(state(snapshot(true, value)), A);
            check.that(PeerList.UNREADABLE.equals(line), "a lookup the engine does not write claims nothing", value + " -> " + line);
        }
        check.that(PeerList.lookup(state(snapshot(false, lookup(A, "known", 0, true, false))), A) != null,
                "a lookup is shown with listening off: the two are separate", null);
        check.done();
    }
}
