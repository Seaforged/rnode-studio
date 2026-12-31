package org.seaforged.rnode.messenger;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * What a session snapshot says about addresses heard while listening is on, and about the one explicit route lookup.
 * Reading only: nothing here calls the engine, stores an address or makes a contact. An announcement shows that
 * its sender holds the address. It shows no trust, nearness or delivery.
 */
final class PeerList {
    static final String ABOUT = "Addresses heard in LXMF announcements while listening is on. A name is whatever its "
            + "sender chose and is not verified. Check the full address with the person. Opening or refreshing this "
            + "list sends nothing, and choosing a row only fills the address.",
            GONE = "That address is no longer in the list. Tap Refresh list and choose again, or type the address.",
            UNREADABLE = "Route lookup status could not be read.";
    private static final List<String> ROUTES = Arrays.asList("known", "missing_identity", "missing_path", "offline",
            "invalid", "unknown"), LOOKUPS = Arrays.asList("waiting", "known", "expired", "offline", "blocked");

    static final class Peer {
        final String address, name, route;
        final long age;
        final Long hops;
        final boolean response;

        Peer(String address, String name, long age, String route, Long hops, boolean response) {
            this.address = address;
            this.name = name;
            this.age = age;
            this.route = route;
            this.hops = hops;
            this.response = response;
        }
    }

    /** True only on the engine's own word. A session starts with listening off. */
    static boolean listening(JSONObject state) {
        return state != null && Boolean.TRUE.equals(state.opt("discovery_enabled"));
    }

    private static boolean absent(Object value) { return value == null || value == JSONObject.NULL; }

    private static boolean count(Object value) {
        return (value instanceof Integer || value instanceof Long) && ((Number) value).longValue() >= 0;
    }

    /** The sender's own words, or null when there are none fit to show. Never a reason to trust the address. */
    private static String name(Object value) {
        if (!(value instanceof String) || ((String) value).length() > 48 || ((String) value).trim().isEmpty()) return null;
        String name = (String) value;
        for (int i = 0; i < name.length(); i++) {
            int kind = Character.getType(name.charAt(i));
            // A line break would forge a second row line. A direction mark could reorder the address beside it.
            if (kind == Character.CONTROL || kind == Character.FORMAT || kind == Character.LINE_SEPARATOR
                    || kind == Character.PARAGRAPH_SEPARATOR || kind == Character.SURROGATE
                    || kind == Character.PRIVATE_USE || kind == Character.UNASSIGNED) return null;
        }
        return name;
    }

