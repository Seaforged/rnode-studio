package org.seaforged.rnode.messenger;

import org.json.JSONObject;

/** Text for one explicit check. Counts refer to envelopes, which can be replays. */
final class MailboxText {
    private MailboxText() {}

    static boolean valid(String profile, String sender, String node) {
        return profile != null && sender != null && node != null
                && profile.matches("[0-9a-f]{32}") && sender.matches("[0-9a-f]{32}")
                && node.matches("[0-9a-f]{32}") && !profile.equals(sender)
                && !profile.equals(node) && !node.equals(sender);
    }

    /** Said once above the fields that come back after an interruption. */
    static String closed(String why) {
        return "The review closed because " + why + ". Nothing was sent from it. What you typed is still here. "
                + "Check every field, then review again.";
    }

    /** The worker never reached the engine: the tap was cancelled, or the link or the session was no longer current. */
    static final String NOT_SENT = "Mailbox check not started. It was cancelled, or the connection changed, before "
            + "any request was sent. Nothing was fetched and no removal was requested.";

    /**
     * Whether value is what mailbox_api._reply writes: its seven fields, counts that fit each other
     * and a removal count only when removal was selected. Anything else proves nothing.
     */
    static boolean whole(JSONObject value, boolean removalSelected) {
        Object ok = value.opt("ok"), status = value.opt("status"), more = value.opt("more");
        if (!(ok instanceof Boolean) || !(status instanceof String) || !(more instanceof Boolean)) return false;
        long[] n = new long[4];
        String[] keys = {"listed", "requested", "verified", "cleanup_attempted"};
        for (int i = 0; i < 4; i++) {
            Object count = value.opt(keys[i]);
            if (!(count instanceof Integer || count instanceof Long) || (n[i] = ((Number) count).longValue()) < 0) return false;
        }
        // mailbox_sync limits the list to 64 and requests at most three items per page.
        // The only removal handoff covers every verified item in this batch.
        long listed = n[0], requested = n[1], verified = n[2], attempted = n[3];
        if (listed > 64 || requested > 3 || requested > listed || verified > requested
                || (attempted != 0 && (!removalSelected || attempted != verified))) return false;
        boolean next = (Boolean) more;
        if (next && (!status.equals("partial") || requested != 3 || listed <= requested)) return false;
        if ((Boolean) ok) {
            if (status.equals("empty")) return listed == 0;
            if (status.equals("end_of_list")) return listed > 0 && requested == 0;
            if (requested == 0 || (removalSelected && attempted != verified)) return false;
            return (verified == requested && !next) ? status.equals("verified") : status.equals("partial");
        }
        switch ((String) status) {
            case "invalid_grant":
            case "invalid_page":
            case "busy":
            case "unsupported_version":
            case "unavailable":
            case "invalid_list":
            case "stopped":
                return listed == 0;
            case "save_unconfirmed":
                return attempted == 0 && (listed == 0 || verified < requested);
            case "readback_failed":
                return removalSelected && attempted == 0 && verified > 0;
            case "request_failed":
            case "invalid_response":
                return verified == attempted;
            case "cancelled":
            case "expired":
            case "profile_unavailable":
            case "link_lost":
            case "close_failed":
            case "error":
                return true;
            default:
                return false;
        }
    }

    /** Removal is offered only for a completed check that saved something and did not already ask. */
    static boolean removable(JSONObject value, boolean removalSelected) {
        return !removalSelected && value != null && whole(value, false)
                && value.optBoolean("ok") && value.optLong("verified") > 0;
    }

    static String summary(JSONObject value, boolean removalSelected) {
        if (value == null || !whole(value, removalSelected)) {
            // No readable answer. The review remembers consent but cannot establish that a request was sent.
            String lead = value == null ? "Check interrupted." : "Mailbox result could not be read.";
            return removalSelected
                    ? lead + " You selected removal. Deletion is unconfirmed. "
                        + "Check Saved messages before trying again."
                    : lead + " Review the inbox before trying again.";
        }
        String status = value.optString("status");
        long count = value.optLong("verified");
        // mailbox_api's exception fallback drops all counts, even if a request already left.
        if (status.equals("error") && value.optLong("listed") == 0 && removalSelected) {
            return "Mailbox check incomplete. You selected removal. Deletion is unconfirmed. "
                    + "Check Saved messages before trying again.";
        }
        String note;
        switch (status) {
            case "empty":
                note = "Check complete. The node listed no messages for this profile.";
                break;
            case "end_of_list":
                note = "No more items on this list.";
                break;
            case "verified":
            case "partial":
                note = "Verified " + count + " of " + value.optLong("requested")
                        + " requested. " + (count == 0 ? "Nothing was saved."
                        : "Verified messages are saved on this phone. One you already had is not added twice.");
                if (count < value.optLong("requested"))
                    note += " Other requested items were unavailable or could not be verified."
                            + " No removal requested for unverified items.";
                break;
            case "unavailable":
                note = "Nothing was requested. This phone does not know this sender yet, or has no route to the node. "
                        + "Check both addresses, then ask the operator and the sender to announce.";
                break;
            case "invalid_list":
                note = "The list was invalid or exceeded 64 items. Contact the operator.";
                break;
            case "expired":
                note = "Time limit reached. Check your inbox before trying again.";
                break;
            case "cancelled":
            case "link_lost":
                note = "Check interrupted. Recheck the connection and addresses.";
                break;
            case "invalid_page":
                // The engine keeps one continuation and drops it when another check starts.
                note = "That next page is no longer available. Nothing was requested. Start a new check.";
                break;
            case "save_unconfirmed":
                return "Could not confirm a mailbox save. No removal was requested. "
                        + "Check storage and reopen Messenger before trying again.";
            case "readback_failed":
                note = "Could not confirm saved messages. No removal was requested.";
                break;
            default:
                note = "Mailbox check incomplete. Check storage, access and the connection.";
        }
        // Never let a failure read as an empty mailbox. A lost next page already says to start again.
        if (!value.optBoolean("ok") && !status.equals("invalid_page")) {
            note = "Check failed. Messages may still be waiting. " + note;
        }
        // An interrupted check can still have saved copies. Say so before anything about removal.
        if (count > 0 && !status.equals("verified") && !status.equals("partial") && !status.equals("readback_failed")) {
            note += "\n\n" + count + " verified and saved before that.";
        }
        long cleanup = value.optLong("cleanup_attempted");
        if (cleanup > 0) note += "\n\nRemoval attempted for " + cleanup + ". Deletion is unconfirmed.";
        else if (count > 0 && !status.equals("readback_failed")) {
            note += removalSelected ? "\n\nNo removal request was sent." : "\n\nNo removal requested.";
        }
        return note;
    }
}
