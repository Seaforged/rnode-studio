package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.PEER;
import static org.seaforged.rnode.messenger.MessengerHostTest.count;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.MessengerHostTest.session;
import static org.seaforged.rnode.messenger.MessengerHostTest.settle;
import static org.seaforged.rnode.messenger.MessengerHostTest.status;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ENDED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.FAILED;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ONLINE;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.RETRYING;

import android.os.Handler;
import android.os.SystemClock;
import com.chaquo.python.Python;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.TimeUnit;

/**
 * Keep draft and stop, then one manual Resume or Discard, through the real MessengerHost and
 * DraftKeeper against a scripted engine. A scratch folder stands in for the app's no-backup area and
 * a second MessengerHost for the process started after Stop.
 *
 * Every lifecycle here is simulated. No AlertDialog exists on the host: a DraftKeeper.Shown is what
 * MainActivity holds for one open dialog, and Lifecycle makes the calls onPause and onResume make.
 * "Rotation" is a pause followed by a resume with a new listener. That the Activity really closes
 * its dialogs, and how they look, needs a device. Synthetic addresses and text only.
 */
public final class DraftKeeperTest {
    static final String[] NAMES = {"TCP", "Wi-Fi", "Bluetooth"};
    static final int[] MODES = {MessengerHost.BLE, MessengerHost.WIFI, MessengerHost.TCP};
    static final String OWN = "fedcba9876543210fedcba9876543210", STRANGER = "00112233445566778899aabbccddeeff",
            NEXT = "aaaabbbbccccddddeeeeffff00001111";
    // Edge spaces, a tab, a NUL, accents, CJK, an emoji and an unpaired surrogate. All must come back.
    static final String TEXT = "  Synthetic draft \u00e9\u4e2d\ud83d\udce1\n\tline two\u0000 lone \ud83d end  ";
    // The address field after the user began to change it. Not a valid address.
    static final String PARTIAL = " 0123 4567 89ab cdef 0123";
    static final String SHUTDOWN = "{\"ok\":true,\"standby_confirmed\":true}";
    static final int NONE = DraftKeeper.NONE, LOCKED = DraftKeeper.LOCKED, READY = DraftKeeper.READY,
            OTHER = DraftKeeper.OTHER, DAMAGED = DraftKeeper.DAMAGED;

    static File folder() throws IOException { return Files.createTempDirectory("kept-draft-check").toFile(); }

    static void wipe(File folder) {
        File[] inside = folder.listFiles();
        if (inside != null) for (File each : inside) wipe(each);
        folder.delete();
    }

    static List<String> stored(File folder) {
        String[] names = folder.list();
        if (names == null) return List.of();
        Arrays.sort(names);
        return List.of(names);
    }

    static byte[] record(File folder) throws IOException {
        return Files.readAllBytes(new File(folder, "kept-draft").toPath());
    }

    /**
     * A stand-in for one Activity instance. Always a new object: a lambda without captures is one
     * shared object per place in the source, and two Activities must never look like the same owner.
     */
    static MessengerHost.Listener activity() {
        return new MessengerHost.Listener() {
            @Override public void changed(String action) { }
        };
    }

    /** A connected session with nothing typed and the inbox on screen, as after starting the app and connecting. */
    static MessengerHost open(int mode) throws InterruptedException {
        MessengerHost host = LinkStatusTest.online(mode, false);
        // Each process has an Activity of its own. The suites this borrows from share one listener.
        host.listener = activity();
        clear(host);
        Python.calls.clear();
        return host;
    }

    /** The app just started: the setup screen, no session. */
    static MessengerHost setup() {
        MessengerHost host = new MessengerHost();
        Lifecycle.resume(host, activity());
        return host;
    }

    static void clear(MessengerHost host) {
        host.composing = false;
        host.draft = host.recipient = "";
        host.draftRecipient.clear();
    }

    /** Type a draft to PEER, then begin to change the address. */
    static void write(MessengerHost host, String text) {
        host.composing = true;
        host.recipient = PEER;
        host.draft = text;
        host.draftRecipient.observe(Ux.address(host.recipient), host.draft);
        host.recipient = PARTIAL;
    }

    static boolean typed(MessengerHost host, String text) {
        return text.equals(host.draft) && PARTIAL.equals(host.recipient) && PEER.equals(host.draftRecipient.original());
    }

    static boolean empty(MessengerHost host) {
        return host.draft.isEmpty() && host.recipient.isEmpty() && host.draftRecipient.original() == null
                && !host.draftRecipient.sendUnknown();
    }

    /** Open the Kept draft dialog, as the Activity now on screen does. */
    static DraftKeeper.Shown ask(DraftKeeper keeper, MessengerHost host) { return keeper.offer(host, host.listener); }

    /**
     * Put a state on screen that the host no longer accepts from a status: another or a malformed own
     * address. Fault injection, to hold DraftKeeper to its own identity rule whatever the host does.
     */
    static void force(MessengerHost host, String reply) {
        host.state = new org.json.JSONObject(reply.replace("\"@now\"", String.valueOf(android.os.SystemClock.elapsedRealtime())));
    }

    static int kind(DraftKeeper keeper, MessengerHost host) { return ask(keeper, host).kind; }

    /** Open the Kept draft dialog and tap Resume at once. */
    static String resume(DraftKeeper keeper, MessengerHost host) { return keeper.resume(host, ask(keeper, host)); }

    /** Open the Stop dialog and tap Keep draft and stop at once. Stop itself is a separate call. */
    static String keep(DraftKeeper keeper, MessengerHost host) {
        return keeper.keep(host, keeper.consent(host, host.listener));
    }

    /** A simulated rotation: the Activity pauses and a new one takes the screen. */
    static void rotate(MessengerHost host) {
        Lifecycle.pause(host, host.listener);
        Lifecycle.resume(host, activity());
    }

    /** Stop, as either Stop button does once its dialog is confirmed. The Activity then exits the process. */
    static void stop(MessengerHost host) throws InterruptedException {
        replies.put("shutdown", SHUTDOWN);
        host.stop();
        settle();
    }

    static long engineActions() {
        return count("radio_runtime.send") + count("messenger.send") + count("radio_runtime.announce")
                + count("messenger.announce");
    }

    /** Keep TEXT in this folder from a session of its own, stopped afterwards. */
    static void keepOne(File folder, String text) throws InterruptedException {
        MessengerHost host = open(MessengerHost.TCP);
        write(host, text);
        String why = keep(new DraftKeeper(folder), host);
        if (why != null) throw new AssertionError(why);
        stop(host);
    }

    /** A record written field by field, with a correct checksum whatever the fields hold. */
    static byte[] craft(String identity, String recipient, int pinned, String original, int unknown, String text,
                        byte[] extra) throws Exception {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        DataOutputStream out = new DataOutputStream(bytes);
        out.writeInt(0x524e4431);
        out.writeUTF(identity);
        out.writeUTF(recipient);
        out.writeByte(pinned);
        out.writeUTF(original);
        out.writeByte(unknown);
        out.writeUTF(text);
        out.write(extra);
        out.write(MessageDigest.getInstance("SHA-256").digest(bytes.toByteArray()));
        return bytes.toByteArray();
    }

