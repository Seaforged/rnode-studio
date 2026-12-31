package org.seaforged.rnode.messenger;

import java.util.Locale;

/** Presentation rules shared by the editor, inbox and JVM checks. */
final class Ux {
    private Ux() {}

    /** A phone on its side. Draft, warning and buttons do not fit above each other once the keyboard is open. */
    static boolean lowScreen(int widthDp, int heightDp) { return widthDp >= 560 && heightDp < 480; }

    /** A control has only just appeared. A tap already on its way was meant for what stood there before. */
    static boolean justShown(long since, long now) { return since > 0 && now - since < 1000; }

    static int latestOffset(int viewport, int card) {
        return Math.min(0, viewport - card);
    }

    static boolean latestVisible(int last, int count, int rowBottom, int listBottom) {
        return count > 0 && last == count - 1 && rowBottom > 0 && rowBottom <= listBottom;
    }

    /** A status change can rebind the cards and resize the list in the same frame.
     * Keep the previous reading position until that frame has settled. */
    static final class InboxLayout {
        private boolean scrolling, pending, unresolvedEnd;
        private int corrections;

        void scrolling(boolean active) {
            scrolling = active;
            if (active) {
                pending = false;
                unresolvedEnd = false;
            }
        }

        void changed() {
            pending = !scrolling;
            corrections = 0;
            unresolvedEnd = false;
        }

        boolean pending() { return pending; }

        // Keep one attempt for an older reading position. For the newest
        // message we can use the bound card's height after the first layout.
        boolean correct(boolean misplaced, boolean newest) {
            if (!pending) return false;
            if (misplaced && corrections < (newest ? 2 : 1)) {
                corrections++;
                return true;
            }
            unresolvedEnd = newest && misplaced;
            pending = false;
            return false;
        }

        boolean secondCorrection() { return corrections == 2; }

        boolean canRecord(boolean atEnd) {
            if (pending) return false;
            if (atEnd) unresolvedEnd = false;
            return !unresolvedEnd;
        }
    }

    /** Only the message and recipient bound to this card can open the reply editor. */
    static boolean sameRow(String id, String peer, String currentId, String currentPeer) {
        return id != null && !id.isEmpty() && id.equals(currentId)
                && peer != null && !peer.isEmpty() && peer.equals(currentPeer);
    }

    // An outgoing card can change while the finger is down. A retry must never
    // silently turn into a new, addressed message.
    static String cardBlock(boolean outgoing, String shown, String current, boolean editorEmpty, boolean hasRetryId) {
        if (!outgoing) return null;
        if (!shown.equals(current)) return "Message status changed. Check your inbox.";
        if ("queued".equals(shown)) return "Still queued. Wait for confirmation.";
        if (!"unconfirmed".equals(shown)) return null;
        if (!editorEmpty) return "Finish your draft or clear the recipient before retrying.";
        if (!hasRetryId) return "Retry unavailable. Ask your contact whether it arrived.";
        return null;
    }

    static final String NEARBY = "Nearby devices permission is off. Choose the RNode again to allow it, or allow it in Android app settings.";

    /** Track only IDs in this profile's current incoming history. A held row may appear anywhere. */
    static final class Incoming {
        private java.util.Set<String> known;
        private java.util.LinkedHashSet<String> unread = new java.util.LinkedHashSet<>();

        void update(java.util.List<String> ids) {
            java.util.LinkedHashSet<String> next = new java.util.LinkedHashSet<>();
            if (known != null) {
                for (String id : ids) {
                    if (unread.contains(id) || !known.contains(id)) next.add(id);
                }
            }
            known = new java.util.HashSet<>(ids);
            unread = next;
        }

        void displayed(String id) { unread.remove(id); }
        int count() { return unread.size(); }
        String first() { return unread.isEmpty() ? null : unread.iterator().next(); }
    }

