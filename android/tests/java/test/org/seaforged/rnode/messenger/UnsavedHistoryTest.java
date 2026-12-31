package org.seaforged.rnode.messenger;

import com.chaquo.python.Python;

import static org.seaforged.rnode.messenger.MessengerHostTest.*;

/** Verified messages the engine holds in memory after a failed save. A scripted engine and synthetic rows only. */
public final class UnsavedHistoryTest {
    static final String ME = "fedcba9876543210fedcba9876543210";
    static final String CANNOT = "Cannot save history. Check free space and profile permissions.";

    static String id(int n) { return String.format("%064x", n); }
    static String in(int n) { return row(n, PEER, "Synthetic " + n, false, "received"); }
    static String out(int n, String state) { return row(n, PEER, "Synthetic " + n, true, state); }
    static String row(int n, String peer, String text, boolean out, String state) {
        return "{\"id\":\"" + id(n) + "\",\"peer\":\"" + peer + "\",\"text\":\"" + text + "\",\"outgoing\":" + out
                + ",\"state\":\"" + state + "\",\"timestamp\":" + n + (out ? ",\"retry_ts\":123.5" : "") + "}";
    }
    static String saved(String... rows) {
        return status(true, ",\"stamp\":\"ready\"").replace("\"messages\":[]", "\"messages\":[" + String.join(",", rows) + "]");
    }
    static String failed(String history, String extra, String... rows) {
        return "{\"ok\":false,\"error\":\"" + CANNOT + "\",\"history\":" + history + extra
                + ",\"messages\":[" + String.join(",", rows) + "]}";
    }
    static String unsaved(String... rows) { return failed("\"unsaved\"", "", rows); }

    static MessengerHost open(int mode, String reply) throws Exception {
        MessengerHost host = mode == MessengerHost.BLE ? LinkStatusTest.online(mode, false) : session(mode, status(true, ""));
        host.composing = false;
        host.draft = host.recipient = "";
        host.draftRecipient.clear();
        poll(host, reply);
        org.json.JSONArray rows = host.state.optJSONArray("messages");  // All of these were read.
        for (int i = 0; i < rows.length(); i++) host.incoming.displayed(rows.optJSONObject(i).optString("id"));
        return host;
    }
    static void stopReview(Check check, int mode) throws Exception {
        MessengerHost host = open(mode, saved(in(1), out(2, "unconfirmed")));
        MessengerHost.StopReview clean = new MessengerHost.StopReview(host);
        poll(host, unsaved(in(1), out(2, "unconfirmed"), in(3)));
        check.that(!clean.current(host), "a first failed save invalidates Stop", null);
        MessengerHost.StopReview warned = new MessengerHost.StopReview(host);
        poll(host, unsaved(in(1), out(2, "unconfirmed"), in(3)));
        check.that(warned.current(host), "unchanged polling leaves Stop available", null);
        poll(host, unsaved(in(1), out(2, "delivered"), in(3)));
        check.that(!warned.current(host), "an unsaved late proof needs a fresh Stop decision", null);
        MessengerHost.StopReview proof = new MessengerHost.StopReview(host);
        poll(host, unsaved(in(1), out(2, "delivered"), in(3), in(4)));
        check.that(!proof.current(host), "a second new message invalidates Stop", null);
        MessengerHost.StopReview last = new MessengerHost.StopReview(host);
        poll(host, saved(in(1), out(2, "delivered"), in(3), in(4)));
        check.that(!last.current(host), "saving again retires a stale loss warning", null);

        poll(host, "{\"ok\":false,\"error\":\"" + CANNOT + "\",\"history\":\"unsaved\"}");
        MessengerHost.StopReview failedSave = new MessengerHost.StopReview(host);
        String unavailable = "{\"ok\":false,\"error\":\"Status unavailable.\"}";
        poll(host, unavailable);
        check.that(host.marks.isEmpty() && host.openSession()[5] && !host.stopHistory().isEmpty()
                        && !failedSave.current(host), "a failed poll cannot hide the earlier save failure", null);
        MessengerHost.StopReview pending = new MessengerHost.StopReview(host);
        poll(host, unavailable);
        check.that(pending.current(host), "an unchanged storage warning leaves Stop available", null);
        poll(host, "{\"ok\":false,\"history\":\"unverified\",\"error\":\"History could not be verified.\"}");
        check.that(!pending.current(host) && host.stopHistory().contains("verified"),
                "a different warning invalidates Stop even without visible rows", null);
        MessengerHost.StopReview unverified = new MessengerHost.StopReview(host);
        poll(host, saved(in(1), out(2, "delivered"), in(3), in(4)));
        check.that(!unverified.current(host) && host.stopHistory().isEmpty(),
                "a coherent snapshot clears storage risk", null);
    }

    static int shown(MessengerHost host) { return host.inboxRows().length(); }
    static boolean marked(MessengerHost host, int at) { return host.mark(host.inboxRows().optJSONObject(at)) != null; }
    static long sends() { return count("messenger.send") + count("radio_runtime.send"); }

    static void failure(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": ";
        MessengerHost host = open(mode, saved(in(1), out(2, "queued")));
        host.draft = DRAFT;
        host.recipient = PEER;
        host.composing = true;
        poll(host, unsaved(in(1), out(2, "delivered"), in(3)));
        check.that(shown(host) == 3 && !marked(host, 0) && marked(host, 1) && marked(host, 2) && host.incoming.count() == 1,
                name + "new rows are shown, and only what was not saved is marked", host.inboxRows());
        String issue = host.statusIssue();
        check.that(issue.startsWith(CANNOT) && issue.contains("marked Save not confirmed") && !issue.contains("Not saved") && !issue.contains("eliver"),
                name + "one warning, with no word on delivery", issue);
        Python.calls.clear();
        String send = host.send(PEER, "Another"), announce = host.announce();
        check.that(send != null && announce != null && sends() == 0 && Python.calls.isEmpty() && !host.busy
                        && host.draft.equals(DRAFT) && host.recipient.equals(PEER) && host.composing && !host.statusComplete,
                name + "Send and Announce are refused and the draft stays", send);
        check.that(host.openSession()[2] && host.openSession()[5],
                name + "a receipt that was not saved does not retire the waiting message", null);

        // The same failure again, then space returns.
        poll(host, unsaved(in(1), out(2, "delivered"), in(3)));
        check.that(shown(host) == 3 && host.incoming.count() == 1, name + "a repeated failure adds no row", null);
        poll(host, saved(in(1), out(2, "delivered"), in(3)));
        check.that(host.marks.isEmpty() && shown(host) == 3 && !marked(host, 2) && host.incoming.count() == 1
                        && host.statusError == null && host.statusComplete && host.unavailable(false) == null
                        && !host.openSession()[2] && !host.openSession()[5] && host.draft.equals(DRAFT),
                name + "a save clears the marks without a second row or count", host.statusError);
    }