    static void transports(Check check) throws Exception {
        for (int mode : MODES) {
            String name = NAMES[mode] + ": ", ended = mode == MessengerHost.TCP ? status(false, "") : ENDED;
            File folder = folder();

            // The default. The Stop dialog is opened with Keep on offer and cancelled, then Stop discards.
            MessengerHost host = open(mode);
            write(host, TEXT);
            poll(host, ended);
            DraftKeeper keeper = new DraftKeeper(folder);
            boolean offered = keeper.keepIssue(host) == null && keeper.consent(host, host.listener) != null;
            boolean cancelled = stored(folder).isEmpty() && typed(host, TEXT) && !host.stopping && !host.busy;
            stop(host);
            MessengerHost next = open(mode);
            check.that(offered && cancelled && stored(folder).isEmpty() && kind(keeper, next) == NONE
                            && resume(keeper, next) != null && empty(next),
                    name + "after the link ended, Keep is on offer. Cancel stores nothing, and Stop without the Keep tap "
                            + "leaves no draft on the phone or in the next session", stored(folder));
            stop(next);

            // Keep draft and stop, after the link ended for good. The screen rotates while the dialog is open.
            host = open(mode);
            write(host, TEXT);
            poll(host, ended);
            Python.calls.clear();
            DraftKeeper.Shown before = new DraftKeeper(folder).consent(host, host.listener);
            rotate(host);
            // The recreated Activity makes a new keeper. A tap left over from the old dialog stores nothing.
            DraftKeeper recreated = new DraftKeeper(folder);
            String stale = recreated.keep(host, before);
            boolean refused = DraftKeeper.CHANGED.equals(stale) && stored(folder).isEmpty();
            String kept = keep(recreated, host);
            check.that(refused && kept == null && stored(folder).equals(List.of("kept-draft")) && typed(host, TEXT)
                            && Python.calls.isEmpty() && !host.stopping && !host.busy,
                    name + "Keep draft and stop stores one record after a terminal disconnect, from the dialog of the "
                            + "Activity on screen and not from one opened before a simulated rotation, without an engine call",
                    stale + " / " + kept + " " + stored(folder) + " " + Python.calls);
            stop(host);
            check.that(host.state == null && Python.calls.stream().filter(c -> c.endsWith(".shutdown")).count() == 1
                            && engineActions() == 0 && stored(folder).equals(List.of("kept-draft")),
                    name + "Stop then shuts down once and the record survives it", Python.calls);

            // The next process, before any session exists.
            MessengerHost fresh = setup();
            DraftKeeper.Shown early = ask(keeper, fresh);
            check.that(keeper.stored() && early.kind == LOCKED && keeper.resume(fresh, early) != null && empty(fresh)
                            && !Ux.keptDraft(early.kind, early.why).contains("Resume puts"),
                    name + "before a session the record is only reported as present: no Resume and no text", early.why);

            // Connected again with the same identity. Nothing happens until Resume is tapped.
            next = open(mode);
            poll(next, ONLINE);
            rotate(next);
            keeper = new DraftKeeper(folder);
            DraftKeeper.Shown dialog = ask(keeper, next);
            boolean waiting = dialog.kind == READY && empty(next) && !next.composing && engineActions() == 0;
            String resumed = keeper.resume(next, dialog);
            check.that(waiting && resumed == null && typed(next, TEXT) && !next.draftRecipient.sendUnknown()
                            && stored(folder).isEmpty() && engineActions() == 0 && !next.busy,
                    name + "after reconnecting with the same identity, Resume returns the exact text, the half-edited address "
                            + "and the original recipient, removes the record and sends nothing", resumed + " " + stored(folder));
            check.that(kind(keeper, next) == NONE && resume(keeper, next) != null && typed(next, TEXT),
                    name + "Resume works once", null);

            // The user finishes the new address. The draft was written to PEER, so Send must ask first.
            next.composing = true;
            next.recipient = NEXT;
            String prompt = next.draftRecipient.sendPrompt(Ux.address(next.recipient));
            poll(next, ONLINE);
            check.that(prompt != null && prompt.contains(Ux.grouped(PEER)) && prompt.contains(Ux.grouped(NEXT))
                            && engineActions() == 0,
                    name + "the resumed draft still asks before going to a changed recipient, and status polls send nothing",
                    prompt);
            replies.put("send", ONLINE);
            Python.calls.clear();
            String tap = next.send(NEXT, next.draft);
            settle();
            check.that(tap == null && engineActions() == 1 && Python.calls.stream().anyMatch(c -> c.endsWith(".send " + NEXT + " " + TEXT))
                            && empty(next) && !keeper.stored(),
                    name + "a deliberate Send later submits it once, exactly, and leaves nothing kept", Python.calls);
            stop(next);
            next = open(mode);
            check.that(kind(keeper, next) == NONE && empty(next), name + "the session after that is offered nothing", null);
            stop(next);
            wipe(folder);
        }
    }

    /** What can change between opening the Kept draft dialog and tapping Resume. All simulated. */
    static void connection(Check check) throws Exception {
        File folder = folder();
        keepOne(folder, TEXT);
        byte[] good = record(folder);
        DraftKeeper keeper = new DraftKeeper(folder);

        // A TCP session reports its address from startup, before any server answers.
        MessengerHost starting = session(MessengerHost.TCP, status(false, ""));
        clear(starting);
        DraftKeeper.Shown early = ask(keeper, starting);
        String refused = keeper.resume(starting, early);
        String text = Ux.keptDraft(early.kind, early.why);
        boolean locked = OWN.equals(starting.state.optString("address")) && early.kind == LOCKED
                && "The Reticulum server is not connected.".equals(early.why) && text.contains(early.why)
                && !text.contains("Resume puts") && refused != null && empty(starting) && Arrays.equals(good, record(folder));
        poll(starting, ONLINE);
        check.that(locked && kind(keeper, starting) == READY,
                "TCP startup with connected=false: the session already has its address, yet the kept draft stays locked "
                        + "and unread until the server is connected", early.why + " / " + refused);
        stop(starting);

        long clock = SystemClock.offset;
        try {
            for (int mode : MODES) {
                String name = NAMES[mode] + ": ", online = ONLINE;
                MessengerHost host = open(mode);
                poll(host, ONLINE);
                DraftKeeper.Shown dialog = ask(keeper, host);
                boolean ready = dialog.kind == READY && keeper.current(host, dialog);

                poll(host, FAILED);
                String unknown = keeper.resume(host, dialog);
                boolean failed = unknown != null && unknown.startsWith("Connection status is unknown.")
                        && !keeper.current(host, dialog) && kind(keeper, host) == LOCKED && empty(host);
                poll(host, ONLINE);
                check.that(ready && failed && Arrays.equals(good, record(folder)),
                        name + "a status failure after the dialog opened: Resume loads nothing and the dialog is no longer current",
                        unknown);

                if (mode != MessengerHost.TCP) {
                    dialog = ask(keeper, host);
                    poll(host, RETRYING);
                    String retrying = keeper.resume(host, dialog);
                    check.that(dialog.kind == READY && retrying != null && retrying.startsWith("The radio is reconnecting.")
                                    && !keeper.current(host, dialog) && empty(host) && Arrays.equals(good, record(folder)),
                            name + "the radio starts reconnecting after the dialog opened: Resume loads nothing", retrying);
                    // The engine restarted the radio. A dialog from before belongs to the earlier link.
                    online = ONLINE.replace("\"reconnects\":0", "\"reconnects\":1");
                    poll(host, online);
                    String restarted = keeper.resume(host, dialog);
                    check.that(DraftKeeper.CHANGED.equals(restarted) && !keeper.current(host, dialog) && empty(host)
                                    && kind(keeper, host) == READY && Arrays.equals(good, record(folder)),
                            name + "the radio session restarted after the dialog opened: that dialog resumes nothing, a new one may",
                            restarted);
                }

                // A status reply answered before a sleep and delivered after it. A late callback proves no link.
                dialog = ask(keeper, host);
                replies.put("status", online);
                host.poll();
                Runnable late = Handler.posted.poll(10, TimeUnit.SECONDS);
                SystemClock.offset += 130000;
                late.run();
                String slept = keeper.resume(host, dialog);
                check.that(dialog.kind == READY && slept != null && slept.startsWith(MessengerHost.UNCHECKED)
                                && !keeper.current(host, dialog) && kind(keeper, host) == LOCKED && empty(host)
                                && Arrays.equals(good, record(folder)),
                        name + "a status callback delivered after 130 s of sleep: Resume waits for a current connection check",
                        slept);
                poll(host, online);

                dialog = ask(keeper, host);
                poll(host, mode == MessengerHost.TCP ? status(false, "") : ENDED);
                String lost = keeper.resume(host, dialog);
                boolean dropped = dialog.kind == READY && lost != null && !keeper.current(host, dialog)
                        && kind(keeper, host) == LOCKED && empty(host) && Arrays.equals(good, record(folder));
                // The lost link does not stop the user from keeping what they type now, if nothing is stored yet.
                write(host, "Typed after the link ended");
                String second = keep(keeper, host);
                check.that(dropped && second != null && second.contains("never replaced") && Arrays.equals(good, record(folder)),
                        name + "the link ends after the dialog opened: Resume loads nothing, and the stored draft is not replaced",
                        lost + " / " + second);
                stop(host);
                SystemClock.offset = clock;
            }
        } finally {
            SystemClock.offset = clock;
        }
        wipe(folder);
    }