    static String address(String input) {
        if (input == null || input.length() > 256) return null;
        // Accept pasted RNS output and whitespace introduced by line wrapping.
        // Preserve every other character: never silently remove a non-hex digit.
        String value = input.replaceAll("[\\s\\p{Z}\\u200B\\uFEFF]", "");
        if (value.startsWith("<") && value.endsWith(">")) value = value.substring(1, value.length()-1);
        return value.matches("[0-9a-fA-F]{32}") ? value.toLowerCase(Locale.ROOT) : null;
    }

    /**
     * Recipient choices from the addresses of verified incoming history rows, given oldest first.
     * Returns the index of each distinct full address's newest row, newest first. Only the exact
     * stored form is offered; nothing is normalized, merged by prefix or taken from a display name.
     */
    static int[] recentSenders(java.util.List<String> peers, int max) {
        java.util.HashSet<String> listed = new java.util.HashSet<>();
        int[] picks = new int[Math.max(0, Math.min(max, peers.size()))];
        int count = 0;
        for (int i = peers.size() - 1; i >= 0 && count < picks.length; i--) {
            String peer = peers.get(i);
            if (peer != null && peer.matches("[0-9a-f]{32}") && listed.add(peer)) picks[count++] = i;
        }
        return java.util.Arrays.copyOf(picks, count);
    }

    // The Recent senders list holds still while it is open. These say when it is out of date.
    static final String SENDERS_CHANGED = "This list has changed. Tap Refresh list.";
    static final String NO_SENDERS = "No recent senders. When a verified message arrives, tap Refresh list.";
    static final String SENDER_GONE = "That sender is no longer in the recent list. Tap Refresh list and choose again.";

    /** A full address in groups of four for review. address() accepts it back unchanged. */
    static String grouped(String hex) {
        return hex.replaceAll("(.{4})(?!$)", "$1 ");
    }

    static boolean confirmRecipientChange(String entered, String draft, String selected) {
        return !draft.isEmpty() && !entered.trim().isEmpty() && !selected.equals(address(entered));
    }

    /** Keep the draft's confirmed destination separate from the editable field. */
    static final class DraftRecipient {
        private String original;
        private boolean sendUnknown;

        // Observe the same canonical address (or null) shown under the editor.
        void observe(String peer, String draft) {
            if (original == null && !draft.isEmpty()) original = peer;
        }

        String original() { return original; }
        boolean changed(String peer) { return original != null && !original.equals(peer); }
        boolean confirmPicker(String entered, String draft, String selected) {
            return confirmRecipientChange(original == null ? entered : original, draft, selected);
        }
        void approve(String peer) { original = peer; }
        // The draft may outlive a transient bridge error, a poll, or the editor.
        void lostSendReply() { sendUnknown = true; }

        String sendPrompt(String peer) {
            return sendPrompt(peer, null);
        }

        String sendPrompt(String peer, String repeatState) {
            if (!sendUnknown && !changed(peer) && repeatState == null) return null;
            String warning = sendUnknown ? "Messenger could not confirm the previous send. " : "";
            if (repeatState != null) {
                warning += "Your list already shows this text to the selected address as " + delivery(repeatState)
                        + ". It may have arrived, or may still arrive. Ask your contact before sending it again. "
                        + "A second send can create a duplicate.\n\n";
            } else if (sendUnknown) {
                warning += "Check your inbox first. Sending again may create a duplicate.\n\n";
            }
            return warning + (changed(peer)
                    ? "This draft was addressed to\n" + grouped(original) + "\n\nSend it instead to\n"
                    : repeatState == null ? "Send this draft again to\n" : "Send it again to\n") + grouped(peer) + "?";
        }

        void clear() { original = null; sendUnknown = false; }

        boolean sendUnknown() { return sendUnknown; }
        // A draft kept at Stop comes back with the destination and the warning it had.
        void restore(String peer, boolean unknown) { original = peer; sendUnknown = unknown; }
    }