    static void retry(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": ";
        MessengerHost host = open(mode, saved(out(2, "unconfirmed")));
        String text = "Synthetic 2";
        MessengerHost.CardRetry before = new MessengerHost.CardRetry(host, PEER, text, id(2));
        boolean offered = before.current(host);
        poll(host, unsaved(out(2, "unconfirmed"), out(4, "unconfirmed")));
        MessengerHost.CardRetry known = new MessengerHost.CardRetry(host, PEER, text, id(2)),
                added = new MessengerHost.CardRetry(host, PEER, "Synthetic 4", id(4));
        Python.calls.clear();
        String a = host.retryCard(before), b = host.retryCard(known), c = host.retryCard(added), d = host.send(PEER, text, id(2));
        check.that(offered && a != null && b != null && c != null && d != null && Python.calls.isEmpty(),
                name + "no retry before, during or from an unsaved row", Python.calls);
        // A tap queued behind the status that reports the failure.
        poll(host, saved(out(2, "unconfirmed"), out(4, "unconfirmed")));
        replies.put("status", unsaved(out(2, "unconfirmed"), out(4, "unconfirmed")));
        host.poll();
        Python.calls.clear();
        String queued = host.send(PEER, "Another");
        settle();
        settle();
        check.that(queued == null && sends() == 0 && host.error.contains("Message not sent."),
                name + "a send waiting behind the failed status is refused", host.error);
        // Space returned: the same ID, once, by a tap.
        poll(host, saved(out(2, "unconfirmed"), out(4, "unconfirmed")));
        replies.put("send", saved(out(2, "queued"), out(4, "unconfirmed")));
        String again = host.retryCard(new MessengerHost.CardRetry(host, PEER, text, id(2)));
        settle();
        check.that(again == null && sends() == 1 && shown(host) == 2
                        && id(2).equals(host.inboxRows().optJSONObject(0).optString("id")),
                name + "then one tap retries the same message", again);
    }

    static void refused(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": refused: ", other = "c".repeat(32);
        String[] many = new String[201];
        for (int i = 0; i < many.length; i++) many[i] = in(i + 1);
        String[][] cases = {
                {"unverified history", failed("\"unverified\"", "", in(1), in(3))},
                {"no history field", failed("null", "", in(1), in(3))},
                {"unknown history word", failed("\"maybe\"", "", in(1), in(3))},
                {"history of another type", failed("7", "", in(1), in(3))},
                {"another session", failed("\"unsaved\"", ",\"address\":\"" + other + "\"", in(1), in(3))},
                {"address of another type", failed("\"unsaved\"", ",\"address\":5", in(1), in(3))},
                {"no rows field", "{\"ok\":false,\"error\":\"" + CANNOT + "\",\"history\":\"unsaved\"}"},
                {"ok missing", unsaved(in(1), in(3)).replace("\"ok\":false,", "")},
                {"unverified words", unsaved(in(1), in(3)).replace(CANNOT, "History could not be verified. Check storage and reopen Messenger.")},
                {"a row that is no object", unsaved(in(1), "3")},
                {"a repeated ID", unsaved(in(1), in(3), in(3))},
                {"a short ID", unsaved(in(1), in(3).replace(id(3), "3"))},
                {"a short peer", unsaved(in(1), in(3).replace(PEER, "0123"))},
                {"a wrong direction", unsaved(in(1), row(3, PEER, "x", false, "delivered"))},
                {"an unknown state", unsaved(in(1), out(3, "sending"))},
                {"direction as text", unsaved(in(1), in(3).replace("false", "\"false\""))},
                {"no time", unsaved(in(1), in(3).replace(",\"timestamp\":3", ""))},
                {"empty text", unsaved(in(1), row(3, PEER, " ", false, "received"))},
                {"long text", unsaved(in(1), row(3, PEER, "x".repeat(2049), false, "received"))},
                {"oversize UTF-8", unsaved(in(1), row(3, PEER, "é".repeat(1025), false, "received"))},
                {"unpaired surrogate", unsaved(in(1), row(3, PEER, "x\\ud800", false, "received"))},
                {"embedded NUL", unsaved(in(1), row(3, PEER, "a\\u0000b", false, "received"))},
                {"fractional timestamp", unsaved(in(1), in(3).replace("timestamp\":3", "timestamp\":3.5"))},
                {"timestamp out of range", unsaved(in(1), in(3).replace("timestamp\":3", "timestamp\":253402300800"))},
                {"invalid retry time", unsaved(in(1), out(3, "queued").replace("123.5", "0"))},
                {"retry on incoming", unsaved(in(1), in(3).replace("timestamp\":", "retry_ts\":3.0,\"timestamp\":"))},
                {"changed text", unsaved(in(1).replace("Synthetic 1", "Synthetic 9"), in(3))},
                {"changed peer", unsaved(in(1).replace(PEER, other), in(3))},
                {"a shown row missing", unsaved(in(3))},
                {"more than 200 rows", unsaved(many)}};
        for (String[] one : cases) {
            MessengerHost host = open(mode, saved(in(1)));
            poll(host, one[1]);
            check.that(host.marks.isEmpty() && shown(host) == 1 && !marked(host, 0) && host.incoming.count() == 0
                            && host.statusError != null && host.unavailable(false) != null,
                    name + one[0], host.inboxRows());
        }
        // Rows already taken stay when a later reply is unusable.
        MessengerHost host = open(mode, saved(in(1)));
        poll(host, unsaved(in(1), in(3)));
        for (String reply : new String[]{failed("\"unverified\"", "", in(1)), unsaved(in(1)), "not json", unsaved(in(1), "3")}) {
            poll(host, reply);
            check.that(shown(host) == 2 && marked(host, 1) && host.openSession()[5], name + "an earlier unsaved row is kept", reply);
        }
        // A different identity was reported. An unsaved reply without an address no longer proves whose it is.
        host = open(mode, saved(in(1)));
        poll(host, saved(in(5)).replace(ME, other));
        poll(host, unsaved(in(1), in(3)));
        check.that(host.marks.isEmpty() && shown(host) == 1, name + "rows without an address after an identity conflict", null);
        // At the limit the engine drops its oldest row.
        host = open(mode, saved(java.util.Arrays.copyOf(many, 200)));
        poll(host, unsaved(java.util.Arrays.copyOfRange(many, 1, 201)));
        check.that(!host.marks.isEmpty() && shown(host) == 200 && marked(host, 199), LinkStatusTest.NAMES[mode] + ": a full list can rotate", null);
    }

