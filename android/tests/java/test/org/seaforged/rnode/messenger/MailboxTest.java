package org.seaforged.rnode.messenger;

import static org.seaforged.rnode.messenger.MessengerHostTest.*;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import com.chaquo.python.Python;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

/** No Android radio or remote node. Real host and worker, scripted interpreter. */
public final class MailboxTest {
    private static final String NODE = "abcdef00000000000000000000abcdef";
    // As mailbox_api._reply writes it: seven fields.
    private static final String VERIFIED = "{\"ok\":true,\"status\":\"verified\",\"listed\":1,\"requested\":1,"
            + "\"verified\":1,\"cleanup_attempted\":1,\"more\":false}";

    private static void wifiGrant() throws Exception {
        ConnectivityManager manager = ConnectivityManager.shared;
        String online = status(true, "");
        Python.reply = action -> online;
        MessengerHost host = session(MessengerHost.WIFI, online);
        String profile = host.state.optString("address");
        Network approved = manager.networks.get(0);
        Network other = new Network(NetworkCapabilities.TRANSPORT_WIFI);
        assert manager.callbacks.isEmpty() : "no background retry grant";
        ConnectivityManager.NetworkCallback stale = null;
        for (String event : new String[]{"lost", "blocked", "cancel", "unrelated"}) {
            Build.VERSION.SDK_INT = event.equals("lost") ? 26 : 34;
            CountDownLatch entered = new CountDownLatch(1), release = new CountDownLatch(1);
            Python.reply = action -> {
                if (!action.equals("check")) return online;
                entered.countDown();
                try { assert release.await(5, TimeUnit.SECONDS); }
                catch (InterruptedException e) { throw new AssertionError(e); }
                return VERIFIED;
            };
            boolean removal = !event.equals("blocked");
            assert host.checkMailbox(host.listener, profile, PEER, NODE, removal, false, 0) == null;
            assert entered.await(5, TimeUnit.SECONDS);
            assert manager.callbacks.size() == 1 : "foreground check owns one listener";
            ConnectivityManager.NetworkCallback callback = manager.callbacks.get(0);
            if (stale != null) stale.onLost(approved);
            callback.onLost(other);
            callback.onBlockedStatusChanged(other, true);
            if (event.equals("lost")) callback.onLost(approved);
            if (event.equals("blocked")) {
                callback.onBlockedStatusChanged(approved, true);
                callback.onBlockedStatusChanged(approved, false);
            }
            if (event.equals("cancel")) {
                host.cancelMailbox();
                assert manager.callbacks.isEmpty();
            }
            release.countDown();
            settle();
            assert (host.mailboxResult != null) == event.equals("unrelated") : event;
            String report = MailboxText.summary(host.mailboxResult, removal);
            if (event.equals("lost")) {
                assert report.contains("interrupted") && report.contains("Deletion is unconfirmed");
                assert !report.contains("Removal attempted") && !report.contains("Verified");
                assert !report.contains("No removal requested");
            }
            if (event.equals("blocked")) assert !report.contains("Deletion");
            if (event.equals("unrelated")) assert report.contains("Removal attempted for 1");
            assert manager.callbacks.isEmpty() : "listener released after worker completion";
            assert host.acknowledgeMailbox(host.listener, host.mailboxOutcome);
            settle(); // normal foreground status refresh
            stale = callback;
        }
    }

