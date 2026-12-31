package org.seaforged.rnode.messenger;

/** Plain-text rules of the Messenger screens. */
public final class UxTest {
    public static void main(String[] args) {
        Check check = new Check("Ux");
        check.that(Ux.latestOffset(460, 494) == -34, "S20 landscape at 150% text", null);
        check.that(Ux.latestOffset(460, 1600) == -1140, "show the end of a multi-screen card", null);
        check.that(Ux.latestOffset(460, 460) == 0 && Ux.latestOffset(460, 193) == 0,
                "leave fitting cards to ListView", null);
        check.that(Ux.latestVisible(9, 10, 2578, 2728) && !Ux.latestVisible(8, 10, 2578, 2728),
                "only the final card can establish follow mode", null);
        check.that(!Ux.latestVisible(-1, 0, 0, 460) && !Ux.latestVisible(9, 10, -1, 460)
                && !Ux.latestVisible(9, 10, 0, 460), "an absent row or invisible bottom cannot count", null);
        Ux.InboxLayout viewport = new Ux.InboxLayout();
        Ux.InboxLayout saved = new Ux.InboxLayout();
        saved.changed();
        check.that(!Ux.latestVisible(11, 12, 2579, 2435 - 48)
                && saved.correct(true, true) && !saved.canRecord(false),
                "S20 Saved messages 150 percent portrait after rotation needs realignment", null);
        check.that(!saved.correct(!Ux.latestVisible(11, 12, 2387, 2435 - 48), true)
                && saved.canRecord(true), "the last saved status fits after layout", null);
        saved.scrolling(true);
        saved.changed();
        check.that(!saved.correct(true, true) && saved.canRecord(false),
                "never snap a reader back during a deliberate scroll", null);
        viewport.changed();  // Queued becomes unconfirmed.
        viewport.changed();  // The warning above the list expands.
        check.that(viewport.pending() && viewport.correct(!Ux.latestVisible(9, 10, 2578 + 487, 2728), true) && viewport.pending(),
                "S20 loss keeps the previous position until corrected", null);
        check.that(!viewport.correct(false, true) && !viewport.pending(),
                "only the corrected frame counts as visible", null);
        viewport.changed();
        check.that(!viewport.correct(false, false) && !viewport.pending(),
                "no jump if the reader's row and offset already match", null);
        viewport.changed();
        check.that(viewport.correct(true, false) && !viewport.correct(true, false) && !viewport.pending(),
                "an impossible reading position cannot loop", null);
        viewport.changed();
        check.that(viewport.correct(true, true) && !viewport.secondCorrection()
                && viewport.correct(true, true) && viewport.secondCorrection() && viewport.pending(),
                "one more correction if binding the final card did not reveal its delivery line", null);
        check.that(!viewport.correct(false, true) && !viewport.pending() && viewport.canRecord(true),
                "the measured correction settled", null);
        viewport.changed();
        check.that(viewport.correct(true, true) && viewport.correct(true, true) && !viewport.correct(true, true)
                && !viewport.pending() && !viewport.canRecord(false),
                "stop redrawing but do not mistake clipped content for a reader scroll", null);
        check.that(viewport.canRecord(true) && viewport.canRecord(false),
                "a later valid bottom releases the guard", null);
        viewport.changed();
        viewport.correct(true, true);
        viewport.scrolling(true);
        check.that(!viewport.correct(true, true) && viewport.canRecord(false),
                "a reader takes priority over the second correction", null);
        viewport.scrolling(false);
        viewport.changed();
        viewport.scrolling(true);
        check.that(!viewport.pending() && !viewport.correct(true, false), "touch cancels pending jump", null);
        viewport.changed();
        check.that(!viewport.pending(), "a rebind during fling does not take over scrolling", null);
        viewport.scrolling(false);
        viewport.changed();
        check.that(viewport.correct(true, false), "follow again after scroll settles", null);
        check.that(Ux.sameRow("a", "alice", "a", "alice"),
                "a stable card opens its own sender", null);
        check.that(!Ux.sameRow("a", "alice", "b", "alice") && !Ux.sameRow("a", "alice", "a", "bob")
                && !Ux.sameRow("a", "alice", "b", "bob"), "a changed card never redirects a reply", null);
        check.that(!Ux.sameRow("", "alice", "", "alice") && !Ux.sameRow("a", "", "a", "")
                && !Ux.sameRow(null, "alice", null, "alice") && !Ux.sameRow("a", "alice", null, null),
                "incomplete and evicted rows cannot open a reply", null);
        check.that(Ux.cardBlock(true, "unconfirmed", "delivered", true, true) != null
                && Ux.cardBlock(true, "queued", "queued", true, false) != null
                && Ux.cardBlock(true, "unconfirmed", "unconfirmed", false, true) != null
                && Ux.cardBlock(true, "unconfirmed", "unconfirmed", true, false) != null,
                "a changed, queued, draft-blocked or legacy retry cannot open a new editor", null);
        check.that(Ux.cardBlock(true, "unconfirmed", "unconfirmed", true, true) == null
                && Ux.cardBlock(true, "delivered", "delivered", false, false) == null
                && Ux.cardBlock(false, "received", "received", false, false) == null,
                "a retry can proceed to review and ordinary replies remain available", null);
        check.that(!Ux.stampAvailable("working") && !Ux.stampAvailable("failed") &&
                Ux.stampAvailable("ready") && Ux.stampAvailable("unsaved"), "stamp gating", null);
        check.that(Ux.stampWorking("working") && !Ux.stampWorking("ready")
                && !Ux.stampWorking("unsaved") && !Ux.stampWorking("failed"),
                "the preparation screen stays lit only while the stamp is being made", null);
        check.that(!Ux.stampWorking("") && !Ux.stampWorking(null) && !Ux.stampWorking("unknown"),
                "missing and unknown stamp states release the screen", null);
        check.that(Ux.stampStatus("working",10,true,0,0,0,false,false).contains("10 s"), "confirmed progress", null);
        check.that(Ux.stampStatus("",10,true,0,0,0,false,false).contains("unavailable"), "missing progress", null);
        check.that(Ux.stampStatus("ready",10,true,0,0,0,false,false).contains("saved"), "offline ready", null);
        check.that(!Ux.stampStatus("unsaved",10,true,0,0,0,false,false).contains("ready"), "failed save", null);
        check.that(Ux.STAMP_SILENT.equals("No stamp update for over 30 seconds. The stamp may still be in progress. "
                + "If this stays, close Messenger and prepare again."), "a silent preparation says so and how to start over",
                Ux.STAMP_SILENT);
        check.that(Ux.stampStatus("ready",10,false,0,50,0,false,true).contains("No new write"),
                "other local traffic does not establish announcement", null);
        String hex = "0123456789abcdef0123456789abcdef";
        check.that(hex.equals(Ux.address(hex)), "plain address", Ux.address(hex));
        check.that(hex.equals(Ux.address(hex.toUpperCase())), "upper case is accepted", Ux.address(hex.toUpperCase()));
        check.that(hex.equals(Ux.address("<" + hex + ">")), "the <hex> form RNS prints is accepted", Ux.address("<" + hex + ">"));
        check.that(hex.equals(Ux.address("  01234567 89abcdef\n0123456789abcdef ")), "spaces and a line break from a paste", null);
        check.that(hex.equals(Ux.address(" " + hex.substring(0, 16) + "​" + hex.substring(16) + "﻿")),
                "no-break and zero-width spaces from a paste", null);
        for (String bad : new String[]{null, "", hex.substring(1), hex + "0", "<" + hex, hex + ">", "<<" + hex + ">>",
                "0123456789abcdef0123456789abcdeg", "lxmf:" + hex, "<" + hex.substring(2) + ">"}) {
            check.that(Ux.address(bad) == null, "rejects " + (bad == null ? "null" : "'" + bad + "'"), Ux.address(bad));
        }
        String[] states = {"queued", "delivered", "failed", "unconfirmed", "received", "anything"};
        for (String s : states) {
            String label = Ux.delivery(s);
            boolean acknowledged = label.equals("LXMF acknowledged · inbox unconfirmed");
            check.that(acknowledged == s.equals("delivered") && !label.equalsIgnoreCase("delivered"),
                    "protocol proof never claims inbox delivery: " + s, label);
        }
        check.that(!Ux.delivery("queued").equals(Ux.delivery("delivered")), "pending and confirmed differ", Ux.delivery("queued"));
        check.that(Ux.delivery("anything").equals("Status unknown"), "unknown state is not guessed", Ux.delivery("anything"));
        String disk = "Stopped with unsaved history.";
        check.that(Ux.stopWarning(false,false,null) == null, "TCP stop is quiet on success", null);
        check.that(disk.equals(Ux.stopWarning(false,false,disk)), "TCP storage error is shown", null);
        check.that(Ux.stopWarning(true,true,null) == null, "confirmed radio standby", null);
        check.that(Ux.stopWarning(true,true,disk).equals(disk + "\n\nRadio standby confirmed."),
                "a storage error after confirmed standby names both", Ux.stopWarning(true,true,disk));
        String cannot = "Cannot save history. Check free space and profile permissions.";
        String unverified = "History could not be verified. Check storage and reopen Messenger.";
        java.util.List<String> none = java.util.Collections.emptyList();
        check.that(Ux.stopHistory(cannot, true, none).contains("could not save") && !Ux.stopHistory(cannot, true, none).contains("marked")
                        && Ux.stopHistory(unverified, true, none).contains("verified")
                        && Ux.stopHistory("Radio link lost.", true, none).contains("could not confirm")
                        && Ux.stopHistory(null, false, none).isEmpty() && Ux.stopHistory("Radio link lost.", false, none).isEmpty(),
                "the Stop question names a failed save, and points to marks only when there are some", null);
        for (String badge : new String[]{Ux.NOT_SAVED, Ux.UPDATE_UNSAVED, Ux.UNSETTLED}) {
            java.util.List<String> one = java.util.Collections.singletonList(badge);
            String line = Ux.statusIssue(cannot, true, one), stop = Ux.stopHistory(cannot, true, one);
            check.that(line.startsWith(cannot) && line.contains("marked " + badge) && stop.contains("marked " + badge)
                            && line.split("marked ").length == 2 && stop.split("marked ").length == 2
                            && Ux.rowStatus("delivered", badge).equals(Ux.delivery("delivered") + "\n" + badge),
                    "one badge, the same words on the card, in the line and at Stop: " + badge, line + stop);
        }
        check.that(Ux.rowStatus("queued", null).equals(Ux.delivery("queued")), "no badge, no second line", null);
        check.that(Ux.lowScreen(726, 336) && !Ux.lowScreen(360, 728) && !Ux.lowScreen(360, 300) && !Ux.lowScreen(1200, 800),
                "only a wide, low window puts the warning beside the buttons", null);
        String warning = Ux.stopWarning(true,false,disk);
        check.that(warning.contains(disk) && warning.contains("standby"), "both errors are shown", warning);
        for (String known : new String[]{disk + " Check storage before restarting.",
                "Stopped with unverified history. Check storage before restarting.",
                "Cannot save history. Check free space and profile permissions.",
                "History could not be verified. Check storage and reopen Messenger."})
            check.that(Ux.historyAtRisk(known), "history failure: " + known, null);
        for (String other : new String[]{null, "", "Shutdown incomplete. Check message history after reopening.",
                "Radio off not confirmed. Check standby on the board.", "Could not read Messenger status. Check storage."})
            check.that(!Ux.historyAtRisk(other), "no history claim from: " + other, null);
        check.that(Ux.address(hex + " ".repeat(226)) == null, "oversized paste rejected intact", null);

        // Engine counts of incoming messages held until the sender is verified. Absent (0) or negative: no note.
        check.that(Ux.verification(0, 0) == null && Ux.verification(-1, -3) == null, "no note without counts", Ux.verification(-1, -3));
        String held = Ux.verification(1, 0), lost = Ux.verification(0, 3), both = Ux.verification(2, 1);
        check.that(held != null && held.startsWith("1 incoming message is hidden"), "one held message", held);
        check.that(lost != null && lost.startsWith("3 unverified messages were discarded") && !lost.contains("hidden"), "discarded count", lost);
        check.that(both != null && both.startsWith("2 incoming messages are hidden") && both.contains("1 unverified message was discarded"),
                "held and discarded together", both);
        for (String note : new String[]{held, lost, both}) {
            check.that(note != null && note.endsWith("Ask new contacts to tap Announce.")
                    && !note.matches("(?is).*\\b(delivered|acknowledged|received|read)\\b.*"), "note claims no delivery and asks for Announce", note);
        }

        // A failed radio start warns about standby only when the radio may have received commands.
        String gate = "This RNode is not paired. Pair it in Android settings, then choose it again.";
        String early = Ux.startFailure(gate, false, false);
        check.that(early.startsWith(gate) && early.endsWith("No radio settings were sent.") && !early.contains("standby"),
                "failure before the radio was reached has no standby warning", early);
        String late = Ux.startFailure("Messenger could not confirm startup.", true, false);
        check.that(late.contains("Radio off not confirmed") && late.contains("standby") && !late.contains("retry"),
                "lost startup reply warns without recommending a retry", late);
        for (String engine : new String[]{"Radio off not confirmed. Check standby on the board.",
                "Radio standby confirmed.", "No radio settings were sent."}) {
            check.that(engine.equals(Ux.startFailure(engine, true, true)), "preserve the reported radio state", engine);
        }

        // The Wi-Fi radio address rule of radio_runtime.Wifi.address, checked before the engine is called.
        for (String ip : new String[]{"10.0.0.1", "172.16.0.1", "172.31.255.254", "192.168.0.2", "10.255.255.255"}) {
            check.that(Ux.privateIpv4(ip), "private IPv4 accepted: " + ip, null);
        }
        for (String ip : new String[]{null, "", "172.15.0.1", "172.32.0.1", "192.169.0.1", "203.0.113.5", "010.0.0.1", "10.0.0.256",
                "10.0.0", "10.0.0.1.5", " 10.0.0.1", "10.0.0.1:7633", "rnode.local", "１0.0.0.1", "10.0.0.1\n"}) {
            check.that(!Ux.privateIpv4(ip), "rejected as an RNode Wi-Fi address: " + ip, null);
        }

        // Verification can insert a held message before an already visible newer row.
        Ux.Incoming incoming = new Ux.Incoming();
        incoming.update(java.util.Arrays.asList("old", "last"));
        check.that(incoming.count() == 0 && incoming.first() == null, "existing history starts read", null);
        incoming.update(java.util.Arrays.asList("old", "last", "tail"));
        incoming.update(java.util.Arrays.asList("old", "delayed", "last", "tail"));
        check.that(incoming.count() == 2 && "delayed".equals(incoming.first()),
                "jump targets first unseen row in history order, even after delayed verification", null);
        incoming.displayed("last");
        incoming.displayed("tail");
        incoming.update(java.util.Arrays.asList("old", "delayed", "last", "tail"));
        check.that(incoming.count() == 1 && "delayed".equals(incoming.first()),
                "showing the bottom or polling again cannot clear an older unseen row", null);
        incoming.update(java.util.Arrays.asList("last", "tail", "new"));
        check.that(incoming.count() == 1 && "new".equals(incoming.first()),
                "eviction removes only unread IDs missing from history", null);
        incoming.displayed("new");
        incoming.update(java.util.Arrays.asList("last", "tail", "new"));
        check.that(incoming.count() == 0, "displayed messages stay read across polls", null);
        Ux.Incoming empty = new Ux.Incoming();
        empty.update(java.util.Collections.emptyList());
        empty.update(java.util.Collections.singletonList("first"));
        check.that(empty.count() == 1, "first arrival after an empty inbox is new", null);

        // Recent senders come from verified incoming history rows, oldest first. Offer each full address once, newest first.
        String other = "fedcba9876543210fedcba9876543210", third = "00112233445566778899aabbccddeeff";
        Ux.DraftRecipient retry = new Ux.DraftRecipient();
        retry.observe(hex, "draft");
        check.that(retry.sendPrompt(hex) == null && retry.sendPrompt(other).contains(Ux.grouped(hex))
                && !retry.sendPrompt(other).contains("duplicate"), "ordinary recipient confirmation", null);
        retry.lostSendReply();
        String prompt = retry.sendPrompt(hex);
        check.that(prompt != null && prompt.contains("duplicate") && prompt.contains(Ux.grouped(hex)),
                "missing response requires explicit retry for the same address", prompt);
        retry.observe(null, "");
        retry.observe(hex, "draft");
        check.that(prompt.equals(retry.sendPrompt(hex)), "resume, edit and cancel keep the retry warning", null);
        String redirect = retry.sendPrompt(other);
        check.that(redirect.contains("duplicate") && redirect.contains(Ux.grouped(hex))
                && redirect.contains(Ux.grouped(other)), "retargeting shows both addresses and the lost response", redirect);
        retry.approve(other);
        check.that(retry.sendPrompt(other).contains("duplicate") && !redirect.equals(retry.sendPrompt(other)),
                "picker consent is separate from retry consent", null);
        retry.clear();
        retry.observe(other, "fresh");
        check.that(retry.sendPrompt(other) == null, "accepted send or discard clears the retry warning", null);

        // The same text to the same address while the list shows no receipt for it.
        Ux.DraftRecipient repeat = new Ux.DraftRecipient();
        for (String state : new String[]{"queued", "unconfirmed", "failed"}) {
            String again = repeat.sendPrompt(hex, state);
            check.that(again != null && again.contains(Ux.delivery(state)) && again.contains("may have arrived")
                            && again.contains("Ask your contact") && again.contains("duplicate")
                            && again.endsWith("Send it again to\n" + Ux.grouped(hex) + "?")
                            && !again.matches("(?is).*(automatic|resend for you|will retry).*"),
                    "a repeat of an unconfirmed text names its state, the risk and the full address", again);
        }
        check.that(repeat.sendPrompt(hex, null) == null, "a text with no unconfirmed copy is sent without a question", null);
        repeat.observe(other, "same");
        String redirected = repeat.sendPrompt(hex, "unconfirmed");
        check.that(redirected.contains("Delivery unconfirmed") && redirected.contains("duplicate")
                        && redirected.contains(Ux.grouped(other)) && redirected.endsWith(Ux.grouped(hex) + "?"),
                "changing the address does not hide a repeat warning", redirected);
        repeat.lostSendReply();
        String combined = repeat.sendPrompt(hex, "queued");
        check.that(combined.contains("could not confirm") && combined.contains(Ux.delivery("queued"))
                        && combined.contains(Ux.grouped(other)) && combined.endsWith(Ux.grouped(hex) + "?")
                        && combined.indexOf("duplicate") == combined.lastIndexOf("duplicate") && combined.contains("duplicate"),
                "the missing reply, repeat and changed address share one review", combined);

        Ux.DraftRecipient target = new Ux.DraftRecipient();
        target.observe(hex, "");
        target.observe(null, "draft");
        check.that(target.original() == null, "no destination before valid address plus draft", null);
        target.observe(Ux.address(Ux.grouped(hex.toUpperCase(java.util.Locale.ROOT))), "draft");
        target.observe(null, "draft"); // clear, paste, or a partial overwrite
        check.that(target.confirmPicker("", "draft", other), "clear then pick still asks", null);
        target.observe(other, "draft");
        target.observe(other, "draft"); // same callback after rotation or resuming from Inbox
        check.that(hex.equals(target.original()) && target.changed(other) && !target.changed(hex),
                "pasted replacement cannot silently readdress a draft", null);
        check.that(target.changed(other) && target.confirmPicker(other, "draft", other),
                "cancel keeps the original even if the new address is still displayed", null);
        target.approve(other);
        check.that(!target.changed(other) && !target.confirmPicker(other, "draft", other)
                && target.changed(hex), "approved recipient needs no second confirmation", null);
        target.observe(null, "");
        target.observe(hex, "draft");
        check.that(target.changed(hex), "an intermediate empty edit does not unbind a draft", null);
        target.clear();
        target.observe(third, "new draft");
        check.that(third.equals(target.original()) && !target.changed(third),
                "new draft after discard or send gets a fresh destination", null);
        check.that(Ux.confirmRecipientChange(hex, "private draft", other),
                "retargeting an addressed draft requires confirmation", null);
        check.that(Ux.confirmRecipientChange("unfinished", "private draft", other),
                "a partially typed recipient is protected too", null);
        check.that(!Ux.confirmRecipientChange(Ux.grouped(hex), "private draft", hex),
                "equivalent grouped recipient needs no confirmation", null);
        check.that(!Ux.confirmRecipientChange("", "draft", other) && !Ux.confirmRecipientChange(hex, "", other),
                "first address or empty message needs no confirmation", null);
        java.util.List<String> peers = java.util.Arrays.asList(hex, other, hex, third, other);
        String picks = java.util.Arrays.toString(Ux.recentSenders(peers, 8));
        check.that(picks.equals("[4, 3, 2]"), "newest row of each sender, newest first", picks);
        picks = java.util.Arrays.toString(Ux.recentSenders(peers, 2));
        check.that(picks.equals("[4, 3]"), "the list is capped", picks);
        check.that(Ux.recentSenders(peers, 0).length == 0 && Ux.recentSenders(java.util.Collections.emptyList(), 8).length == 0,
                "no senders, no choices", null);
        String near = hex.substring(0, 31) + "0";
        picks = java.util.Arrays.toString(Ux.recentSenders(java.util.Arrays.asList(hex, near), 8));
        check.that(picks.equals("[1, 0]"), "addresses differing only in the last digit stay separate", picks);
        java.util.List<String> odd = java.util.Arrays.asList(hex, null, "", hex.toUpperCase(), "<" + other + ">",
                other.substring(1), third + " ", other);
        picks = java.util.Arrays.toString(Ux.recentSenders(odd, 8));
        check.that(picks.equals("[7, 0]"), "only exact stored addresses are offered", picks);

        // The destination shown for review before Send: the full address in groups of four, still accepted as input.
        String shown = Ux.grouped(hex);
        check.that(shown.equals("0123 4567 89ab cdef 0123 4567 89ab cdef"), "full address in groups", shown);
        check.that(hex.equals(Ux.address(shown)), "a copied review line is the same address", Ux.address(shown));
        check.that(Ux.newMessages(1).equals("1 new message") && Ux.newMessages(3).equals("3 new messages"),
                "new message count", Ux.newMessages(3));
        check.done();
    }
}