    static void recovery(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": recovery: ";
        String a = in(1), b = out(2, "delivered"), c = in(3);
        String[][] invalid = {
                {"empty object", "{}"}, {"missing arrival", ""}, {"duplicate", c + "," + c},
                {"changed peer", c.replace(PEER, "c".repeat(32))}, {"changed text", c.replace("Synthetic 3", "Other")},
                {"changed time", c.replace("timestamp\":3", "timestamp\":4")},
                {"changed direction", out(3, "delivered")}, {"empty list", null},
                {"wrong address", c}, {"changed retry time", c}, {"lost receipt", c}};
        for (String[] bad : invalid) {
            MessengerHost host = open(mode, saved(a, out(2, "queued")));
            poll(host, unsaved(a, b, c));
            String reply = bad[1] == null ? saved() : bad[1].isEmpty() ? saved(a, b) : saved(a, b, bad[1]);
            if (bad[0].equals("wrong address")) reply = reply.replace(ME, "c".repeat(32));
            if (bad[0].equals("changed retry time")) reply = reply.replace("123.5", "124.5");
            if (bad[0].equals("lost receipt")) reply = reply.replace("delivered", "unconfirmed");
            poll(host, reply.replace("\"ok\":true", "\"ok\":true,\"history\":\"saved\""));
            check.that(!host.marks.isEmpty() && shown(host) == 3 && marked(host, 2) && host.openSession()[5]
                            && host.openSession()[2] && !host.statusComplete && host.unavailable(false) != null,
                    name + bad[0] + " cannot erase unsaved messages or release Send", null);
            poll(host, saved(a, b, c));
            check.that(host.marks.isEmpty() && host.statusComplete && shown(host) == 3 && !host.openSession()[2]
                            && !host.openSession()[5], name + bad[0] + " then a whole legacy status recovers", null);
        }
        MessengerHost host = open(mode, saved(a));
        poll(host, unsaved(a, row(3, PEER, "é".repeat(1024), false, "received")));
        check.that(shown(host) == 2 && marked(host, 1), name + "2,048 UTF-8 bytes fit", null);
        String[] full = new String[201];
        for (int i = 0; i < full.length; i++) full[i] = in(i + 1);
        host = open(mode, saved(a));
        poll(host, unsaved(java.util.Arrays.copyOf(full, 200)));
        poll(host, saved(java.util.Arrays.copyOfRange(full, 1, 201)));
        check.that(host.statusComplete && host.marks.isEmpty() && shown(host) == 200,
                name + "a full history can evict while saving recovers", null);
    }

    static void handoff(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": send fallback: ";
        MessengerHost host = open(mode, saved(in(1)));
        String warning = "Send status may be incomplete. Check the conversation before resending.";
        String text = "Synthetic 2", row = out(2, "unconfirmed");
        compose(host, PEER);
        host.draft = text;
        replies.put("send", saved(in(1), row).replace("\"ok\":true", "\"ok\":true,\"warning\":\"" + warning + "\""));
        String refused = host.send(PEER, text);
        settle();
        check.that(refused == null && sends() == 1 && host.draft.isEmpty() && warning.equals(host.error)
                        && host.openSession()[2] && !host.openSession()[5] && host.unavailable(false) != null,
                name + "submitted once, pending confirmation, no invented storage failure", host.error);
        poll(host, saved(in(1), "{}"));
        check.that(shown(host) == 2 && host.openSession()[2] && host.unavailable(false) != null
                        && id(2).equals(host.retryTarget(PEER, text)), name + "malformed reply cannot erase original ID", null);
        poll(host, saved(in(1), out(2, "delivered")));
        check.that(!host.openSession()[2] && host.unavailable(false) == null && sends() == 1,
                name + "a complete receipt restores actions without another submission", null);
        host = open(mode, saved(in(1)));
        compose(host, PEER);
        host.draft = text;
        replies.put("send", saved(in(1), out(2, "queued")).replace("\"ok\":true", "\"ok\":true,\"warning\":\"" + warning + "\""));
        host.send(PEER, text);
        settle();
        poll(host, saved(in(1)));
        check.that(host.statusComplete && host.unavailable(false) == null && sends() == 1,
                name + "a warning-only older view cannot lock out the next whole status", null);
    }

    static final String UNSURE = "Send status may be incomplete. Check the conversation before resending.",
            REFUSED = "Message not sent. Could not save history. Check storage and retry.";

    /** An accepted send whose own refresh failed. history: the JSON value, or null for the older shape. */
    static String accepted(String history, String... rows) {
        return saved(rows).replace("\"ok\":true", "\"ok\":true,\"warning\":\"" + UNSURE + "\""
                + (history == null ? "" : ",\"history\":" + history));
    }
    static String label(MessengerHost host, int at) {
        org.json.JSONObject row = host.inboxRows().optJSONObject(at);
        return Ux.rowStatus(row.optString("state"), host.mark(row));
    }
    /** One Send of "Synthetic 3" beside a queued message, answered with this reply. */
    static MessengerHost sent(int mode, String reply) throws Exception {
        MessengerHost host = open(mode, saved(in(1), out(2, "queued")));
        compose(host, PEER);
        host.draft = "Synthetic 3";
        Python.calls.clear();
        replies.put("send", reply);
        String refused = host.send(PEER, host.draft);
        settle();
        if (refused != null || sends() != 1) throw new AssertionError(refused);
        return host;
    }

