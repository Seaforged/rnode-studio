package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.DraftKeeperTest.*;
import static org.seaforged.rnode.messenger.MessengerHostTest.poll;
import static org.seaforged.rnode.messenger.MessengerHostTest.replies;
import static org.seaforged.rnode.messenger.SessionOwnershipTest.ONLINE;

import com.chaquo.python.Python;
import java.io.File;
import java.nio.file.Files;
import java.util.Arrays;

/** Synthetic storage and engine faults. The Activity itself needs a device check. */
public final class DraftCleanupTest {
    private static void failedCleanup(Check check, File dir) throws Exception {
        DraftKeeper stuck = new DraftKeeper(dir) {
            @Override byte[] bytes() { return null; }  // The rename succeeded but verification cannot read it.
            @Override void delete(File target) {}
        };
        MessengerHost host = open(MessengerHost.TCP);
        write(host, TEXT);
        String failure = keep(stuck, host);
        String blocked = Ux.stopDraft(stuck.keepIssue(host), false);
        check.that(failure != null && failure.contains("full copy") && failure.contains("even after Stop")
                        && failure.contains("Kept draft") && failure.contains("before sending")
                        && !failure.contains(TEXT) && typed(host, TEXT) && !host.stopping && !host.busy
                        && engineActions() == 0,
                "an unverified save warns that a full copy may survive and leaves the editor usable", failure);
        check.that(!blocked.contains("memory only") && !blocked.contains("erase")
                        && blocked.contains("stored copy") && blocked.contains("Cancel"),
                "a later Stop distinguishes discarding edits from removing a saved copy", blocked);
        // A later Stop really can leave a complete, resumable draft on disk.
        stop(host);
        MessengerHost later = open(MessengerHost.TCP);
        DraftKeeper normal = new DraftKeeper(dir);
        check.that(resume(normal, later) == null && typed(later, TEXT) && !normal.stored() && engineActions() == 0,
                "after a later Stop the unverified copy can still resume without sending", null);
        stop(later);
    }

    private static void identityChange(Check check, File dir, int kind, String label) throws Exception {
        keepOne(dir, TEXT);
        if (kind == DAMAGED) Files.write(new File(dir, "kept-draft").toPath(), new byte[]{1});
        byte[] original = record(dir);
        DraftKeeper keeper = new DraftKeeper(dir);
        MessengerHost host = open(MessengerHost.TCP);
        String reply = kind == LOCKED ? MessengerHostTest.status(false, "") : ONLINE;
        // The host rejects a conflicting report and locks the offer without changing the
        // accepted address. Exercise OTHER and DAMAGED independently with fault injection.
        if (kind == LOCKED) poll(host, reply.replace(OWN, STRANGER));
        else force(host, reply.replace(OWN, STRANGER));
        DraftKeeper.Shown old = ask(keeper, host);
        if (kind == LOCKED) poll(host, reply.replace(OWN, STRANGER));
        else force(host, reply.replace(OWN, STRANGER));
        boolean stillCurrent = keeper.current(host, old);
        if (kind == LOCKED) poll(host, reply.replace(OWN, NEXT));
        else force(host, reply.replace(OWN, NEXT));
        DraftKeeper.Shown fresh = ask(keeper, host);
        boolean changed = !keeper.current(host, old);
        String refusal = keeper.discard(host, old);
        check.that(old.kind == kind && fresh.kind == kind && stillCurrent && changed
                        && DraftKeeper.CHANGED.equals(refusal) && Arrays.equals(original, record(dir))
                        && keeper.discard(host, fresh) == null && !keeper.stored() && empty(host) && engineActions() == 0,
                label + " removal requires a fresh dialog after an identity change", refusal);
        stop(host);
        keeper.remove();
    }

    private static void roundTrip(Check check, File dir) throws Exception {
        keepOne(dir, TEXT);
        byte[] original = record(dir);
        DraftKeeper keeper = new DraftKeeper(dir);
        MessengerHost host = open(MessengerHost.TCP);
        DraftKeeper.Shown ready = ask(keeper, host);
        poll(host, ONLINE.replace(OWN, STRANGER));
        DraftKeeper.Shown old = ask(keeper, host);
        poll(host, ONLINE.replace(OWN, NEXT));
        poll(host, ONLINE.replace(OWN, STRANGER));
        check.that(old.kind == LOCKED && !keeper.current(host, old)
                        && DraftKeeper.CHANGED.equals(keeper.discard(host, old))
                        && Arrays.equals(original, record(dir)),
                "restoring an earlier conflict cannot revive consent to delete", null);
        poll(host, ONLINE);
        check.that(ready.kind == READY && !keeper.current(host, ready)
                        && DraftKeeper.CHANGED.equals(keeper.resume(host, ready))
                        && Arrays.equals(original, record(dir)) && empty(host)
                        && resume(keeper, host) == null && typed(host, TEXT) && engineActions() == 0,
                "after a conflict clears only a fresh dialog can resume the draft", null);
        stop(host);
        keeper.remove();
    }

    public static void main(String[] args) {
        try {
            Python.reply = action -> replies.getOrDefault(action, "{\"ok\":true}");
            Check check = new Check("DraftCleanup");
            File dir = folder();
            try {
                failedCleanup(check, dir);
                identityChange(check, dir, LOCKED, "locked draft");
                identityChange(check, dir, OTHER, "other identity");
                identityChange(check, dir, DAMAGED, "damaged draft");
                roundTrip(check, dir);
            } finally {
                wipe(dir);
            }
            check.done();
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