    /** Dialogs that outlive what they described. All simulated: see the class comment. */
    static void dialogs(Check check) throws Exception {
        File folder = folder();
        keepOne(folder, TEXT);
        byte[] good = record(folder);
        DraftKeeper keeper = new DraftKeeper(folder);

        MessengerHost host = open(MessengerHost.TCP);
        DraftKeeper.Shown dialog = ask(keeper, host);
        MessengerHost.Listener first = host.listener;
        Lifecycle.pause(host, first);
        String paused = keeper.resume(host, dialog), removed = keeper.discard(host, dialog);
        boolean away = dialog.kind == READY && paused != null && paused.startsWith("Messenger is not on screen.")
                && DraftKeeper.CHANGED.equals(removed) && !keeper.current(host, dialog)
                && keeper.offer(host, first).kind == LOCKED && empty(host) && Arrays.equals(good, record(folder));
        check.that(away, "a paused Activity (simulated): Resume and Discard from its dialog do nothing, and nothing is read for it",
                paused + " / " + removed);
        Lifecycle.resume(host, activity());
        String old = keeper.resume(host, dialog), gone = keeper.discard(host, dialog);
        boolean ignored = old != null && DraftKeeper.CHANGED.equals(gone) && !keeper.current(host, dialog) && empty(host)
                && Arrays.equals(good, record(folder));
        DraftKeeper.Shown again = ask(keeper, host);
        String resumed = keeper.resume(host, again);
        check.that(ignored && again.kind == READY && resumed == null && typed(host, TEXT) && stored(folder).isEmpty(),
                "a recreated Activity (simulated rotation): a tap left from the old dialog does nothing, a new dialog resumes",
                old + " / " + gone + " / " + resumed);
        // The same dialog tapped a second time, with the editor emptied in between.
        clear(host);
        String twice = keeper.resume(host, again);
        check.that(DraftKeeper.CHANGED.equals(twice) && empty(host), "a second tap in the dialog that resumed loads nothing", twice);
        stop(host);

        // The stored record is replaced while the dialog is open.
        keepOne(folder, TEXT);
        host = open(MessengerHost.TCP);
        dialog = ask(keeper, host);
        byte[] replaced = craft(OWN, PEER, 1, PEER, 0, "A different synthetic text", new byte[0]);
        Files.write(new File(folder, "kept-draft").toPath(), replaced);
        String swapped = keeper.resume(host, dialog);
        boolean kept = DraftKeeper.CHANGED.equals(swapped) && !keeper.current(host, dialog) && empty(host)
                && Arrays.equals(replaced, record(folder));
        Files.write(new File(folder, "kept-draft").toPath(), craft(STRANGER, PARTIAL, 1, PEER, 0, TEXT, new byte[0]));
        String foreign = keeper.resume(host, dialog);
        check.that(kept && DraftKeeper.CHANGED.equals(foreign) && empty(host) && kind(keeper, host) == OTHER,
                "the stored record changes after the dialog opened: Resume loads neither the new contents nor a record "
                        + "for another identity", swapped + " / " + foreign);
        Files.write(new File(folder, "kept-draft").toPath(), good);

        // The state on screen names another identity while the dialog is open.
        dialog = ask(keeper, host);
        force(host, ONLINE.replace(OWN, STRANGER));
        String other = keeper.resume(host, dialog);
        String shown = Ux.keptDraft(kind(keeper, host), null);
        check.that(dialog.kind == READY && DraftKeeper.CHANGED.equals(other) && !keeper.current(host, dialog) && empty(host)
                        && kind(keeper, host) == OTHER && shown.contains("different Messenger identity")
                        && Arrays.equals(good, record(folder)),
                "a substituted identity after the dialog opened (set directly): Resume loads nothing and a new dialog shows no content", other);
        force(host, ONLINE);
        poll(host, ONLINE);
        // Through a status the host refuses the change itself, and the kept draft is locked with the status unknown.
        dialog = ask(keeper, host);
        poll(host, ONLINE.replace(OWN, STRANGER));
        String refused = keeper.resume(host, dialog);
        DraftKeeper.Shown locked = ask(keeper, host);
        check.that(dialog.kind == READY && refused != null && refused.startsWith("Connection status is unknown.")
                        && host.statusError != null && OWN.equals(host.state.optString("address")) && locked.kind == LOCKED
                        && !Ux.keptDraft(locked.kind, locked.why).contains("Resume puts") && !keeper.current(host, dialog)
                        && empty(host) && Arrays.equals(good, record(folder)),
                "a status naming another identity is not accepted: the session keeps its own, its status is unknown and "
                        + "the kept draft is locked, not offered to either identity", refused + " / " + host.statusError);
        poll(host, ONLINE);

        // Remove acts only on what its dialog described.
        dialog = ask(keeper, host);
        Files.write(new File(folder, "kept-draft").toPath(), replaced);
        String wrong = keeper.discard(host, dialog);
        boolean spared = DraftKeeper.CHANGED.equals(wrong) && Arrays.equals(replaced, record(folder));
        String right = keeper.discard(host, ask(keeper, host));
        check.that(spared && right == null && stored(folder).isEmpty() && empty(host),
                "Discard from a dialog opened for an earlier record removes nothing, and from a current dialog removes it unseen",
                wrong + " / " + right);

        // Keep stores the draft its dialog described, or nothing.
        write(host, TEXT);
        DraftKeeper.Shown consent = keeper.consent(host, host.listener);
        boolean changed = true;
        String why = null;
        for (int edit = 0; edit < 4; edit++) {
            write(host, TEXT);
            host.draftRecipient.clear();
            host.draftRecipient.observe(PEER, TEXT);
            if (edit == 0) host.draft = TEXT + "!";
            if (edit == 1) host.recipient = PARTIAL + "4";
            if (edit == 2) host.draftRecipient.approve(NEXT);
            if (edit == 3) host.draftRecipient.lostSendReply();
            why = keeper.keep(host, consent);
            changed &= DraftKeeper.CHANGED.equals(why) && !keeper.current(host, consent) && stored(folder).isEmpty();
        }
        write(host, TEXT);
        host.draftRecipient.clear();
        host.draftRecipient.observe(PEER, TEXT);
        // Not a consent at all: the token of a Kept draft dialog, and none.
        changed &= DraftKeeper.CHANGED.equals(keeper.keep(host, ask(keeper, host)))
                && DraftKeeper.CHANGED.equals(keeper.keep(host, null)) && stored(folder).isEmpty();
        check.that(changed && typed(host, TEXT),
                "changed contents: after an edit to the text, the address field, the original recipient or the duplicate "
                        + "warning, the Keep tap of the earlier dialog stores nothing", why);

        // Each draft needs its own Keep. A consent is spent with its dialog and its session.
        String saved = keeper.keep(host, consent);
        stop(host);
        MessengerHost later = open(MessengerHost.TCP);
        String back = resume(keeper, later);
        String reused = keeper.keep(later, consent);
        boolean memoryOnly = saved == null && back == null && typed(later, TEXT) && DraftKeeper.CHANGED.equals(reused)
                && stored(folder).isEmpty();
        stop(later);
        MessengerHost last = open(MessengerHost.TCP);
        check.that(memoryOnly && stored(folder).isEmpty() && kind(keeper, last) == NONE && empty(last),
                "keeping is per draft: an earlier Keep does not store the resumed draft again, and Stop without a new Keep "
                        + "leaves nothing", reused);
        stop(last);
        wipe(folder);
    }