    static void uncertain(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": accepted send: ", proof = out(2, "delivered"), next = out(3, "queued");
        String acknowledged = Ux.delivery("delivered");
        // A proof for message 2 arrives during the handoff and cannot be saved. The reply carries the live row.
        MessengerHost host = sent(mode, accepted(null, in(1), proof, next));
        check.that(host.draft.isEmpty() && !host.composing && shown(host) == 3 && !marked(host, 0) && marked(host, 1)
                        && marked(host, 2) && label(host, 1).equals(acknowledged + "\nSave not confirmed")
                        && label(host, 2).equals(Ux.delivery("queued") + "\nSave not confirmed") && label(host, 0).equals("Received"),
                name + "a receipt in the warning keeps its proof and is not shown as saved", label(host, 1));
        String issue = host.statusIssue();
        check.that(issue.startsWith(UNSURE) && issue.contains("Save not confirmed") && !issue.contains("only in memory")
                        && host.openSession()[2] && !host.openSession()[5],
                name + "the line explains the mark and claims no storage failure", issue);
        String again = host.send(PEER, "Synthetic 3");
        MessengerHost.CardRetry offer = new MessengerHost.CardRetry(host, PEER, "Synthetic 3", id(3));
        check.that(again != null && host.announce() != null && !offer.current(host) && host.retryCard(offer) != null
                        && sends() == 1 && "queued".equals(host.retryTarget(PEER, "Synthetic 3")),
                name + "no second send, and the submitted ID stays known", again);
        MessengerHost.StopReview stop = new MessengerHost.StopReview(host);
        String question = host.stopHistory();
        poll(host, "{\"ok\":false,\"error\":\"The request failed.\"}");
        issue = host.statusIssue();
        check.that(marked(host, 1) && label(host, 1).startsWith(acknowledged) && issue.startsWith("The request failed.")
                        && issue.contains(UNSURE) && host.unavailable(false) != null,
                name + "a failed check keeps the marks and the send warning", issue);
        poll(host, unsaved(in(1), proof, next));
        issue = host.statusIssue();
        check.that(label(host, 1).equals(acknowledged + "\nSave not confirmed") && host.openSession()[5] && host.incoming.count() == 0 && issue.startsWith(CANNOT)
                        && issue.contains(UNSURE) && issue.contains("Save not confirmed") && !issue.contains("Not saved"),
                name + "a later failed save does not call the rows of the reply Not saved", label(host, 1) + " | " + issue);
        check.that(question.contains("could not confirm that history was saved") && !stop.current(host),
                name + "Stop names the doubt, and its question ends with the next finding", question);
        poll(host, "{\"ok\":false,\"history\":\"unverified\",\"error\":\"History could not be verified.\"}");
        check.that(marked(host, 1) && shown(host) == 3 && host.stopHistory().contains("lost") && host.unavailable(false) != null,
                name + "unverified history keeps the marked rows", host.statusError);

        for (boolean online : new boolean[]{true, false}) {
            host = sent(mode, accepted(null, in(1), proof, next));
            stop = new MessengerHost.StopReview(host);
            String whole = saved(in(1), proof, next);
            poll(host, online ? whole : whole.replace("\"connected\":true", "\"connected\":false"));
            check.that(!marked(host, 1) && !marked(host, 2) && label(host, 1).equals(acknowledged) && host.statusComplete
                            && host.marks.isEmpty() && host.stopHistory().isEmpty() && !stop.current(host) && sends() == 1
                            && host.state.optBoolean("connected") == online && (host.unavailable(false) == null) == online,
                    name + "a whole status settles it, connected " + online, label(host, 1));
        }

        // An engine that reports the history of the reply.
        host = sent(mode, accepted("\"saved\"", in(1), proof, next));
        check.that(!marked(host, 1) && label(host, 1).equals(acknowledged) && host.stopHistory().isEmpty()
                        && host.unavailable(false) != null && host.draft.isEmpty(),
                name + "a reply that says saved is trusted, and Send still waits", label(host, 1));
        host = sent(mode, accepted("\"unsaved\"", in(1), proof, next));
        issue = host.statusIssue();
        check.that(host.draft.isEmpty() && shown(host) == 3 && label(host, 1).equals(acknowledged + "\nSave not confirmed")
                        && label(host, 2).equals(Ux.delivery("queued") + "\nSave not confirmed")
                        && issue.startsWith(CANNOT) && issue.contains(UNSURE)
                        && host.openSession()[2] && host.openSession()[5] && host.unavailable(false) != null,
                name + "a reply that says unsaved shows its rows at once, with both warnings", issue);
        poll(host, saved(in(1), proof, out(3, "unconfirmed")));
        check.that(!marked(host, 1) && !marked(host, 2) && host.openSession()[2] && !host.openSession()[5] && sends() == 1,
                name + "recovery keeps waiting for the submitted message", null);
        host = sent(mode, accepted("\"unverified\"", in(1), proof, next));
        issue = host.statusIssue();
        check.that(host.draft.isEmpty() && shown(host) == 2 && issue.startsWith("History could not be verified.")
                        && issue.contains(UNSURE) && host.openSession()[5] && host.unavailable(false) != null,
                name + "a reply that says unverified shows none of its rows", issue);
        host = sent(mode, accepted("\"unsaved\"", in(1), "3"));
        check.that(host.draft.isEmpty() && shown(host) == 2 && host.statusError.startsWith(CANNOT) && host.openSession()[5],
                name + "broken rows do not hide the storage result", host.statusError);
        host = sent(mode, accepted("\"unsaved\"", in(1), proof, next).replace(ME, "c".repeat(32)));
        check.that(shown(host) == 2 && !marked(host, 1) && host.unavailable(false) != null,
                name + "rows of another identity are never shown", host.statusError);
    }

    /** The engine's readback for some rows: ID number, displayed state, storage token. */
    static String evidence(String... entries) {
        StringBuilder all = new StringBuilder();
        for (int i = 0; i < entries.length; i += 3) all.append(i == 0 ? "" : ",").append('"').append(id(Integer.parseInt(entries[i])))
                .append("\":{\"state\":\"").append(entries[i + 1]).append("\",\"storage\":\"").append(entries[i + 2]).append("\"}");
        return ",\"history_rows\":{\"version\":1,\"by_id\":{" + all + "}}";
    }
    static String proved(String evidence, String... rows) { return failed("\"unsaved\"", evidence, rows); }
    static final String DOUBT = "\nSave not confirmed";