    private static void run() throws Exception {
        String online = status(true, "");
        Python.reply = action -> action.equals("check") ? VERIFIED : online;
        MessengerHost host = session(MessengerHost.TCP, online);
        String profile = host.state.optString("address");
        assert MailboxText.valid(profile, PEER, NODE);
        assert !MailboxText.valid(profile, PEER, NODE + "0");
        assert !MailboxText.valid(profile, PEER, PEER);
        assert !MailboxText.valid(profile, profile, NODE);
        assert !MailboxText.valid(profile, NODE, profile);
        assert count("mailbox_api.") == 0;
        assert host.checkMailbox(host.listener, profile, PEER, NODE, false, false, 1) != null;
        assert host.checkMailbox(null, profile, PEER, NODE, false, false, 0) != null;
        host.foreground = false;
        assert host.checkMailbox(host.listener, profile, PEER, NODE, false, false, 0) != null;
        host.foreground = true;
        host.draft = DRAFT;
        host.error = "uncertain";
        assert host.checkMailbox(host.listener, profile, PEER, NODE, true, false, 0) == null;
        assert host.busy && host.checkingMailbox();
        assert host.checkMailbox(host.listener, profile, PEER, NODE, true, false, 0) != null;
        settle();
        assert !host.busy && !host.checkingMailbox();
        assert MailboxText.summary(host.mailboxResult, true).contains("Deletion is unconfirmed");
        assert host.acknowledgeMailbox(host.listener, host.mailboxOutcome);
        String failedSave = MailboxText.summary(new JSONObject(
                "{\"ok\":false,\"status\":\"save_unconfirmed\",\"listed\":2,\"requested\":2,\"verified\":1,"
                + "\"cleanup_attempted\":0,\"more\":false}"), true);
        assert failedSave.contains("No removal was requested") && failedSave.contains("reopen Messenger");
        assert !failedSave.contains("Verified");
        settle();
        assert host.error.equals("uncertain") && host.draft.equals(DRAFT);
        assert count("mailbox_api.check") == 1;
        assert count("messenger.send") + count("messenger.announce") == 0;
        // The engine skips an item it could not fetch or verify. It does not say whose item that was.
        for (int verified : new int[]{0, 1}) {
            String partial = MailboxText.summary(new JSONObject("{\"ok\":true,\"status\":\"partial\",\"listed\":2,\"requested\":2,"
                    + "\"verified\":" + verified + ",\"cleanup_attempted\":0,\"more\":false}"), false);
            assert partial.contains("Verified " + verified + " of 2 requested.")
                    && partial.contains("Other requested items were unavailable or could not be verified.")
                    && partial.contains("No removal requested for unverified items.") && !partial.contains("another sender") : partial;
        }
        assert MailboxText.summary(new JSONObject("{\"ok\":true,\"status\":\"partial\",\"listed\":2,\"requested\":2,"
                + "\"verified\":0,\"cleanup_attempted\":0,\"more\":false}"), true).contains("No removal requested");
        assert MailboxText.summary(null, false).contains("interrupted");

        // A completed status that has not repainted the UI already rules out the tap.
        Python.reply = action -> action.equals("status") ? status(false, "") : VERIFIED;
        host.poll();
        assert host.checkMailbox(host.listener, profile, PEER, NODE, false, false, 0) == null;
        settle();
        settle();
        assert host.mailboxResult == null && count("mailbox_api.check") == 1;
        assert host.acknowledgeMailbox(host.listener, host.mailboxOutcome);
        settle();
        Python.reply = action -> online;
        poll(host, online);
        CountDownLatch entered = new CountDownLatch(1), release = new CountDownLatch(1);
        Python.reply = action -> {
            if (!action.equals("check")) return online;
            entered.countDown();
            try { assert release.await(5, TimeUnit.SECONDS); }
            catch (InterruptedException e) { throw new AssertionError(e); }
            return VERIFIED;
        };
        assert host.checkMailbox(host.listener, profile, PEER, NODE, false, false, 0) == null;
        assert entered.await(5, TimeUnit.SECONDS);
        host.cancelMailbox();
        host.foreground = false;
        release.countDown();
        settle();
        assert host.mailboxResult == null && !host.busy && !host.checkingMailbox();
        host.foreground = true;
        assert host.acknowledgeMailbox(host.listener, host.mailboxOutcome);
        assert host.checkMailbox(host.listener, profile, PEER, NODE, false, false, 0) == null;
        host.stop();
        settle();
        assert host.stopping && host.busy && host.mailboxResult == null;
        settle();
        assert host.stopping && !host.busy && host.state == null;
        wifiGrant();
        System.out.println("PASS explicit mailbox grant, duplicate tap, stale state, cancellation and Stop");
    }

    public static void main(String[] args) {
        try { run(); }
        catch (Throwable ex) { ex.printStackTrace(); System.exit(1); }
        System.exit(0);
    }
}