    static void sends(Check check) throws Exception {
        File folder = folder();
        DraftKeeper keeper = new DraftKeeper(folder);
        MessengerHost host = open(MessengerHost.BLE);
        host.composing = true;
        host.recipient = PEER;
        host.draft = TEXT;
        host.draftRecipient.observe(PEER, TEXT);
        DraftKeeper.Shown consent = keeper.consent(host, host.listener);
        replies.put("send", ONLINE);
        String tap = host.send(PEER, TEXT);
        String during = keeper.keepIssue(host), tried = keep(keeper, host), earlier = keeper.keep(host, consent);
        check.that(tap == null && host.busy && consent != null && during != null
                        && during.contains("cannot tell whether this draft was sent") && during.equals(tried)
                        && during.equals(earlier) && !keeper.current(host, consent) && stored(folder).isEmpty(),
                "a send still outstanding cannot be kept, even from a Stop dialog opened before it, and the reason says so",
                during);
        settle();
        String after = keep(keeper, host), late = keeper.keep(host, consent);
        check.that(host.draft.isEmpty() && "There is no unsent draft.".equals(after) && after.equals(late)
                        && stored(folder).isEmpty(),
                "an accepted send leaves nothing to keep, whenever the dialog was opened", after);

        // The reply to a send is lost. The draft stays with its duplicate warning.
        host.composing = true;
        host.recipient = PEER;
        host.draft = TEXT;
        host.draftRecipient.observe(PEER, TEXT);
        replies.put("send", "not JSON");
        host.send(PEER, TEXT);
        settle();
        String dialog = Ux.stopDraft(keeper.keepIssue(host), host.draftRecipient.sendUnknown());
        String kept = keep(keeper, host);
        check.that(host.error.startsWith("Send result unknown") && dialog.contains("could not confirm an earlier send")
                        && dialog.contains("Keep draft and stop stores") && kept == null && stored(folder).equals(List.of("kept-draft")),
                "a draft whose send was never confirmed is kept only with that warning shown first", dialog);
        stop(host);

        MessengerHost next = open(MessengerHost.BLE);
        byte[] good = record(folder);
        DraftKeeper.Shown offer = ask(keeper, next);
        // A request in flight, here an Announce, with the Kept draft dialog already open.
        replies.put("announce", ONLINE);
        String announced = next.announce(), early = keeper.resume(next, offer);
        boolean waited = offer.kind == READY && announced == null && next.busy && early != null && early.startsWith("Wait for")
                && kind(keeper, next) == LOCKED && empty(next) && keeper.stored();
        settle();
        // A send of another draft in flight, then its reply lost: this session now holds an uncertain draft of its own.
        next.composing = true;
        next.recipient = NEXT;
        next.draft = "Typed in this session";
        next.draftRecipient.observe(NEXT, next.draft);
        replies.put("send", "not JSON");
        String sending = next.send(NEXT, next.draft), pending = keeper.resume(next, offer);
        settle();
        String uncertain = keeper.resume(next, offer), fresh = resume(keeper, next);
        check.that(waited && sending == null && pending != null && pending.startsWith("Wait for")
                        && uncertain != null && uncertain.contains("holds another draft") && uncertain.equals(fresh)
                        && "Typed in this session".equals(next.draft) && NEXT.equals(next.draftRecipient.original())
                        && next.draftRecipient.sendUnknown() && Arrays.equals(good, record(folder)),
                "Resume waits for a request in flight, and never replaces a draft of this session whose send is unconfirmed",
                early + " / " + pending + " / " + uncertain);
        // The user discards that draft. Only then does the kept one come back, with its own warning.
        clear(next);
        Python.calls.clear();
        String resumed = resume(keeper, next);
        String prompt = next.draftRecipient.sendPrompt(PEER);
        check.that(resumed == null && TEXT.equals(next.draft) && PEER.equals(next.draftRecipient.original())
                        && next.draftRecipient.sendUnknown() && prompt != null
                        && prompt.contains("Sending again may create a duplicate") && engineActions() == 0,
                "a draft kept with an unconfirmed send still warns of a duplicate before Send once resumed", prompt);
        stop(next);
        wipe(folder);
    }

    static void identities(Check check) throws Exception {
        File folder = folder();
        keepOne(folder, TEXT);
        byte[] good = record(folder);
        DraftKeeper keeper = new DraftKeeper(folder);

        MessengerHost other = session(MessengerHost.TCP, ONLINE.replace(OWN, STRANGER));
        clear(other);
        Python.calls.clear();
        DraftKeeper.Shown offer = ask(keeper, other);
        String refused = keeper.resume(other, offer);
        String shown = Ux.keptDraft(offer.kind, offer.why);
        check.that(offer.kind == OTHER && DraftKeeper.CHANGED.equals(refused) && empty(other)
                        && shown.contains("different Messenger identity") && !shown.contains("Resume puts")
                        && Arrays.equals(good, record(folder)),
                "a session with a different identity gets no Resume and no content, and the record is untouched", shown);
        // That session's own draft cannot replace the stored one either.
        write(other, "Another synthetic draft");
        String second = keep(keeper, other);
        check.that(second != null && second.contains("never replaced") && typed(other, "Another synthetic draft")
                        && Arrays.equals(good, record(folder)),
                "a kept draft is never overwritten: a second Keep is refused and both drafts stay as they were", second);
        stop(other);

        MessengerHost owner = open(MessengerHost.TCP);
        DraftKeeper.Shown dialog = ask(keeper, owner);
        // A draft typed in this session is not replaced by Resume, from that dialog or a new one.
        write(owner, "Typed after reconnecting");
        String blocked = keeper.resume(owner, dialog), again = resume(keeper, owner);
        boolean safe = dialog.kind == READY && blocked != null && blocked.contains("holds another draft") && blocked.equals(again)
                && typed(owner, "Typed after reconnecting") && kind(keeper, owner) == READY;
        // An address alone, or the open editor, is the user's work in progress too.
        clear(owner);
        owner.recipient = PEER;
        String address = resume(keeper, owner);
        owner.recipient = "";
        owner.composing = true;
        String editor = resume(keeper, owner);
        owner.composing = false;
        owner.draftRecipient.approve(NEXT);
        String pinned = resume(keeper, owner);
        owner.draftRecipient.clear();
        owner.draftRecipient.lostSendReply();
        String warned = resume(keeper, owner);
        // Back in the inbox with text written and no address yet.
        clear(owner);
        owner.draft = "Text without an address";
        String textOnly = resume(keeper, owner);
        safe &= address != null && editor != null && pinned != null && warned != null && textOnly != null
                && "Text without an address".equals(owner.draft) && Arrays.equals(good, record(folder));
        clear(owner);
        String resumed = resume(keeper, owner);
        check.that(safe && resumed == null && typed(owner, TEXT),
                "the original identity still gets it, and a new draft, a typed address, a pinned recipient, a duplicate "
                        + "warning or the open editor blocks Resume until cleared", blocked + " / " + resumed);
        stop(owner);

        // Sessions that have not shown a usable address of their own, or cannot compose.
        keepOne(folder, TEXT);
        MessengerHost vague = open(MessengerHost.TCP);
        boolean locked = true;
        for (String own : new String[]{"", OWN.substring(1), OWN.toUpperCase(java.util.Locale.ROOT), OWN + "00"}) {
            force(vague, ONLINE.replace(OWN, own));
            DraftKeeper.Shown unnamed = ask(keeper, vague);
            locked &= unnamed.kind == LOCKED && unnamed.why != null && unnamed.why.contains("which identity")
                    && resume(keeper, vague) != null && empty(vague);
        }
        force(vague, ONLINE);
        poll(vague, status(true, ",\"offline\":true"));
        locked &= kind(keeper, vague) == LOCKED && resume(keeper, vague) != null && empty(vague);
        poll(vague, ONLINE);
        DraftKeeper.Shown ready = ask(keeper, vague);
        locked &= ready.kind == READY;
        replies.put("shutdown", SHUTDOWN);
        vague.stop();
        locked &= kind(keeper, vague) == LOCKED && keeper.resume(vague, ready) != null && empty(vague);
        settle();
        check.that(locked, "a partial, altered or missing own address, offline preparation and a pending Stop all stay locked", null);

        // Nor can a draft be kept for an identity the session cannot name.
        File empty = folder();
        MessengerHost nameless = open(MessengerHost.TCP);
        force(nameless, ONLINE.replace(OWN, OWN.substring(1)));
        write(nameless, TEXT);
        String unnamed = keep(new DraftKeeper(empty), nameless);
        check.that(unnamed != null && unnamed.contains("which identity") && stored(empty).isEmpty() && typed(nameless, TEXT),
                "a draft is not kept when the session cannot name its identity, and it stays editable", unnamed);
        stop(nameless);

        // Reopening without choosing: the offer waits for a later session.
        MessengerHost first = open(MessengerHost.TCP);
        boolean offered = kind(keeper, first) == READY;
        stop(first);
        MessengerHost later = open(MessengerHost.TCP);
        check.that(offered && kind(keeper, later) == READY && resume(keeper, later) == null && typed(later, TEXT),
                "closing the offer and stopping again keeps it for a later session", null);
        stop(later);

        // Discard, from a connected session or from setup.
        keepOne(folder, TEXT);
        MessengerHost discarding = open(MessengerHost.TCP);
        DraftKeeper.Shown discard = ask(keeper, discarding);
        check.that(discard.kind == READY && keeper.discard(discarding, discard) == null && stored(folder).isEmpty()
                        && kind(keeper, discarding) == NONE && empty(discarding),
                "Discard removes the kept draft without loading it", stored(folder));
        stop(discarding);
        keepOne(folder, TEXT);
        MessengerHost fresh = setup();
        DraftKeeper.Shown unseen = ask(keeper, fresh);
        check.that(unseen.kind == LOCKED && keeper.discard(fresh, unseen) == null && !keeper.stored() && empty(fresh),
                "the kept draft can be removed from the setup screen, unseen, before any connection", stored(folder));
        wipe(folder);
        wipe(empty);
    }