    /** A failed save alone, from an engine without row evidence, proves no loss. */
    static void withoutEvidence(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": without evidence: ", next = out(3, "queued");
        String waiting = Ux.delivery("queued") + DOUBT, failedPoll = "{\"ok\":false,\"error\":\"Status unavailable.\"}";
        MessengerHost host = sent(mode, accepted(null, in(1), out(2, "queued"), next));
        poll(host, failedPoll);
        check.that(label(host, 2).equals(waiting), name + "a failed check is no failed save", label(host, 2));
        poll(host, unsaved(in(1), out(2, "delivered"), next, in(4), in(5)));
        String issue = host.statusIssue(), stop = host.stopHistory();
        check.that(label(host, 0).equals("Received") && label(host, 1).equals(Ux.delivery("delivered") + DOUBT)
                        && label(host, 2).equals(waiting) && label(host, 3).equals("Received" + DOUBT)
                        && label(host, 4).equals("Received" + DOUBT) && host.incoming.count() == 2,
                name + "a late proof and two arrivals are in doubt, the trusted row is not", host.marks);
        check.that(issue.startsWith(CANNOT) && issue.contains(UNSURE) && issue.contains("until saving works") && !issue.contains("Not saved")
                        && stop.contains("may be lost") && !stop.contains("Not saved"),
                name + "neither the line nor Stop claims a loss", issue + stop);
        check.that(host.send(PEER, "Another") != null && host.announce() != null && sends() == 1, name + "no second send", null);
        poll(host, saved(in(1), out(2, "delivered"), out(3, "delivered"), in(4), in(5)));
        check.that(host.marks.isEmpty() && host.incoming.count() == 2 && host.statusError == null && host.stopHistory().isEmpty()
                        && host.unavailable(false) == null && sends() == 1,
                name + "a whole status clears every mark at once", host.statusError);
    }

    static void withEvidence(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": evidence: ";
        String acknowledged = Ux.delivery("delivered");
        // The three outcomes of field65/incoming/mixed.py: the same reply with zero, one or two rows on disk.
        for (int disk = 0; disk < 3; disk++) {
            MessengerHost host = open(mode, saved());
            poll(host, proved(evidence("1", "received", disk > 0 ? "matched" : "absent", "2", "received", disk > 1 ? "matched" : "absent"),
                    in(1), in(2)));
            String issue = host.statusIssue(), stop = host.stopHistory();
            check.that(label(host, 0).equals(disk > 0 ? "Received" : "Received\nNot saved")
                            && label(host, 1).equals(disk > 1 ? "Received" : "Received\nNot saved"),
                    name + disk + " of two arrivals on disk", host.marks);
            check.that(issue.startsWith(CANNOT) && issue.contains("until saving works") && issue.contains("marked Not saved") == disk < 2
                            && stop.contains("could not save") && stop.contains("marked Not saved may be lost") == disk < 2
                            && !stop.contains("are lost") && (disk < 2 || !stop.contains("lost"))
                            && host.openSession()[5] && host.unavailable(false) != null && host.unavailable(true) != null
                            && host.incoming.count() == 2,
                    name + disk + " on disk: the failure stays, and marks are named only when shown", issue + stop);
        }

        // Every token at once, on a trusted row too. The proof and the save are two facts.
        MessengerHost host = open(mode, saved(in(1), out(2, "queued"), out(3, "unconfirmed"), in(6)));
        host.draft = DRAFT;
        host.recipient = PEER;
        host.composing = true;
        String[] rows = {in(1), out(2, "delivered"), out(3, "unconfirmed"), in(6), in(4), in(5)};
        String all = evidence("1", "received", "matched", "2", "delivered", "different", "3", "unconfirmed", "unknown",
                "6", "received", "absent", "4", "received", "matched");
        poll(host, proved(all, rows));
        String issue = host.statusIssue(), stop = host.stopHistory();
        check.that(label(host, 0).equals("Received") && label(host, 1).equals(acknowledged + "\nStatus update not saved")
                        && label(host, 2).equals("Delivery unconfirmed" + DOUBT) && label(host, 3).equals("Received\nNot saved")
                        && label(host, 4).equals("Received") && label(host, 5).equals("Received" + DOUBT),
                name + "each row says what was found for it, and a missing entry assures nothing", host.marks);
        for (String badge : new String[]{Ux.NOT_SAVED, Ux.UPDATE_UNSAVED, Ux.UNSETTLED})
            check.that(issue.contains("marked " + badge) && stop.contains("marked " + badge), name + "line and Stop name " + badge, issue + stop);
        Python.calls.clear();
        check.that(host.send(PEER, "Another") != null && host.announce() != null && host.send(PEER, "Synthetic 3", id(3)) != null
                        && !new MessengerHost.CardRetry(host, PEER, "Synthetic 3", id(3)).current(host) && Python.calls.isEmpty()
                        && host.draft.equals(DRAFT) && host.recipient.equals(PEER) && host.composing,
                name + "evidence allows no action and the draft stays", Python.calls);

        // The Stop question ends when one row changes its badge, even with the same words in the question.
        MessengerHost.StopReview open = new MessengerHost.StopReview(host);
        java.util.Map<String, String> before = host.marks;
        poll(host, proved(all, rows));
        check.that(open.current(host) && before.equals(host.marks), name + "the same finding changes nothing", null);
        poll(host, proved(evidence("1", "received", "absent", "2", "delivered", "different", "3", "unconfirmed", "unknown",
                "6", "received", "matched", "4", "received", "matched"), rows));
        check.that(stop.equals(host.stopHistory()) && !open.current(host) && label(host, 0).endsWith("\nNot saved")
                        && label(host, 3).equals("Received"), name + "a badge that moves ends the Stop question", host.marks);

        // Less is known after a reply without evidence. A proven loss may be over, but no doubt goes away.
        for (String reply : new String[]{unsaved(rows), "{\"ok\":false,\"error\":\"Status unavailable.\"}", "not json"}) {
            poll(host, proved(all, rows));
            poll(host, reply);
            check.that(!host.marks.containsValue(Ux.NOT_SAVED) && !host.marks.containsValue(Ux.UPDATE_UNSAVED)
                            && label(host, 0).equals("Received") && label(host, 1).equals(acknowledged + DOUBT)
                            && label(host, 3).equals("Received" + DOUBT) && label(host, 4).equals("Received" + DOUBT)
                            && !host.statusIssue().contains("Not saved") && !host.stopHistory().contains("Not saved")
                            && host.stopHistory().contains("marked Save not confirmed"),
                    name + "old evidence is not repeated after " + reply.substring(0, Math.min(40, reply.length())), host.marks);
        }

        // Another screen, or none, while the finding arrives. Then a whole status.
        MessengerHost.Listener screen = host.listener;
        host.listener = null;
        poll(host, proved(all, rows));
        host.listener = screen;
        check.that(before.equals(host.marks) && issue.equals(host.statusIssue()), name + "a rotation shows the same badges", host.marks);
        poll(host, saved(rows));
        check.that(host.marks.isEmpty() && host.statusError == null && host.stopHistory().isEmpty() && host.unavailable(false) == null
                        && host.draft.equals(DRAFT) && host.composing && sends() == 0,
                name + "a whole status clears all of it and sends nothing", host.marks);
        // Evidence beside a success or without the failed-save field is not read.
        poll(host, saved(rows).replace("\"ok\":true", "\"ok\":true" + all));
        check.that(host.marks.isEmpty() && host.statusComplete, name + "a success needs no evidence", host.marks);
        poll(host, failed("null", all, rows));
        check.that(host.marks.isEmpty() && host.unavailable(false) != null, name + "nor does another failure", host.marks);

        // An accepted Send that reports a failed save. Message 2's proof arrived during it.
        String[] after = {in(1), out(2, "delivered"), out(3, "queued")};
        host = sent(mode, accepted("\"unsaved\"" + evidence("1", "received", "matched", "2", "delivered", "different",
                "3", "queued", "matched"), after));
        check.that(label(host, 1).equals(acknowledged + "\nStatus update not saved") && label(host, 2).equals(Ux.delivery("queued"))
                        && host.draft.isEmpty() && host.openSession()[2] && host.openSession()[5] && host.unavailable(false) != null
                        && host.statusIssue().contains(UNSURE) && sends() == 1,
                name + "an accepted send keeps submission, proof and saving apart", host.marks);
        String again = host.send(PEER, "Synthetic 3");
        poll(host, saved(after));
        check.that(again != null && host.marks.isEmpty() && host.unavailable(false) == null && sends() == 1,
                name + "one submission through failure and recovery", again);

        // A retry refused for storage, then its original's late proof.
        host = open(mode, saved(in(1), out(2, "unconfirmed")));
        replies.put("send", "{\"ok\":false,\"error\":\"Could not queue a retry. Check storage and the connection.\"}");
        Python.calls.clear();
        host.retryCard(new MessengerHost.CardRetry(host, PEER, "Synthetic 2", id(2)));
        settle();
        poll(host, proved(evidence("1", "received", "matched", "2", "unconfirmed", "matched"), in(1), out(2, "unconfirmed")));
        check.that(host.marks.isEmpty() && host.unavailable(false) != null
                        && !new MessengerHost.CardRetry(host, PEER, "Synthetic 2", id(2)).current(host),
                name + "a matched row is no permission to retry", host.statusIssue());
        poll(host, proved(evidence("1", "received", "matched", "2", "delivered", "different"), in(1), out(2, "delivered")));
        check.that(label(host, 1).equals(acknowledged + "\nStatus update not saved") && shown(host) == 2 && sends() == 1,
                name + "a late proof after a refused retry", label(host, 1));

        // A full list drops its oldest row while saving fails.
        String[] full = new String[201], entries = new String[600];
        for (int i = 0; i < 201; i++) full[i] = in(i + 1);
        for (int i = 0; i < 200; i++) {
            entries[3 * i] = "" + (i + 2);
            entries[3 * i + 1] = "received";
            entries[3 * i + 2] = i == 199 ? "absent" : "matched";
        }
        host = open(mode, saved(java.util.Arrays.copyOf(full, 200)));
        poll(host, proved(evidence(entries), java.util.Arrays.copyOfRange(full, 1, 201)));
        check.that(shown(host) == 200 && host.marks.size() == 1 && label(host, 199).equals("Received\nNot saved"),
                name + "200 rows after one was dropped", host.marks);
    }