    /**
     * The draft part of the Stop confirmation, read before anything is stored. keepIssue is why
     * Keep draft and stop is not offered, or null. uncertain: an earlier send of it was never confirmed.
     */
    static String stopDraft(String keepIssue, boolean uncertain) {
        String end = "\n\nDiscard draft and stop erases the draft. Cancel returns to it.";
        if (keepIssue != null) {
            return "\n\nYou have an unsent draft. It cannot be kept: " + keepIssue
                    + "\n\nYour draft is still available. Cancel returns to it so you can keep editing or copy the text. "
                    + "Discard draft and stop closes the editor without saving your changes. Any stored copy stays on this phone.";
        }
        return "\n\nYou have an unsent draft. It is held in memory only, so Stop erases it.\n\n"
                + "Keep draft and stop stores this one draft in Messenger’s private storage on this phone. With it go "
                + "the address field as typed, the address the draft was first addressed to, any duplicate warning and "
                + "your own LXMF address, which marks the identity it belongs to. Android backup and device transfer "
                + "leave it out. Messenger does not encrypt it: anyone who can read this app’s data can read all of "
                + "that. It stays until you resume or remove it, or the app’s storage is cleared. Only one draft can "
                + "be kept, and only by this button, each time. Nothing is sent. To get it back, connect with the "
                + "same identity and tap Kept draft.\n\nThis dialog closes if you leave Messenger or rotate the screen."
                + (uncertain ? "\n\nMessenger could not confirm an earlier send of this draft. That warning is kept with it." : "")
                + end;
    }

    /**
     * What the Kept draft dialog says for each DraftKeeper offer. It never includes the draft or an
     * address. why: the reason a stored draft is locked now, in the words Send uses.
     */
    static String keptDraft(int offer, String why) {
        if (offer == DraftKeeper.READY) {
            return "A draft you kept at an earlier Stop is stored on this phone for this identity. Resume puts it back "
                    + "in the editor and removes the stored copy. Nothing is sent until you tap Send message. "
                    + "Discard kept draft deletes it without showing it. This dialog closes if the connection changes "
                    + "or you leave Messenger.";
        }
        String remove = " Remove kept draft deletes it without showing it.";
        if (offer == DraftKeeper.OTHER) {
            return "A draft kept at an earlier Stop is stored on this phone for a different Messenger identity. "
                    + "It stays hidden here. Restore that identity’s profile to resume it." + remove;
        }
        if (offer == DraftKeeper.DAMAGED) {
            return "A kept draft is stored on this phone, but it is incomplete or damaged and cannot be opened." + remove;
        }
        return "A draft kept at an earlier Stop is stored on this phone. It stays hidden until this session is "
                + "connected, its connection check is current and it uses the identity the draft was kept for. "
                + "Then tap Kept draft in the inbox." + (why == null ? "" : " Right now: " + why) + remove;
    }

    static String newMessages(int count) {
        return count == 1 ? "1 new message" : count + " new messages";
    }

    static String delivery(String state) {
        if ("delivered".equals(state)) return "LXMF acknowledged · inbox unconfirmed";
        if ("received".equals(state)) return "Received";
        if ("queued".equals(state)) return "Queued · awaiting confirmation";
        if ("failed".equals(state)) return "Delivery failed";
        if ("unconfirmed".equals(state)) return "Delivery unconfirmed";
        return "Status unknown";
    }

    // Save badges. They speak of this phone's history only, never of delivery.
    static final String NOT_SAVED = "Not saved", UPDATE_UNSAVED = "Status update not saved", UNSETTLED = "Save not confirmed";

    /** The delivery line of a message, as the engine reported it, and its save badge if it has one. */
    static String rowStatus(String state, String mark) {
        return mark == null ? delivery(state) : delivery(state) + "\n" + mark;
    }

    /** Counts only: never the address or text of an unverified message. Absent or negative counts mean none. */
    static String verification(long pending, long expired) {
        String note = "";
        if (pending > 0) note = (pending == 1 ? "1 incoming message is hidden until its sender announces and the signature is verified. It is"
                : pending + " incoming messages are hidden until their senders announce and the signatures are verified. They are")
                + " held briefly in memory only. ";
        if (expired > 0) note += (expired == 1 ? "1 unverified message was" : expired + " unverified messages were") + " discarded this session. ";
        return note.isEmpty() ? null : note + "Ask new contacts to tap Announce.";
    }