    /**
     * The rows to offer, heard last first, or null: listening is off, or the list is not what the engine writes.
     * All or none. A row that cannot be read may be the one the user meant.
     */
    static List<Peer> peers(JSONObject state) {
        JSONArray rows = listening(state) ? state.optJSONArray("nearby_peers") : null;
        if (rows == null || rows.length() > 32) return null;
        List<Peer> found = new ArrayList<>();
        java.util.Set<String> seen = new java.util.HashSet<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null) return null;
            Object address = row.opt("address"), name = row.opt("display_name"), hops = row.opt("hops");
            if (!(address instanceof String) || !((String) address).matches("[0-9a-f]{32}")
                    || address.equals(state.opt("address")) || !seen.add((String) address)
                    || !(absent(name) || name instanceof String) || !count(row.opt("age_seconds"))
                    || !ROUTES.contains(row.opt("path_state")) || !(absent(hops) || count(hops))
                    || !(row.opt("is_path_response") instanceof Boolean)) return null;
            found.add(new Peer((String) address, name(name), row.optLong("age_seconds"), row.optString("path_state"),
                    absent(hops) ? null : (Long) ((Number) hops).longValue(), row.optBoolean("is_path_response")));
        }
        found.sort((a, b) -> a.age != b.age ? Long.compare(a.age, b.age) : a.address.compareTo(b.address));
        return found;
    }

    /** The addresses the current snapshot offers, sorted, so a row that only aged is no change. Empty when none. */
    static List<String> addresses(JSONObject state) {
        List<String> all = new ArrayList<>();
        List<Peer> peers = peers(state);
        if (peers != null) for (Peer peer : peers) all.add(peer.address);
        java.util.Collections.sort(all);
        return all;
    }

    static boolean listed(JSONObject state, String address) { return addresses(state).contains(address); }

    /** What stands in place of the rows. */
    static String empty(JSONObject state) {
        if (!listening(state)) return "Listening is off. Turn it on to list addresses heard from then on.";
        return peers(state) == null ? "Messenger could not read the list. Tap Refresh list, or type the address."
                : "Nobody heard yet. When an announcement arrives, tap Refresh list.";
    }

    /** The line above the rows. It follows every status. The rows do not. */
    static String summary(JSONObject state) {
        if (!listening(state)) return "Listening is off.";
        long kept = state.optLong("discovery_ttl_seconds");
        return "Listening is on. Nothing is sent. Heard up to now: " + addresses(state).size() + " of at most 32"
                + (kept > 0 ? ", each dropped " + Ux.span(kept) + " after it was last heard." : ".");
    }

    static String row(Peer peer) {
        String route = "known".equals(peer.route)
                ? "route known" + (peer.hops == null ? "" : ", " + peer.hops + (peer.hops == 1 ? " hop" : " hops"))
                : "missing_path".equals(peer.route) ? "no route stored"
                : "missing_identity".equals(peer.route) ? "identity not stored"
                : "offline".equals(peer.route) ? "route not checked while offline"
                : "invalid".equals(peer.route) ? "not a delivery address" : "route unknown";
        return Ux.grouped(peer.address) + "\n" + (peer.name == null ? "No name shown" : "Unverified name: " + peer.name)
                + "\n" + (peer.response ? "In a route reply " : "Heard ") + Ux.span(peer.age) + " ago · " + route;
    }

    static String question(String peer) {
        return "Ask the network once for a route to\n\n" + Ux.grouped(peer) + "\n\nNo message is sent and your draft "
                + "stays as it is. A route is not delivery and does not show that the recipient can receive now. "
                + "Forgetting the stored route first removes it for this address only.";
    }

    /**
     * The last explicit lookup, if it was for this address, or null. An observation of the local route table for
     * up to 30 seconds. It is no delivery state and starts nothing.
     */
    static String lookup(JSONObject state, String peer) {
        Object raw = state == null ? null : state.opt("peer_lookup");
        if (absent(raw)) return null;
        JSONObject seen = raw instanceof JSONObject ? (JSONObject) raw : null;
        Object left = seen == null ? null : seen.opt("remaining_seconds");
        if (seen == null || !(seen.opt("address") instanceof String) || !seen.optString("address").matches("[0-9a-f]{32}")
                || !LOOKUPS.contains(seen.opt("status")) || !count(left) || ((Number) left).longValue() > 30
                || !(seen.opt("request_sent") instanceof Boolean) || !(seen.opt("refreshed") instanceof Boolean)) return UNREADABLE;
        if (!seen.optString("address").equals(peer)) return null;
        String status = seen.optString("status"), forgot = seen.optBoolean("refreshed") ? "Stored route forgotten. " : "";
        if ("waiting".equals(status)) {
            return forgot + (seen.optBoolean("request_sent") ? "Route requested. " : "No new request was sent. ")
                    + "Waiting up to " + seen.optLong("remaining_seconds") + " s for a reply. No message was sent.";
        }
        if ("known".equals(status)) return "A route to this address is stored. That is not delivery. No message was sent.";
        if ("expired".equals(status)) return "No route was found. Ask the recipient to announce, then look up again.";
        if ("offline".equals(status)) return "Messenger was offline. No route was found.";
        return "Route not requested. Messenger is still handling a message for this address or an earlier request. "
                + "Check the message’s status, then try again.";
    }
}