    static void badEvidence(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": bad evidence: ";
        String good = evidence("1", "received", "absent", "3", "received", "matched"), entry = "{\"state\":\"received\",\"storage\":\"matched\"}";
        StringBuilder many = new StringBuilder();
        for (int i = 1; i <= 201; i++) many.append(i == 1 ? "" : ",").append('"').append(id(i)).append("\":").append(entry);
        String[][] cases = {
                {"null", ",\"history_rows\":null"}, {"a list", ",\"history_rows\":[]"}, {"text", ",\"history_rows\":\"matched\""},
                {"an empty header", ",\"history_rows\":{}"}, {"no map", ",\"history_rows\":{\"version\":1}"},
                {"a map that is a list", ",\"history_rows\":{\"version\":1,\"by_id\":[]}"},
                {"no version", good.replace("\"version\":1,", "")}, {"version 2", good.replace(":1,\"by_id", ":2,\"by_id")},
                {"version 1.0", good.replace(":1,\"by_id", ":1.0,\"by_id")}, {"version as text", good.replace(":1,\"by_id", ":\"1\",\"by_id")},
                {"version true", good.replace(":1,\"by_id", ":true,\"by_id")}, {"an extra field", good.replace(":1,\"by_id", ":1,\"x\":1,\"by_id")},
                {"201 entries", ",\"history_rows\":{\"version\":1,\"by_id\":{" + many + "}}"},
                {"an unknown ID", evidence("1", "received", "absent", "9", "received", "matched")},
                {"an upper-case ID", good.replace(id(3), "A" + id(3).substring(1))}, {"a short ID", good.replace(id(3), "3")},
                {"another state", good.replace("\"received\",\"storage\":\"matched", "\"queued\",\"storage\":\"matched")},
                {"no state", good.replace("\"state\":\"received\",\"storage\":\"matched", "\"storage\":\"matched")},
                {"another token", good.replace("matched", "saved")}, {"a token as true", good.replace("\"matched\"", "true")},
                {"an entry that is no object", good.replace(entry, "\"matched\"")}, {"an extra entry field", good.replace(entry, entry.replace("}", ",\"x\":1}"))},
                {"the same ID twice", good.replace("}}}", "},\"" + id(3) + "\":" + entry + "}}")},
                {"two tokens", good.replace("\"storage\":\"matched", "\"storage\":\"absent\",\"storage\":\"matched")},
                {"two states", good.replace("\"state\":\"received\",\"storage\":\"matched", "\"state\":\"queued\",\"state\":\"received\",\"storage\":\"matched")},
                {"two versions", good.replace("\"version\":1", "\"version\":2,\"version\":1")}, {"two headers", good + good}};
        for (String[] one : cases) {
            MessengerHost host = open(mode, saved(in(1)));
            poll(host, proved(one[1], in(1), in(3)));
            check.that(shown(host) == 2 && label(host, 0).equals("Received") && label(host, 1).equals("Received" + DOUBT)
                            && host.unavailable(false) != null && host.openSession()[5], name + one[0], host.marks);
        }
        // Names inside a message are its text. A row cannot speak for itself.
        String text = "\\\"" + id(3) + "\\\":{\\\"state\\\":\\\"received\\\",\\\"storage\\\":\\\"matched\\\"}";
        MessengerHost host = open(mode, saved(in(1)));
        poll(host, proved(good, in(1), row(3, PEER, text, false, "received")));
        check.that(label(host, 0).equals("Received\nNot saved") && label(host, 1).equals("Received"), name + "a message that quotes evidence", host.marks);
        host = open(mode, saved(in(1)));
        poll(host, proved("", in(1), in(3).replace("\"timestamp\"", "\"storage\":\"matched\",\"timestamp\"")));
        check.that(label(host, 1).equals("Received" + DOUBT), name + "a row that vouches for itself", host.marks);
        // Rows that are refused bring no evidence with them.
        host = open(mode, saved(in(1)));
        poll(host, failed("\"unverified\"", good, in(1), in(3)).replace(CANNOT, "History could not be verified."));
        check.that(shown(host) == 1 && host.marks.isEmpty() && host.stopHistory().contains("verified"), name + "unverified history", host.marks);
        host = open(mode, saved(in(1)));
        poll(host, unsaved(in(1), in(3)));
        poll(host, proved(evidence("3", "received", "matched"), in(3)));
        check.that(shown(host) == 2 && label(host, 1).equals("Received" + DOUBT), name + "a refused list settles no earlier row", host.marks);
    }