    static boolean stampAvailable(String state) {
        return "ready".equals(state) || "unsaved".equals(state);
    }

    /** Only an explicit report from the preparation worker should keep the screen on. */
    static boolean stampWorking(String state) {
        return "working".equals(state);
    }

    /** Offline preparation only, in place of a count that has had no status behind it for 30 seconds. */
    static final String STAMP_SILENT = "No stamp update for over 30 seconds. The stamp may still be in progress. "
            + "If this stays, close Messenger and prepare again.";

    static String stampStatus(String state, long seconds, boolean offline,
                              long writes, long tx, long rx, boolean pending, boolean unconfirmed) {
        if ("failed".equals(state)) return "Stamp preparation failed. Close Messenger and retry.";
        if (stampWorking(state)) return "Preparing stamp · " + seconds + " s";
        if (!stampAvailable(state)) return "Stamp status unavailable.";
        if (offline) return "ready".equals(state)
                ? "Stamp ready and saved. Close Messenger, then reopen it to connect your radio."
                : "Could not save the stamp. Check storage and retry before connecting.";
        String label = "ready".equals(state) ? "Stamp ready" : "Stamp ready for this session only";
        label += " · Announce writes " + writes + " · TX " + tx + " B · RX " + rx + " B";
        if (pending) return label + "\nWaiting for a local write…";
        if (unconfirmed) return label + "\nNo new write confirmed. Check the connection before retrying.";
        return label + "\nTap for radio details. Confirm receipt with your contact.";
    }

    /** A rough duration for a status line: seconds below two minutes, then whole minutes. */
    static String span(long seconds) {
        return seconds < 120 ? seconds + " s" : seconds / 60 + " min";
    }

    /**
     * Shown while the status says connected but its last link check is not current. The first form
     * covers the moment after waking. The second gives a way out when no new check arrives.
     */
    static String linkWait(boolean tcp, long ageSeconds, boolean overdue) {
        String what = tcp ? "server status" : "local radio check";
        // Coarse on purpose: this text is a live region and must not change every two seconds.
        String last = ageSeconds < 0 ? "This status has no " + what + "."
                : "The last " + what + " was " + (ageSeconds < 60 ? "less than a minute"
                : "about " + ageSeconds / 60 + " min") + " ago.";
        if (!overdue) return "Checking the connection… " + last + " Send and Announce wait for a new one.";
        return "No current " + what + ". " + last + " Send and Announce stay off. Keep Messenger open"
                + (tcp ? " and check the network." : " near the radio.")
                + " If this does not clear, tap Stop" + (tcp ? "" : ", check standby on the board")
                + " and reopen Messenger.";
    }

    /** Shown instead of linkWait while a Wi-Fi session still says connected without its approved connection. */
    static String routeWait(boolean overdue) {
        String gone = WifiRoute.GONE + " Send and Announce stay off. ";
        if (!overdue) return gone + "Messenger is waiting for the radio status.";
        return gone + "The radio has not reported a loss. Tap Stop, check standby on the board "
                + "and reopen Messenger on the RNode’s network.";
    }

    /**
     * What this session's link checks say about the past, or null. A restored or unchecked link was
     * not listening the whole time. This never says whether any message was sent, lost or delivered.
     */
    static String linkHistory(long reconnects, long gapMs) {
        if (reconnects <= 0 && gapMs <= 0) return null;
        String gap = gapMs <= 0 ? "" : "About " + span((gapMs + 500) / 1000) + " without a local radio check"
                + (reconnects > 0 ? ". " : " this session. ");
        if (reconnects <= 0) return gap + "Reception may not have been continuous.";
        return "Link restored " + (reconnects == 1 ? "once" : reconnects + " times") + " this session. " + gap
                + "Reception was not continuous.";
    }

    /** As linkHistory, once the session has ended. Its last recovery is the past and must not read as the present. */
    static String linkHistory(long reconnects, long gapMs, boolean ended) {
        String past = linkHistory(reconnects, gapMs);
        return ended && reconnects > 0 ? "Not connected now. " + past : past;
    }