    static void failures(Check check) throws Exception {
        File folder = folder();
        MessengerHost host = open(MessengerHost.WIFI);
        write(host, TEXT);

        // The folder is missing, so the write itself fails.
        String failed = keep(new DraftKeeper(new File(folder, "missing")), host);
        check.that(failed != null && failed.contains("could not write") && !failed.contains("missing") && typed(host, TEXT)
                        && !host.busy && !host.stopping && stored(folder).isEmpty() && engineActions() == 0,
                "a failed save says so without a path, stores nothing, stops nothing and leaves the draft editable", failed);
        // One character more than the editor holds, in either field. Refused whole, never cut to fit.
        DraftKeeper keeper = new DraftKeeper(folder);
        // MainActivity.compose() limits the message to 2049 characters and the address field to 257.
        String huge = "x".repeat(2050);
        host.draft = huge;
        String tooLong = keep(keeper, host);
        host.draft = TEXT;
        host.recipient = "f".repeat(258);
        String tooWide = keep(keeper, host);
        check.that(tooLong != null && tooLong.contains("outside what the editor allows") && tooLong.equals(tooWide)
                        && keeper.consent(host, host.listener) == null && stored(folder).isEmpty()
                        && host.recipient.length() == 258,
                "a draft or address field longer than the editor allows is refused, not truncated", tooLong);
        // The largest draft the editor accepts, in three-byte characters, with the longest address field.
        String widest = "\u4e2d".repeat(2049), field = "f".repeat(257);
        host.draft = widest;
        host.recipient = field;
        String kept = keep(keeper, host);
        long size = new File(folder, "kept-draft").length();
        clear(host);
        String back = resume(keeper, host);
        check.that(kept == null && back == null && widest.equals(host.draft) && field.equals(host.recipient)
                        && PEER.equals(host.draftRecipient.original()) && size <= 7028,
                "the longest draft and address field the editor accepts come back whole", kept + " " + back + " " + size);
        stop(host);

        // A save cut off before its rename, complete or not, was never a kept draft.
        keepOne(folder, TEXT);
        File record = new File(folder, "kept-draft"), part = new File(folder, "kept-draft.part");
        byte[] good = Files.readAllBytes(record.toPath());
        MessengerHost next = open(MessengerHost.WIFI);
        boolean ignored = true;
        for (int length : new int[]{good.length, good.length / 2, 0}) {
            record.delete();
            Files.write(part.toPath(), Arrays.copyOf(good, length));
            ignored &= !keeper.stored() && kind(keeper, next) == NONE && resume(keeper, next) != null
                    && empty(next) && stored(folder).isEmpty();
        }
        check.that(ignored, "an interrupted save is never offered or read, and its part file is removed", stored(folder));

        // The record the suite writes itself is the one keep() wrote, so each variant below differs by what it names.
        boolean same = Arrays.equals(good, craft(OWN, PARTIAL, 1, PEER, 0, TEXT, new byte[0]));
        // Cut short at every length, including to nothing.
        poll(next, ONLINE);
        int unread = 0;
        for (int length = 0; length < good.length; length++) {
            Files.write(record.toPath(), Arrays.copyOf(good, length));
            // Slow file writes can age the one poll into a locked offer. Keep this a format check.
            if (next.linkAgeSeconds() * 1000 >= MessengerHost.CHECK_MS / 2) poll(next, ONLINE);
            if (kind(keeper, next) == DAMAGED && resume(keeper, next) != null && empty(next)) unread++;
        }
        check.that(same && unread == good.length, "a record truncated at any of its " + good.length
                + " lengths is never loaded", unread);

        // Altered, extended, larger than any record, or not a file.
        poll(next, ONLINE);
        boolean damaged = true;
        byte[] flipped = good.clone();
        flipped[good.length / 2] ^= 1;
        for (byte[] bad : new byte[][]{flipped, Arrays.copyOf(good, good.length + 1), new byte[(1 << 13) + 1]}) {
            Files.write(record.toPath(), bad);
            DraftKeeper.Shown offer = ask(keeper, next);
            damaged &= offer.kind == DAMAGED && keeper.resume(next, offer) != null && empty(next)
                    && keeper.keepIssue(next) != null && keeper.discard(next, offer) == null && stored(folder).isEmpty();
        }
        DraftKeeper.Shown offer = null;
        damaged &= record.mkdir() && (offer = ask(keeper, next)).kind == DAMAGED && keeper.resume(next, offer) != null
                && keeper.discard(next, offer) == null && stored(folder).isEmpty();
        check.that(damaged && Ux.keptDraft(DAMAGED, null).contains("cannot be opened"),
                "an altered, extended or oversized record is never loaded, says it is damaged and can be removed", null);

        // A correct checksum over contents the editor and keep() could not have produced.
        poll(next, ONLINE);
        String upper = OWN.toUpperCase(java.util.Locale.ROOT);
        byte[][] forged = {
                craft(OWN, PARTIAL, 1, PEER, 0, "x".repeat(2050), new byte[0]),
                craft(OWN, "f".repeat(258), 1, PEER, 0, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 1, PEER, 0, "", new byte[0]),
                craft(OWN, PARTIAL, 1, "not an address", 0, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 1, PEER.toUpperCase(java.util.Locale.ROOT), 0, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 1, PEER.substring(1), 0, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 0, PEER, 0, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 2, PEER, 0, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 1, PEER, 2, TEXT, new byte[0]),
                craft(OWN, PARTIAL, 1, PEER, 0, TEXT, new byte[]{0}),
                craft(OWN, PARTIAL, 1, PEER, 0, TEXT, good),
                craft(upper, PARTIAL, 1, PEER, 0, TEXT, new byte[0]),
                craft(OWN.substring(1), PARTIAL, 1, PEER, 0, TEXT, new byte[0]),
        };
        java.util.List<Integer> loaded = new java.util.ArrayList<>();
        for (int i = 0; i < forged.length; i++) {
            Files.write(record.toPath(), forged[i]);
            if (kind(keeper, next) != DAMAGED || resume(keeper, next) == null || !empty(next)) loaded.add(i);
            clear(next);
        }
        // The same fields within the rules are accepted, so the refusals above are about the named field.
        Files.write(record.toPath(), craft(OWN, "f".repeat(257), 0, "", 1, "x".repeat(2049), new byte[0]));
        String fits = resume(keeper, next);
        check.that(loaded.isEmpty() && fits == null && next.draft.length() == 2049
                        && next.recipient.length() == 257 && next.draftRecipient.original() == null
                        && next.draftRecipient.sendUnknown(),
                "a record with a correct checksum is still refused for text or an address field past the editor's limits, "
                        + "empty text, an original recipient or own address that is not a full address, a flag that is "
                        + "not 0 or 1, or bytes after the last field", loaded + " " + fits);
        clear(next);

        // Android refuses a delete.
        java.util.Set<String> refuse = new java.util.HashSet<>();
        DraftKeeper stuck = new DraftKeeper(folder) {
            @Override void delete(File target) { if (!refuse.contains(target.getName())) super.delete(target); }
        };
        Files.write(record.toPath(), good);
        poll(next, ONLINE);
        refuse.add("kept-draft");
        offer = ask(stuck, next);
        String held = stuck.resume(next, offer), still = stuck.discard(next, offer);
        check.that(offer.kind == READY && held != null && held.contains("not resumed") && empty(next) && still != null
                        && still.contains("Could not remove") && !stuck.remove() && stuck.stored()
                        && Arrays.equals(good, Files.readAllBytes(record.toPath())),
                "if the record cannot be deleted, Resume loads nothing, the record stays for another try and removal "
                        + "reports the failure", held + " / " + still);
        // An unfinished save that cannot be deleted lies next to a good record.
        refuse.clear();
        refuse.add("kept-draft.part");
        Files.write(part.toPath(), good);
        offer = ask(stuck, next);
        String beside = stuck.resume(next, offer);
        boolean whole = offer.kind == READY && beside != null && beside.contains("not resumed") && empty(next)
                && Arrays.equals(good, Files.readAllBytes(record.toPath())) && part.exists();
        // Remove still deletes the record, and says that something remains.
        String partly = stuck.discard(next, ask(stuck, next));
        whole &= partly != null && partly.contains("Could not remove") && !record.exists() && part.exists();
        // Alone, the remnant is reported as stored and never read. Keeping another draft is refused while it remains.
        write(next, TEXT);
        String full = stuck.keepIssue(next);
        clear(next);
        boolean visible = stuck.stored() && kind(stuck, next) == DAMAGED && full != null && full.contains("never replaced");
        refuse.clear();
        Files.write(record.toPath(), good);
        String freed = resume(stuck, next);
        check.that(whole && visible && freed == null && typed(next, TEXT) && stored(folder).isEmpty(),
                "if an unfinished save cannot be deleted, Resume loads nothing and leaves the record, Remove deletes the "
                        + "record and reports the remnant, and Resume works once removal succeeds",
                beside + " / " + partly + " / " + freed);
        stop(next);
        wipe(folder);
    }

