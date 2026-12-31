package org.seaforged.rnode.messenger;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.security.MessageDigest;
import java.util.Arrays;

/**
 * One unsent draft, kept on this phone only when the user asks for it at Stop. Without that tap a
 * draft never leaves process memory. Nothing here calls the engine, sends, or reads a preference.
 *
 * Main thread only. The host changes its draft there, and a send in flight holds busy until its
 * result has been applied there, so a draft seen with busy clear is not waiting on an engine reply.
 * A status reply is different: the worker can have answered while the main thread still shows the
 * state before it. Until that reply is accepted, nothing stored is described, loaded or judged.
 */
class DraftKeeper {
    /** LOCKED: something is stored, and this session may not be told more about it now. */
    static final int NONE = 0, LOCKED = 1, READY = 2, OTHER = 3, DAMAGED = 4;
    // What the editor accepts. MainActivity.compose() gives each field one overflow character.
    static final int TEXT_MAX = 2049, FIELD_MAX = 257;
    static final String CHANGED = "The draft, the kept draft or the session changed after this dialog opened. "
            + "Nothing was stored, resumed or removed. Open it again.";
    static final String WAIT = "Messenger is waiting for a complete connection update.";
    static final String UNSURE = "Messenger cannot read what is stored there, so it cannot tell whether it is still what "
            + "this dialog described. Nothing was removed. Clearing this app’s storage in Android settings removes it, "
            + "together with your identity and messages.";
    private static final int FORMAT = 0x524e4431;  // "RND1"
    // The longest record is 7028 bytes: both fields full of three-byte characters.
    private static final int RECORD_MAX = 1 << 13;
    // Remove is bound to a digest of whatever is stored. More than this is not read on the main thread.
    private static final int STAMP_MAX = 1 << 20;
    private static final int KEEP = -1;
    private static final String ADDRESS = "[0-9a-f]{32}";
    private final File file, part;

    private static final class Record {
        String identity, recipient, original, text;
        boolean sendUnknown;
    }

    /** What one dialog was opened for. Its buttons act only while every part of this still holds. */
    static final class Shown {
        /** What Kept draft offered. */
        final int kind;
        /** Why it is LOCKED, for the dialog. Never draft content. */
        final String why;
        private final MessengerHost.Listener owner;
        private final long session;
        private final long conflictEpoch;
        private final String sessionAddress;
        // Stop dialog: the record Keep would write. Kept draft dialog: a digest of what is stored, or null if unreadable.
        private final byte[] record;

        private Shown(int kind, String why, MessengerHost app, MessengerHost.Listener owner, byte[] record) {
            this.kind = kind;
            this.why = why;
            this.owner = owner;
            this.record = record;
            session = session(app);
            conflictEpoch = app.identityConflictEpoch;
            sessionAddress = reportedAddress(app);
        }
    }

    /** The app-private no-backup folder. Android backup and device transfer leave it out. */
    DraftKeeper(File folder) {
        file = new File(folder, "kept-draft");
        part = new File(folder, "kept-draft.part");
    }

    /** True while any part of a kept draft is on this phone. An unfinished save is removed, never read. */
    boolean stored() {
        if (part.exists()) delete(part);
        return file.exists() || part.exists();
    }

    // Bind even a locked dialog to the address on screen. Two different addresses can both be OTHER or LOCKED.
    private static String reportedAddress(MessengerHost app) {
        return app.state == null || app.restartRequired ? null : app.state.optString("address");
    }

    /** The full address the engine reported for this session's own identity, or null. Never a prefix or a name. */
    private static String identity(MessengerHost app) {
        String own = reportedAddress(app);
        return own != null && own.matches(ADDRESS) ? own : null;
    }

    /** The engine counts each restart of the radio. A dialog opened before one belongs to an earlier link. */
    private static long session(MessengerHost app) {
        return app.state == null ? -1 : app.state.optLong("reconnects");
    }

    /** The Activity that opened the dialog still owns the screen, in the same radio session. */
    private static boolean owned(MessengerHost app, Shown shown) {
        return shown != null && shown.owner != null && app.listener == shown.owner && app.foreground
                && app.identityConflictEpoch == shown.conflictEpoch
                && session(app) == shown.session && java.util.Objects.equals(reportedAddress(app), shown.sessionAddress);
    }

    /**
     * Why this session may not be told what is stored, or take it, right now. Null only under the rule
     * Send follows, for the Activity on screen: connected, status known, link check current, nothing
     * in flight. A session has its address from startup, so the address alone proves no connection.
     */
    private static String inactive(MessengerHost app, MessengerHost.Listener owner) {
        if (owner == null || app.listener != owner || !app.foreground) return "Messenger is not on screen.";
        String why = app.unavailable(false);
        if (why != null) return why;
        return identity(app) == null ? "Messenger cannot tell which identity this session uses." : null;
    }

    /**
     * True while the state on screen may be about to change: a status reply is on its way to the main
     * thread, or the newest one failed or was incomplete and an older state is still shown.
     */
    private static boolean unsettled(MessengerHost app) { return app.polling || !app.statusComplete; }