    /** Every refused mailbox or background call in the Direct build answers with this. */
    static final String DIRECT_ONLY = "Not available in the Direct preview. Nothing was started.";

    /** Which build this is, on the setup screen. Leaving the app ends nothing, and neither build promises reception. */
    static final String BUILD_NOTE = BuildConfig.DIRECT
            ? "Direct preview. Keep Messenger open and Online to receive. Leaving the app does not end the "
                + "radio session. Tap Stop to end it."
            : "RNode Messenger. Direct messages and a manual mailbox. Keep Messenger open and Online to receive. "
                + "Optional background running does not guarantee delivery while Android is idle. Tap Stop to end a session.";

    /** Where automatic retries run. The Direct build has no background option to mention. */
    static final String RETRY_SCOPE = "Retries last up to 2 minutes while Messenger is open."
            + (BuildConfig.DIRECT ? "" : " Background retries require separate permission in the inbox.");

    /** In the editor, before anyone leaves it. Nothing is stored without the choice at Stop. */
    static final String DRAFT_LIFETIME = "Unsent text is held in memory only. It is lost if Messenger closes "
            + "or Android ends it in the background. Stop can store one draft on this phone if you choose.";

    /**
     * What to do and what to type again before Connect or Start radio, for the chosen way to connect.
     * Only the display name and the TCP server fields are remembered. Nothing here grants or stores anything.
     */
    static String setupChecklist(int mode) {
        String remembered = "\n\nOf these fields Messenger remembers only your display name and the TCP server "
                + "address and port. It never remembers the board, the frequency, the authorization tick or a "
                + "Wi-Fi approval. Enter and confirm them each time.";
        if (mode == MessengerHost.TCP) {
            return "1. Use a trusted network that reaches your Reticulum server.\n\n"
                    + "2. Choose Reticulum TCP server. Check the server address and port.\n\n"
                    + "3. Tap Connect and wait for Online.\n\n"
                    + "4. Tap Announce and ask your contact to announce before you send. After a first announce, "
                    + "Local stamp pending can show for several minutes." + remembered;
        }
        boolean wifi = mode == MessengerHost.WIFI;
        // The first stamp is the long wait of a first session. Prepared offline, it costs no radio time.
        return "First time on this phone: enter a display name, choose this radio option and tap Prepare offline. "
                + "Keep Messenger open until Stamp ready and saved, which can take several minutes. Then tap "
                + "Close Messenger and reopen it. No radio is needed for that.\n\n"
                + "1. Attach the antenna. Power the board and check that no other app or computer is using it.\n\n"
                + "2. " + (wifi ? "Join the board’s Wi-Fi network in Android settings."
                    : "Pair the board in Android settings and turn Bluetooth on.") + "\n\n"
                + "3. Choose " + (wifi ? "RNode over Wi-Fi and enter the board’s local IPv4 address."
                    : "Paired RNode over Bluetooth LE, then choose your paired board.") + "\n\n"
                + "4. Enter the permitted frequency in Hz. Match bandwidth, spreading factor, coding rate and "
                + "power to the other radio.\n\n"
                + "5. Tick the antenna and authorization box, then tap Start radio."
                + (wifi ? " The dialog shows this phone’s Wi-Fi address, not a network name. Approve it only "
                    + "while the phone is joined to the board’s network." : "") + "\n\n"
                + "6. Wait for Online. Announce stays off until the stamp is ready. Then tap Announce and ask "
                + "your contact to announce before you send." + remembered;
    }

    /** On setup, after the process ended with a session open. Nothing here knows why it ended. */
    static String closedEarly(boolean radio, boolean draft, boolean sent, boolean starting, boolean stopped,
                              boolean storage) {
        return (starting ? "Messenger was closed after you tapped Start radio."
                : stopped ? "Messenger was closed after you tapped Stop."
                : "Messenger was closed while a session was open. That session is over.")
                + (radio ? " Radio off not confirmed. Check standby on the board before you connect again." : "")
                + (draft ? " Your draft text may be missing. If you tapped Send message, it may have arrived." : "")
                + (sent ? " A message you sent was not yet confirmed when you left. It may have arrived." : "")
                + (storage ? " Message history may not have been saved. Check this phone’s storage before you connect "
                    + "again. Saved messages may be incomplete." : "")
                + " Nothing is resent automatically. Check Saved messages before sending again.";
    }