    /** A status poll the worker has answered and the main thread has not yet accepted. */
    static Runnable pending(MessengerHost host, String reply) throws InterruptedException {
        replies.put("status", reply);
        host.poll();
        Runnable callback = Handler.posted.poll(10, TimeUnit.SECONDS);
        if (callback == null || !host.polling) throw new AssertionError("no pending status reply");
        return callback;
    }

    /**
     * A tap that runs before the main thread accepts a status reply the worker has already posted. The
     * ordering is simulated by holding that callback back. The host, its worker and the keeper are real.
     */
    static void queued(Check check) throws Exception {
        File folder = folder(), spare = folder();
        keepOne(folder, TEXT);
        byte[] good = record(folder);
        File file = new File(folder, "kept-draft");
        DraftKeeper keeper = new DraftKeeper(folder), other = new DraftKeeper(spare);
        String[] labels = {"a failed status", "a disconnect", "another identity"};
        for (int mode : MODES) {
            String name = NAMES[mode] + ": ", ended = mode == MessengerHost.TCP ? status(false, "") : ENDED;
            String[] events = {FAILED, ended, ONLINE.replace(OWN, STRANGER)};
            for (int i = 0; i < events.length; i++) {
                MessengerHost host = open(mode);
                DraftKeeper.Shown dialog = ask(keeper, host);
                Runnable reply = pending(host, events[i]);
                DraftKeeper.Shown during = ask(keeper, host);
                String first = keeper.resume(host, dialog), second = keeper.resume(host, dialog),
                        removal = keeper.discard(host, dialog);
                boolean held = dialog.kind == READY && during.kind == LOCKED && DraftKeeper.WAIT.equals(during.why)
                        && !Ux.keptDraft(during.kind, during.why).contains("Resume puts") && keeper.current(host, dialog)
                        && first != null && first.startsWith(DraftKeeper.WAIT) && first.equals(second)
                        && removal != null && removal.startsWith(DraftKeeper.WAIT) && empty(host)
                        && Arrays.equals(good, record(folder));
                reply.run();
                String late = keeper.resume(host, dialog), gone = keeper.discard(host, dialog);
                check.that(held && !host.polling && late != null && DraftKeeper.CHANGED.equals(gone)
                                && !keeper.current(host, dialog) && kind(keeper, host) == LOCKED
                                && empty(host) && Arrays.equals(good, record(folder)) && engineActions() == 0,
                        name + labels[i] + " answered but not yet accepted (simulated ordering): a new dialog is told "
                                + "nothing, Resume and Discard in the open one wait however often they are tapped, and "
                                + "once the reply is accepted that dialog loads and removes nothing",
                        first + " / " + removal + " / " + late);
                stop(host);
            }

            // The reply changes nothing. The dialog stayed open through the poll and the next tap works, once.
            MessengerHost host = open(mode);
            DraftKeeper.Shown dialog = ask(keeper, host);
            Runnable reply = pending(host, ONLINE);
            String early = keeper.resume(host, dialog);
            boolean waited = early != null && early.startsWith(DraftKeeper.WAIT) && keeper.current(host, dialog)
                    && empty(host) && Arrays.equals(good, record(folder));
            reply.run();
            String resumed = keeper.resume(host, dialog), twice = keeper.resume(host, dialog);
            check.that(waited && resumed == null && twice != null && typed(host, TEXT) && stored(folder).isEmpty()
                            && engineActions() == 0,
                    name + "an unchanged status answered but not yet accepted: the open dialog stays current, Resume waits, "
                            + "and after the reply the same dialog resumes the exact draft once", early + " / " + resumed);
            stop(host);
            Files.write(file.toPath(), good);

            // A poll, however long it runs, holds up neither Keep after the link ended nor removal from a locked dialog.
            host = open(mode);
            write(host, TEXT);
            poll(host, ended);
            DraftKeeper.Shown consent = other.consent(host, host.listener);
            reply = pending(host, ended);
            String kept = other.keep(host, consent), again = other.keep(host, consent);
            boolean saved = kept == null && again != null && again.contains("never replaced") && typed(host, TEXT)
                    && Arrays.equals(record(spare), craft(OWN, PARTIAL, 1, PEER, 0, TEXT, new byte[0]));
            clear(host);
            dialog = ask(keeper, host);
            boolean open = dialog.kind == LOCKED && !DraftKeeper.WAIT.equals(dialog.why) && keeper.current(host, dialog);
            String removed = keeper.discard(host, dialog), repeated = keeper.discard(host, dialog);
            reply.run();
            check.that(saved && open && removed == null && DraftKeeper.CHANGED.equals(repeated) && stored(folder).isEmpty()
                            && stored(spare).equals(List.of("kept-draft")) && engineActions() == 0,
                    name + "while a status is unresolved after the link ended, Keep draft and stop still stores the draft "
                            + "once and a locked dialog still removes the stored one once: neither waits for the poll",
                    kept + " / " + again + " / " + removed + " / " + repeated);
            stop(host);
            wipe(new File(spare, "kept-draft"));
            Files.write(file.toPath(), good);
        }

        // Keep while a reply naming another identity is on its way. The record names the identity its dialog was opened under.
        MessengerHost host = open(MessengerHost.TCP);
        write(host, TEXT);
        DraftKeeper.Shown consent = other.consent(host, host.listener);
        Runnable reply = pending(host, ONLINE.replace(OWN, STRANGER));
        String kept = other.keep(host, consent);
        reply.run();
        clear(host);
        boolean own = kept == null && Arrays.equals(record(spare), craft(OWN, PARTIAL, 1, PEER, 0, TEXT, new byte[0]));
        DraftKeeper.Shown shown = ask(other, host);
        String refused = other.resume(host, shown);
        boolean unknown = host.statusError != null && OWN.equals(host.state.optString("address"));
        stop(host);
        MessengerHost owner = open(MessengerHost.TCP);
        check.that(own && shown.kind == LOCKED && unknown && refused != null && empty(host) && !other.current(host, consent) && kind(other, owner) == READY,
                "Keep tapped while a status naming another identity is unresolved (simulated) stores the draft for the "
                        + "identity its dialog was opened under: the session, whose status is then unknown, is shown no "
                        + "content and a new session of that identity is offered it", kept + " / " + refused);
        stop(owner);
        wipe(folder);
        wipe(spare);
    }