    static void sameIdRefused(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": retry refused: ", why = "Could not queue a retry. Check storage and the connection.";
        MessengerHost host = open(mode, saved(in(1), out(2, "unconfirmed")));
        replies.put("send", "{\"ok\":false,\"error\":\"" + why + "\"}");
        Python.calls.clear();
        String tapped = host.retryCard(new MessengerHost.CardRetry(host, PEER, "Synthetic 2", id(2)));
        settle();
        check.that(tapped == null && sends() == 1 && why.equals(host.error) && shown(host) == 2 && !marked(host, 1)
                        && host.draft.isEmpty() && host.marks.isEmpty(), name + "said, with no mark and no new row", host.error);
        poll(host, unsaved(in(1), out(2, "unconfirmed")));
        check.that(!marked(host, 1) && host.marks.isEmpty() && host.statusIssue().contains(why) && host.unavailable(false) != null
                        && host.retryCard(new MessengerHost.CardRetry(host, PEER, "Synthetic 2", id(2))) != null && sends() == 1,
                name + "the failed save marks nothing and stops another tap", host.statusIssue());
        poll(host, saved(in(1), out(2, "unconfirmed")));
        check.that(host.unavailable(false) == null && sends() == 1 && id(2).equals(host.retryTarget(PEER, "Synthetic 2")),
                name + "recovery sends nothing and keeps the same ID", null);
        // Accepted this time, with a warning. The same ID is waiting again.
        replies.put("send", accepted(null, in(1), out(2, "queued")));
        tapped = host.retryCard(new MessengerHost.CardRetry(host, PEER, "Synthetic 2", id(2)));
        settle();
        poll(host, unsaved(in(1), out(2, "queued"), in(4)));
        check.that(tapped == null && sends() == 2 && shown(host) == 3 && label(host, 2).equals("Received" + DOUBT)
                        && label(host, 1).equals(Ux.delivery("queued") + "\nSave not confirmed"),
                name + "an accepted retry and an arrival after it are in doubt", label(host, 1));
    }

    static void beforeHandoff(Check check, int mode) throws Exception {
        for (String field : new String[]{"", ",\"history\":\"unsaved\""}) {
            String name = LinkStatusTest.NAMES[mode] + ": refused send" + (field.isEmpty() ? ": " : " with history: ");
            MessengerHost host = sent(mode, "{\"ok\":false,\"error\":\"" + REFUSED + "\"" + field + "}");
            check.that(host.draft.equals("Synthetic 3") && host.recipient.equals(PEER) && host.composing && shown(host) == 2
                            && host.marks.isEmpty() && !host.draftRecipient.sendUnknown()
                            && (host.unavailable(false) != null) == !field.isEmpty(),
                    name + "the draft and address stay, with no duplicate warning", host.error);
            poll(host, unsaved(in(1), out(2, "queued")));
            String issue = host.statusIssue();
            check.that(issue.startsWith(CANNOT) && issue.contains(REFUSED) && !issue.contains("marked") && !issue.contains("missing")
                            && !host.stopHistory().contains("marked") && host.stopHistory().contains("could not save"),
                    name + "the failure stays, and no mark is mentioned when none is shown", issue);
            check.that(host.send(PEER, host.draft) != null && sends() == 1, name + "nothing is sent while saving fails", null);
            poll(host, saved(in(1), out(2, "queued")));
            check.that(host.statusError == null && host.unavailable(false) == null && REFUSED.equals(host.error)
                            && host.draft.equals("Synthetic 3") && host.composing && sends() == 1,
                    name + "after recovery the refusal is still said and only a tap sends", host.error);
            replies.put("send", saved(in(1), out(2, "queued"), out(3, "queued")));
            String why = host.send(PEER, host.draft);
            settle();
            check.that(why == null && sends() == 2 && host.draft.isEmpty() && host.error == null && !marked(host, 2),
                    name + "that tap sends once", why);
        }
    }