    /** An earlier session's history is in doubt. Shown in the list of the session after it. */
    static final String EARLIER_HISTORY = "An earlier session may not have saved its messages. This list may be "
            + "incomplete. Check this phone’s storage.";

    /** The same on setup, when Android kept nothing else about that session. */
    static final String EARLIER_NOTICE = "An earlier session may not have saved its messages. Check this phone’s "
            + "storage before you connect again. Saved messages may be incomplete. If that session used a radio, "
            + "check standby on the board. Nothing is resent automatically. Check Saved messages before sending again.";

    /** The status line while a check has failed. rows: that reply's own rows are on screen. marks: their badges. */
    static String statusIssue(String problem, boolean rows, java.util.Collection<String> marks) {
        boolean storage = historyAtRisk(problem);
        if (marks.isEmpty() && !storage) return problem;
        return problem + (storage && !rows ? " New messages may be missing from the inbox." : "")
                + (marks.contains(NOT_SAVED) ? " Messages marked Not saved are only in memory. Read them before closing." : "")
                + (marks.contains(UPDATE_UNSAVED) ? " Messages marked Status update not saved have a different status on disk." : "")
                + (marks.contains(UNSETTLED) ? " Messages marked Save not confirmed may not be saved." : "")
                + (storage && rows ? " Send, Announce and Retry stay off until saving works."
                    : marks.isEmpty() ? "" : " Send, Announce and Retry stay off until a complete status check.");
    }

    /** What the Stop question says about history: the failure on screen and what each badge there stands to lose. */
    static String stopHistory(String problem, boolean risk, java.util.Collection<String> marks) {
        if (historyAtRisk(problem) && !historyUnverified(problem)) {
            String riskText = (marks.contains(NOT_SAVED) ? " Messages marked Not saved may be lost." : "")
                    + (marks.contains(UPDATE_UNSAVED) ? " Updates marked Status update not saved may be lost." : "")
                    + (marks.contains(UNSETTLED) ? " Messages marked Save not confirmed may be lost." : "");
            return " Messenger could not save history. Stop tries once more."
                    + (riskText.isEmpty() ? " Check Saved messages after reopening." : riskText + " Read them first.");
        }
        if (!risk && !historyUnverified(problem)) return "";
        return (historyUnverified(problem) ? " Saved history could not be verified." : " Messenger could not confirm that history was saved.")
                + " New messages may be lost." + (marks.isEmpty() ? "" : " Read messages marked Save not confirmed first.");
    }

    /** The control that leads from an ended radio session back to connection setup, through Stop. */
    static final String RECONNECT = "How to reconnect";

    static String sessionEnded(String reason) {
        return "This radio session has ended. " + reason
                + " Check standby on the board. Tap " + RECONNECT + " for the steps.";
    }

    /** Stop closes this process. The next launch starts in TCP mode with empty radio fields. */
    static String reconnectSteps(boolean wifi) {
        return "1. Choose a Stop option below. Read any warnings, close Messenger and check standby on the board.\n\n"
                + "2. Reopen Messenger. " + (wifi
                    ? "Join the RNode network in Android settings. In Messenger choose RNode over Wi-Fi and enter the board’s local IPv4 address."
                    : "Turn on Bluetooth. In Messenger choose Paired RNode over Bluetooth LE and select your paired board.")
                + "\n\n3. Enter the permitted frequency in Hz, match the radio settings, confirm antenna and authorization, then tap Start radio."
                + (wifi ? " Approve only the RNode network you joined." : "")
                + "\n\n4. Keep Messenger open until Online. This confirms the local radio link only. "
                + (BuildConfig.DIRECT ? "Tap Announce and ask your contact to announce again before you send."
                    + "\n\nNothing is resent automatically. Pending messages may not arrive."
                    : "To retrieve mail, tap Check mailbox and verify the addresses. The sender or node may need to announce again."
                    + "\n\nNo automatic fetch or resend. Pending messages may not arrive.");
    }