    private static Record editor(MessengerHost app) {
        Record now = new Record();
        now.identity = identity(app);
        now.recipient = app.recipient;
        now.original = app.draftRecipient.original();
        now.sendUnknown = app.draftRecipient.sendUnknown();
        now.text = app.draft;
        return now;
    }

    /** Only what the editor can hold: its two length limits, and full addresses where an address belongs. */
    private static boolean valid(Record draft) {
        return draft.identity != null && draft.identity.matches(ADDRESS) && draft.recipient.length() <= FIELD_MAX
                && (draft.original == null || draft.original.matches(ADDRESS))
                && !draft.text.isEmpty() && draft.text.length() <= TEXT_MAX;
    }

    /** Why the draft on screen cannot be kept now, or null. A lost link is no reason. Stop and discard never depend on this. */
    String keepIssue(MessengerHost app) {
        if (app.busy || app.stopping) {
            return "Messenger is still finishing a request, so it cannot tell whether this draft was sent.";
        }
        if (app.draft.isEmpty()) return "There is no unsent draft.";
        if (identity(app) == null) return "Messenger cannot tell which identity this draft belongs to.";
        if (!valid(editor(app))) {
            return "The draft or its address is outside what the editor allows, and Messenger will not shorten or alter it.";
        }
        if (stored()) {
            return "A saved draft or unfinished save is already on this phone. It is never replaced. "
                    + "Check Kept draft in the inbox before sending or trying to save again.";
        }
        return null;
    }

    /** What a Stop dialog is about to describe to this Activity, or null if the draft cannot be kept now. */
    Shown consent(MessengerHost app, MessengerHost.Listener owner) {
        return keepIssue(app) != null ? null : new Shown(KEEP, null, app, owner, pack(editor(app)));
    }

    /**
     * Store the draft that dialog described: exact text, the recipient field as typed, the recipient it
     * was first addressed to, the unconfirmed-send warning and this session's own address. Returns
     * null once the stored copy reads back identical, or why nothing is kept. The draft in memory is
     * never changed.
     */
    String keep(MessengerHost app, Shown consent) {
        String why = keepIssue(app);
        if (why != null) return why;
        // One tap keeps the one draft it was shown for. An edit, another Activity or another session needs a new one.
        if (consent == null || consent.kind != KEEP || !current(app, consent)) return CHANGED;
        try {
            try (FileOutputStream out = new FileOutputStream(part)) {
                out.write(consent.record);
                sync(out);
            }
            // The rename is the save. Before it, no kept draft exists whatever the part file holds.
            if (!part.renameTo(file) || !Arrays.equals(consent.record, bytes())) throw new IOException();
            return null;
        } catch (Exception failed) {
            // No path or text in the reason. It is shown on screen.
            return "Messenger could not write or verify this draft. Check free space."
                    + (remove() ? "" : " Part of it may remain. A full copy could still be on this phone, even after Stop. "
                    + "To avoid duplicates, use Kept draft in the inbox to remove the saved copy before sending.");
        }
    }

    /**
     * What a Kept draft dialog may say to this Activity. The file is judged only for a session that is
     * connected with a current link check and no status reply unresolved. Its contents are returned by
     * resume() alone.
     */
    Shown offer(MessengerHost app, MessengerHost.Listener owner) { return look(app, owner, app.polling); }

    /** pending: a status reply is on its way, so nothing is judged yet. current() leaves it out: a poll alone closes no dialog. */
    private Shown look(MessengerHost app, MessengerHost.Listener owner, boolean pending) {
        if (!stored()) return new Shown(NONE, null, app, owner, null);
        // Digested for every offer, a locked one too, and not parsed: Remove acts only on what its dialog was opened for.
        byte[] all = bytes(), stamp = all == null ? stamp() : sha(all, all.length);
        String why = inactive(app, owner);
        if (why == null && (pending || !app.statusComplete)) why = WAIT;
        if (why != null) return new Shown(LOCKED, why, app, owner, stamp);
        Record kept = parse(all);
        return new Shown(kept == null ? DAMAGED : kept.identity.equals(identity(app)) ? READY : OTHER, null, app, owner, stamp);
    }

    /** False once a dialog no longer describes the draft, the stored file or the session it was opened for. */
    boolean current(MessengerHost app, Shown shown) {
        if (!owned(app, shown)) return false;
        if (shown.kind == KEEP) return keepIssue(app) == null && Arrays.equals(shown.record, pack(editor(app)));
        // A status reply on its way closes no dialog. Resume and Discard wait for it instead.
        Shown now = look(app, shown.owner, false);
        return now.kind == shown.kind && Arrays.equals(now.record, shown.record);
    }