    /** A status reply that says ok without the fields of a full status. Fault injection: messenger.py always sends them. */
    static void partial(Check check) throws Exception {
        File folder = folder();
        keepOne(folder, TEXT);
        byte[] good = record(folder);
        DraftKeeper keeper = new DraftKeeper(folder);
        String[] partials = {"{\"ok\":true,\"connected\":false}", "{\"ok\":true}",
                "{\"ok\":true,\"connected\":true,\"link_heard_ms\":\"@now\"}",
                ONLINE.replace("\"messages\":[],", ""), ONLINE.replace("\"address\":\"" + OWN + "\",", "")};
        if (partials[3].equals(ONLINE) || partials[4].equals(ONLINE)) throw new AssertionError("partial replies not built");
        for (int mode : MODES) {
            MessengerHost host = open(mode);
            poll(host, FAILED);
            boolean control = host.statusError != null && resume(keeper, host) != null && empty(host);
            String unknown = "Connection status is unknown.";
            List<String> wrong = new java.util.ArrayList<>();
            for (String reply : partials) {
                poll(host, ONLINE);
                DraftKeeper.Shown dialog = ask(keeper, host);
                poll(host, FAILED);
                poll(host, reply);
                // The host reports it as a failure, and the state on screen is still the one from before both.
                DraftKeeper.Shown now = ask(keeper, host);
                String tap = keeper.resume(host, now), old = keeper.resume(host, dialog), removal = keeper.discard(host, dialog);
                if (dialog.kind != READY || host.statusError == null || now.kind != LOCKED || !unknown.equals(now.why)
                        || tap == null || old == null || !DraftKeeper.CHANGED.equals(removal) || keeper.current(host, dialog)
                        || !empty(host) || !Arrays.equals(good, record(folder))) wrong.add(reply);
            }
            // Straight after a good status, with no failure in between.
            poll(host, ONLINE);
            DraftKeeper.Shown dialog = ask(keeper, host);
            poll(host, partials[0]);
            String direct = keeper.resume(host, dialog);
            boolean stale = dialog.kind == READY && direct != null && direct.startsWith(unknown)
                    && !keeper.current(host, dialog) && empty(host) && Arrays.equals(good, record(folder));
            // DraftKeeper's own guard, with the host's taken away (set directly): no failure shown, state not whole.
            poll(host, ONLINE);
            dialog = ask(keeper, host);
            host.statusComplete = false;
            DraftKeeper.Shown unsure = ask(keeper, host);
            String guarded = keeper.resume(host, dialog);
            stale &= dialog.kind == READY && host.statusError == null && unsure.kind == LOCKED
                    && DraftKeeper.WAIT.equals(unsure.why) && guarded != null && guarded.startsWith(DraftKeeper.WAIT)
                    && !keeper.current(host, dialog) && empty(host) && Arrays.equals(good, record(folder));
            poll(host, ONLINE);
            String whole = resume(keeper, host);
            check.that(control && wrong.isEmpty() && stale && whole == null && typed(host, TEXT) && engineActions() == 0,
                    NAMES[mode] + ": a status that says ok without an address, messages or any other field (fault injection) "
                            + "revives nothing: after a failure, or straight after a good status, the kept draft stays locked "
                            + "and stored until a whole status is accepted", wrong + " / " + direct + " / " + whole);
            stop(host);
            Files.write(new File(folder, "kept-draft").toPath(), good);
        }
        wipe(folder);
    }

    /**
     * Open a dialog on first, put next in its place, and tap Remove in that dialog, twice over. Null if next
     * survived and the dialog then removed first, once, when it was put back. Else what went wrong.
     */
    static String swapped(DraftKeeper keeper, File file, MessengerHost host, int expected, byte[] first, byte[] next)
            throws IOException {
        Files.write(file.toPath(), first);
        DraftKeeper.Shown dialog = ask(keeper, host);
        Files.write(file.toPath(), next);
        boolean current = keeper.current(host, dialog);
        String refusal = keeper.discard(host, dialog);
        boolean intact = file.exists() && Arrays.equals(next, Files.readAllBytes(file.toPath()));
        Files.write(file.toPath(), first);
        boolean back = keeper.current(host, dialog);
        String removed = keeper.discard(host, dialog), again = keeper.discard(host, dialog);
        return dialog.kind == expected && !current && DraftKeeper.CHANGED.equals(refusal) && intact && back && removed == null
                && !file.exists() && DraftKeeper.CHANGED.equals(again) ? null
                : "kind " + dialog.kind + ", current " + current + ", " + refusal + ", intact " + intact + ", " + removed;
    }

    /** Remove acts on the stored file its dialog was opened for, or not at all. The test writes the replacement: fault injection. */
    static void generations(Check check) throws Exception {
        File folder = folder();
        keepOne(folder, TEXT);
        File file = new File(folder, "kept-draft");
        byte[] a = record(folder), b = craft(STRANGER, PARTIAL, 1, PEER, 0, "Synthetic B", new byte[0]);
        byte[] twin = a.clone(), big = new byte[(1 << 13) + 1], bigger = new byte[(1 << 13) + 2], bigTwin = big.clone();
        twin[a.length - 1] ^= 1;  // The same length, so only the contents tell them apart.
        bigTwin[100] = 1;
        DraftKeeper keeper = new DraftKeeper(folder);

        MessengerHost fresh = setup();
        List<String> wrong = new java.util.ArrayList<>();
        for (byte[][] pair : new byte[][][]{{a, b}, {a, twin}, {b, a}, {big, bigger}, {big, bigTwin}, {bigger, a}}) {
            String problem = swapped(keeper, file, fresh, LOCKED, pair[0], pair[1]);
            if (problem != null) wrong.add(problem);
        }
        check.that(wrong.isEmpty() && empty(fresh),
                "on the setup screen, Remove from a locked dialog never erases a file put there after it opened, whether a "
                        + "record, a record of the same length or an oversized file, and removes its own file once", wrong);

        MessengerHost host = open(MessengerHost.TCP);
        Object[][] cases = {{READY, a, b}, {READY, a, twin}, {DAMAGED, twin, a}, {OTHER, b, a}, {OTHER, b, twin},
                {DAMAGED, big, bigger}, {DAMAGED, big, bigTwin}, {DAMAGED, bigger, a}, {DAMAGED, new byte[1 << 20], big}};
        for (Object[] each : cases) {
            poll(host, ONLINE);
            String problem = swapped(keeper, file, host, (Integer) each[0], (byte[]) each[1], (byte[]) each[2]);
            if (problem != null) wrong.add(problem);
        }
        check.that(wrong.isEmpty() && empty(host) && engineActions() == 0,
                "connected, Discard or Remove from a ready, other-identity, damaged or oversized dialog never erases a file "
                        + "put there after it opened, a real draft included, and removes its own file once", wrong);

        // A folder in the record's place. A delete removes it only when it is empty, so it can erase no data.
        poll(host, ONLINE);
        boolean made = file.mkdir();
        DraftKeeper.Shown dir = ask(keeper, host);
        file.delete();
        Files.write(file.toPath(), a);
        String replaced = keeper.discard(host, dir);
        boolean spared = made && dir.kind == DAMAGED && DraftKeeper.CHANGED.equals(replaced) && Arrays.equals(a, record(folder));
        file.delete();
        File inside = new File(file, "inside");
        made = file.mkdir();
        Files.write(inside.toPath(), a);
        String full = keeper.discard(host, ask(keeper, host));
        spared &= made && full != null && full.contains("Could not remove") && Arrays.equals(a, Files.readAllBytes(inside.toPath()));
        wipe(file);
        // More than Messenger reads for a digest. It cannot tell one such file from another, so it removes neither.
        byte[] vast = new byte[(1 << 20) + 1];
        Files.write(file.toPath(), vast);
        DraftKeeper.Shown online = ask(keeper, host), early = ask(keeper, fresh);
        String unsure = keeper.discard(host, online), locked = keeper.discard(fresh, early);
        check.that(spared && online.kind == DAMAGED && early.kind == LOCKED && DraftKeeper.UNSURE.equals(unsure)
                        && DraftKeeper.UNSURE.equals(locked) && unsure.contains("Nothing was removed")
                        && file.length() == vast.length && keeper.resume(host, online) != null && empty(host),
                "a folder in the record's place is removed only while it is still that empty folder, and a file too large "
                        + "to digest is left alone with the reason, connected or not", replaced + " / " + full + " / " + unsure);
        stop(host);
        wipe(folder);
    }