    /** Python reports the precise startup stage. Only supply a fallback for bridge failures. */
    static String startFailure(String problem, boolean enteredStartup, boolean reported) {
        if (!enteredStartup) return problem + " No radio settings were sent.";
        if (reported) return problem;
        return problem + " Radio off not confirmed. Check standby on the board.";
    }

    /**
     * True only for the endings with which a failed start proves that it left no radio on. "Already active" also
     * ends with one of them, for a board that was on before. Unknown words count as not confirmed.
     */
    static boolean radioLeftOff(String failure) {
        return !failure.startsWith("Radio already active.") && (failure.endsWith(" No radio settings were sent.")
                || failure.endsWith(" No radio start command was sent.") || failure.endsWith(" Radio standby confirmed."));
    }

    /**
     * True only for the engine's own finding, during a session or at Stop, that history was not saved or could
     * not be verified. Standby says nothing about it. Other failures leave history unknown and make no claim.
     */
    static boolean historyAtRisk(String problem) {
        return problem != null && (problem.startsWith("Stopped with unsaved history.")
                || problem.startsWith("Stopped with unverified history.")
                || problem.startsWith("Cannot save history.") || problem.startsWith("History could not be verified."));
    }

    static boolean historyUnverified(String problem) {
        return problem != null && (problem.startsWith("Stopped with unverified history.")
                || problem.startsWith("History could not be verified."));
    }

    /** A failed radio start may already name the storage fault between the link reason and standby. */
    static String startHistoryProblem(Object history, String problem) {
        if (("unsaved".equals(history) || "unverified".equals(history)) && problem != null
                && problem.contains(" Stopped with " + history + " history. Check storage before restarting.")) return problem;
        return historyProblem(history, problem);
    }

    /** Put the engine's optional history field into the words above. Older engines send only the words. */
    static String historyProblem(Object history, String problem) {
        if (historyAtRisk(problem)) return problem;
        String found = "unsaved".equals(history) ? "Cannot save history. Check free space and profile permissions."
                : "unverified".equals(history) ? "History could not be verified. Check storage and reopen Messenger." : null;
        return found == null ? problem : problem == null ? found : found + " " + problem;
    }

    /** The radio_runtime.Wifi.address rule: a dotted private IPv4 address without leading zeros. */
    static boolean privateIpv4(String host) {
        if (host == null || !host.matches("((0|[1-9][0-9]{0,2})\\.){3}(0|[1-9][0-9]{0,2})")) return false;
        int[] octet = new int[4];
        String[] part = host.split("\\.");
        for (int i = 0; i < 4; i++) if ((octet[i] = Integer.parseInt(part[i])) > 255) return false;
        return octet[0] == 10 || (octet[0] == 172 && octet[1] >= 16 && octet[1] <= 31) || (octet[0] == 192 && octet[1] == 168);
    }

    /** A transport that did not close is one fact, history and radio standby are others. */
    static String cleanupProblem(String problem, boolean failed) {
        // The engine's own sentence for the same failure is enough.
        if (!failed || (problem != null && problem.contains("Shutdown incomplete"))) return problem;
        String note = "Messenger could not confirm that its connection closed cleanly.";
        return problem == null ? note : problem + "\n\n" + note;
    }

    static String stopWarning(boolean radio, boolean standbyConfirmed, String problem) {
        // Two separate facts. A storage warning alone would leave the radio in doubt.
        if (radio && standbyConfirmed && problem != null) return problem + "\n\nRadio standby confirmed.";
        if (!radio || standbyConfirmed) return problem;
        String check = "Radio off not confirmed. Check standby on the board before leaving it.";
        return problem == null ? check : problem + "\n\n" + check;
    }
}