    /**
     * Move the kept draft that dialog offered into the host's draft fields, once. Returns null on
     * success, or why nothing changed. It opens no editor and sends nothing: Send still needs its own
     * tap and confirmations.
     */
    String resume(MessengerHost app, Shown shown) {
        String why = inactive(app, shown == null ? null : shown.owner);
        // The reply on its way may end the link or name another identity. The stored copy is not touched before it is accepted.
        if (why == null && unsettled(app)) why = WAIT;
        if (why != null) return why + " The kept draft stays stored.";
        if (!owned(app, shown) || shown.kind != READY) return CHANGED;
        if (app.composing || !app.draft.isEmpty() || !app.recipient.isEmpty() || app.draftRecipient.original() != null
                || app.draftRecipient.sendUnknown()) {
            return "The editor is open or holds another draft. Send or discard that first. The kept draft stays stored.";
        }
        // One read. It is checked whole, against that dialog and this session's identity, removed, and only then used.
        byte[] all = bytes();
        Record kept = parse(all);
        if (kept == null || !Arrays.equals(sha(all, all.length), shown.record) || !kept.identity.equals(identity(app))) {
            return CHANGED;
        }
        // Everything stored goes first, the record last. A copy left behind could be resumed and sent again.
        if (!gone(part) || !gone(file)) {
            return "Messenger could not remove the stored copy, so the draft was not resumed. Try again.";
        }
        app.draft = kept.text;
        app.recipient = kept.recipient;
        app.draftRecipient.restore(kept.original, kept.sendUnknown);
        return null;
    }

    /** Remove what that dialog described, unseen. Returns null on success, or why something may remain. */
    String discard(MessengerHost app, Shown shown) {
        if (shown == null || shown.kind == KEEP || shown.kind == NONE) return CHANGED;
        // Only a locked offer rests on no status. Any other waits for the reply on its way.
        if (shown.kind != LOCKED && app.polling) return WAIT + " Nothing was removed.";
        if (!current(app, shown)) return CHANGED;
        if (shown.record == null) return UNSURE;
        return remove() ? null
                : "Could not remove the kept draft. A copy may remain on this phone. Try again before sending.";
    }

    /** Delete the kept draft and any unfinished save. False if something is still stored. A plain delete, not an erase. */
    boolean remove() {
        return gone(part) & gone(file);
    }

    private boolean gone(File target) {
        delete(target);
        return !target.exists();
    }

    /** Overridden by the host tests to stand in for a delete that Android refuses. */
    void delete(File target) { target.delete(); }

    /** Overridden by the host tests to stand in for storage that cannot confirm a write. */
    void sync(FileOutputStream out) throws IOException { out.getFD().sync(); }

    private static byte[] sha(byte[] bytes, int length) {
        try {
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            sha.update(bytes, 0, length);
            return sha.digest();
        } catch (java.security.NoSuchAlgorithmException absent) {
            throw new IllegalStateException(absent);  // Android has always had SHA-256.
        }
    }

    /** The one byte form of a record, or null for a string writeUTF cannot hold. valid() rules those out. */
    private static byte[] pack(Record draft) {
        try {
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            DataOutputStream out = new DataOutputStream(bytes);
            out.writeInt(FORMAT);
            // writeUTF keeps every char, paired or not, and throws past 65535 bytes. It never truncates.
            out.writeUTF(draft.identity);
            out.writeUTF(draft.recipient);
            out.writeBoolean(draft.original != null);
            out.writeUTF(draft.original == null ? "" : draft.original);
            out.writeBoolean(draft.sendUnknown);
            out.writeUTF(draft.text);
            out.write(sha(bytes.toByteArray(), bytes.size()));
            return bytes.toByteArray();
        } catch (IOException tooLong) {
            return null;
        }
    }

    /** The stored file, or null if it is missing, not a file or larger than any record. The host tests override it for a failed read-back. */
    byte[] bytes() { return read(RECORD_MAX); }

    private byte[] read(int most) {
        try {
            return file.length() > most ? null : java.nio.file.Files.readAllBytes(file.toPath());
        } catch (IOException | RuntimeException unreadable) {
            return null;
        }
    }

    /** What stands in for a digest when no record can be read: a mark, a digest of an oversized file, or null if unknown. */
    private byte[] stamp() {
        if (!file.exists()) return new byte[]{0};  // Only an unfinished save that could not be deleted.
        if (file.isDirectory()) return new byte[]{1};  // A delete removes a folder only when it is empty.
        byte[] all = read(STAMP_MAX);
        return all == null ? null : sha(all, all.length);
    }

    /** The record in these bytes, or null unless they are exactly what keep() writes for a draft the editor can hold. */
    private static Record parse(byte[] all) {
        if (all == null) return null;
        try {
            DataInputStream in = new DataInputStream(new ByteArrayInputStream(all));
            in.readInt();  // The format marker. It is compared below with everything else.
            Record kept = new Record();
            kept.identity = in.readUTF();
            kept.recipient = in.readUTF();
            boolean pinned = in.readBoolean();
            String original = in.readUTF();
            kept.original = pinned ? original : null;
            kept.sendUnknown = in.readBoolean();
            kept.text = in.readUTF();
            // Packing it again must give these bytes: the checksum, nothing after it and one way to write each value.
            return valid(kept) && Arrays.equals(all, pack(kept)) ? kept : null;
        } catch (IOException | RuntimeException unreadable) {
            return null;
        }
    }
}