    /** Storage that cannot confirm a write, reads back something else or refuses a delete. Stood in for by overrides. */
    static void faults(Check check) throws Exception {
        File folder = folder();
        boolean[] fail = new boolean[3];
        DraftKeeper faulty = new DraftKeeper(folder) {
            @Override void sync(java.io.FileOutputStream out) throws IOException {
                if (fail[0]) throw new IOException("synthetic");
                super.sync(out);
            }
            @Override byte[] bytes() {
                byte[] all = super.bytes();
                if (fail[1] && all != null) all[all.length / 2] ^= 1;
                return all;
            }
            @Override void delete(File target) { if (!fail[2]) super.delete(target); }
        };
        byte[] expected = craft(OWN, PARTIAL, 1, PEER, 0, TEXT, new byte[0]);
        MessengerHost host = open(MessengerHost.BLE);
        write(host, TEXT);
        DraftKeeper.Shown consent = faulty.consent(host, host.listener);

        fail[0] = true;
        String unsynced = faulty.keep(host, consent);
        boolean clean = unsynced != null && unsynced.contains("could not write") && !unsynced.contains("may remain")
                && stored(folder).isEmpty() && typed(host, TEXT) && !host.busy && !host.stopping;
        fail[2] = true;
        String remnant = faulty.keep(host, consent), blocked = faulty.keepIssue(host);
        DraftKeeper.Shown only = ask(faulty, host);
        String held = faulty.discard(host, only);
        boolean left = remnant != null && remnant.contains("Part of it may remain") && typed(host, TEXT)
                && stored(folder).equals(List.of("kept-draft.part")) && blocked != null && blocked.contains("never replaced")
                && only.kind == DAMAGED && held != null && held.contains("Could not remove") && !host.stopping;
        fail[0] = fail[2] = false;
        check.that(clean && left && !faulty.stored() && stored(folder).isEmpty() && engineActions() == 0,
                "a write that storage cannot confirm (sync failure, stood in for) keeps nothing, stops nothing and leaves "
                        + "the draft editable, and a part file that cannot be deleted is reported, never read, and removed "
                        + "once deleting works", unsynced + " / " + remnant);

        fail[1] = true;
        String misread = faulty.keep(host, consent);
        clean = misread != null && misread.contains("could not write") && !misread.contains("may remain")
                && stored(folder).isEmpty() && typed(host, TEXT) && !host.stopping;
        fail[2] = true;
        String stuck = faulty.keep(host, consent);
        left = stuck != null && stuck.contains("Part of it may remain") && stored(folder).equals(List.of("kept-draft"))
                && typed(host, TEXT) && !host.stopping && !host.busy;
        fail[1] = fail[2] = false;
        // What could not be removed is handled like any stored file: one dialog, one Remove.
        String removed = faulty.discard(host, ask(faulty, host));
        String kept = faulty.keep(host, consent);
        check.that(clean && left && removed == null && kept == null && Arrays.equals(expected, record(folder))
                        && typed(host, TEXT) && engineActions() == 0,
                "a record that reads back differently (stood in for) is removed and reported as not kept, or reported as "
                        + "possibly remaining if it cannot be deleted, and the same draft is then kept by its own tap",
                misread + " / " + stuck + " / " + kept);

        // Close and Cancel: opening either dialog and tapping nothing changes nothing.
        DraftKeeper.Shown offer = ask(faulty, host);
        boolean looked = offer.kind == READY && faulty.current(host, offer) && faulty.consent(host, host.listener) == null;
        rotate(host);
        check.that(looked && !faulty.current(host, offer) && faulty.resume(host, offer) != null
                        && DraftKeeper.CHANGED.equals(faulty.discard(host, offer)) && Arrays.equals(expected, record(folder))
                        && stored(folder).equals(List.of("kept-draft")) && typed(host, TEXT) && engineActions() == 0,
                "cancellation: opening the Kept draft and Stop dialogs and closing them, then a simulated rotation, stores, "
                        + "loads, removes and sends nothing, and the pinned recipient and draft stay as typed", null);
        stop(host);
        wipe(folder);
    }

    static void wording(Check check) {
        String keep = Ux.stopDraft(null, false), blocked = Ux.stopDraft("Reason.", false);
        check.that(keep.contains("held in memory only") && keep.contains("Keep draft and stop stores this one draft")
                        && keep.contains("private storage on this phone") && keep.contains("backup")
                        && keep.contains("does not encrypt it") && keep.contains("Only one draft can be kept")
                        && keep.contains("Nothing is sent") && keep.contains("Discard draft and stop erases the draft")
                        && keep.contains("Cancel returns to it") && !keep.contains("could not confirm"),
                "the Stop dialog explains the choice, where the draft goes and its limits before anything is stored", keep);
        check.that(keep.contains("the address field as typed") && keep.contains("the address the draft was first addressed to")
                        && keep.contains("any duplicate warning") && keep.contains("your own LXMF address")
                        && keep.contains("can read all of that") && keep.contains("only by this button, each time"),
                "the Stop dialog names everything retained, the local identity and the original recipient included, "
                        + "and that each draft needs its own Keep", keep);
        check.that(blocked.contains("It cannot be kept: Reason.") && !blocked.contains("Keep draft and stop stores")
                        && blocked.contains("Discard draft and stop") && blocked.contains("Cancel returns to it"),
                "when keeping is unsafe the dialog says why and still offers discard and Cancel", blocked);
        String ready = Ux.keptDraft(READY, null), locked = Ux.keptDraft(LOCKED, MessengerHost.UNCHECKED);
        check.that(ready.contains("Resume puts it back") && ready.contains("Nothing is sent until you tap Send message")
                        && ready.contains("Discard kept draft") && locked.contains("stays hidden")
                        && locked.contains("Right now: " + MessengerHost.UNCHECKED) && !locked.contains("Resume puts")
                        && locked.contains("Remove kept draft") && Ux.keptDraft(OTHER, null).contains("Remove kept draft")
                        && Ux.keptDraft(DAMAGED, null).contains("Remove kept draft")
                        && Ux.keptDraft(LOCKED, DraftKeeper.WAIT).contains("Right now: " + DraftKeeper.WAIT),
                "the Kept draft dialog offers Resume only when ready, says why it is locked and offers removal in every state",
                locked);
    }

    public static void main(String[] args) {
        // The production worker is non-daemon. End the JVM even if a check throws.
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("DraftKeeper");
            transports(check);
            connection(check);
            dialogs(check);
            sends(check);
            identities(check);
            failures(check);
            queued(check);
            partial(check);
            generations(check);
            faults(check);
            wording(check);
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