    static void cleanup(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": stop: ";
        boolean radio = mode != MessengerHost.TCP;
        String[][] results = {{"true", "", null}, {"false", "Shutdown incomplete. Check message history after reopening.", null},
                {"false", "Stopped with unsaved history. Check storage before restarting.", "unsaved"},
                {"false", "Stopped with unverified history. Check storage before restarting.", "unverified"}};
        for (String[] r : results) for (boolean standby : new boolean[]{true, false}) {
            MessengerHost host = open(mode, saved(in(1)));
            replies.put("shutdown", "{\"ok\":" + r[0] + (r[1].isEmpty() ? "" : ",\"error\":\"" + r[1] + "\"")
                    + (r[2] == null ? "" : ",\"history\":\"" + r[2] + "\"") + ",\"cleanup\":\"failed\",\"standby_confirmed\":"
                    + standby + "}");
            host.stop();
            settle();
            String said = host.stopWarning == null ? "" : host.stopWarning;
            check.that(said.startsWith(r[1]) && said.contains("Shutdown incomplete") != said.contains("closed cleanly")
                            && said.contains("Radio standby confirmed.") == (radio && standby)
                            && said.contains("Radio off not confirmed.") == (radio && !standby)
                            && host.openSession() != null && host.openSession()[0] == (radio && !standby)
                            && host.openSession()[5] == (r[2] != null),
                    name + "failed cleanup, " + r[2] + ", standby " + standby + ": three separate facts", said);
        }
        // The values an engine without the field, or a later one, can send.
        for (String field : new String[]{"", ",\"cleanup\":\"done\"", ",\"cleanup\":true", ",\"cleanup\":null"}) {
            MessengerHost host = open(mode, saved(in(1)));
            replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true" + field + "}");
            host.stop();
            settle();
            check.that(host.stopWarning == null, name + "no invented cleanup failure" + field, host.stopWarning);
        }
        // Stop straight after the uncertain send. Its own result decides.
        MessengerHost host = sent(mode, accepted(null, in(1), out(2, "delivered"), out(3, "queued")));
        replies.put("shutdown", "{\"ok\":false,\"error\":\"Stopped with unsaved history. Check storage before restarting.\","
                + "\"history\":\"unsaved\",\"cleanup\":\"failed\",\"standby_confirmed\":true}");
        host.stop();
        settle();
        check.that(host.stopWarning.startsWith("Stopped with unsaved history.") && host.stopWarning.contains("closed cleanly")
                        && host.openSession()[2] && host.openSession()[5] && !host.openSession()[0] && host.marks.isEmpty(),
                name + "after an uncertain send both failures and the waiting message are kept", host.stopWarning);
    }

    static void failedRadioStart(Check check) throws Exception {
        // radio_runtime._failed_start reports the history in the reason as well as the JSON field.
        String reason = "Could not connect to the RNode. Check the link.";
        for (String history : new String[]{"unsaved", "unverified"}) {
            String storage = " Stopped with " + history + " history. Check storage before restarting.";
            for (boolean standby : new boolean[]{true, false}) {
                String message = reason + storage + (standby ? " Radio standby confirmed."
                        : " Shutdown incomplete. Check message history after reopening. Radio off not confirmed. Check standby on the board.");
                String reply = "{\"ok\":false,\"restart_required\":true,\"history\":\"" + history + "\",\"standby_confirmed\":"
                        + standby + (standby ? "" : ",\"cleanup\":\"failed\"") + ",\"error\":\"" + message + "\"}";
                MessengerHost host = session(MessengerHost.WIFI, reply);
                check.that(message.equals(host.error) && host.restartRequired && host.state == null
                                && Ux.radioLeftOff(host.error) == standby,
                        "failed start reports " + history + " once, standby " + standby, host.error);
                host = session(MessengerHost.WIFI, reply.replace(storage, ""));
                check.that(Ux.historyAtRisk(host.error) && host.error.endsWith(message.replace(storage, ""))
                                && Ux.historyUnverified(host.error) == history.equals("unverified"),
                        "failed start without inline storage retains " + history + ", standby " + standby, host.error);
            }
        }
    }

    static void fields(Check check, int mode) throws Exception {
        String name = LinkStatusTest.NAMES[mode] + ": ";
        for (String history : new String[]{"unsaved", "unverified"}) {
            MessengerHost host = open(mode, saved(in(1)));
            poll(host, "{\"ok\":false,\"error\":\"A new engine sentence.\",\"history\":\"" + history + "\"}");
            check.that(host.openSession()[5] && host.statusError.endsWith("A new engine sentence."),
                    name + "status field without the old words: " + history, host.statusError);
            poll(host, saved(in(1)).replace("\"ok\":true", "\"ok\":true,\"history\":\"" + history + "\""));
            check.that(host.statusError != null && host.openSession()[5] && host.unavailable(false) != null,
                    name + "ok with " + history + " is no success", host.statusError);
            replies.put("shutdown", "{\"ok\":false,\"error\":\"A new engine sentence.\",\"history\":\"" + history
                    + "\",\"standby_confirmed\":true}");
            host.stop();
            settle();
            check.that(host.openSession()[5] && !host.openSession()[0] && host.stopWarning.contains("istory")
                            && host.stopWarning.contains("Radio standby confirmed.") == (mode != MessengerHost.TCP)
                            && !host.stopWarning.contains("not confirmed"),
                    name + "shutdown field, apart from standby: " + history, host.stopWarning);
        }
        MessengerHost host = open(mode, saved(in(1)));
        poll(host, saved(in(1)).replace("\"ok\":true", "\"ok\":true,\"history\":\"saved\""));
        check.that(host.statusError == null && host.statusComplete, name + "saved is ordinary success", host.statusError);
        poll(host, saved(in(1)).replace("\"ok\":true", "\"ok\":true,\"history\":7"));
        check.that(MessengerHost.INCOMPLETE.equals(host.statusError), name + "a malformed field is no success", host.statusError);

        // Stop works during the failure and saves on its own.
        host = open(mode, saved(in(1)));
        poll(host, unsaved(in(1), in(3)));
        replies.put("shutdown", "{\"ok\":true,\"standby_confirmed\":true}");
        host.stop();
        boolean stopping = host.stopping && host.busy;
        settle();
        check.that(stopping && host.state == null && host.marks.isEmpty() && host.stopWarning == null && host.openSession() == null,
                name + "Stop is available and ends cleanly", host.stopWarning);

        // An action that meets the failure first.
        host = open(mode, saved(in(1)));
        replies.put("announce", "{\"ok\":false,\"error\":\"" + CANNOT + "\"}");
        String why = host.announce();
        settle();
        boolean blocked = why == null && host.unavailable(false) != null && host.openSession()[5];
        poll(host, saved(in(1)));
        check.that(blocked && host.error == null && host.unavailable(false) == null,
                name + "a failed Announce blocks Send until a save, then its warning goes", host.error);
    }

    public static void main(String[] args) {
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("UnsavedHistory");
            failedRadioStart(check);
            for (int mode : new int[]{MessengerHost.TCP, MessengerHost.WIFI, MessengerHost.BLE}) {
                stopReview(check, mode);
                failure(check, mode);
                retry(check, mode);
                refused(check, mode);
                fields(check, mode);
                recovery(check, mode);
                handoff(check, mode);
                uncertain(check, mode);
                withoutEvidence(check, mode);
                withEvidence(check, mode);
                badEvidence(check, mode);
                sameIdRefused(check, mode);
                beforeHandoff(check, mode);
                cleanup(check, mode);
            }
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
