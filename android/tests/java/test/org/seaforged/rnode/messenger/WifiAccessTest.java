package org.seaforged.rnode.messenger;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.ConnectivityManager.NetworkCallback;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

/** The test thread stands in for the main looper delivering Android's callbacks. */
public final class WifiAccessTest {
    private static final ConnectivityManager manager = ConnectivityManager.shared;
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static final Network approved = new Network(NetworkCapabilities.TRANSPORT_WIFI);
    private static final Network other = new Network(NetworkCapabilities.TRANSPORT_WIFI);
    private static int polls;

    private static WifiAccess monitor() {
        return new WifiAccess(new Context(), approved, main, () -> polls++);
    }

    private static void transitions() {
        WifiAccess watch = monitor();
        assert manager.callbacks.size() == 1 : "the approved hotspot needs a listener";
        NetworkCallback cb = manager.callbacks.get(0);
        cb.onBlockedStatusChanged(approved, false);
        cb.onBlockedStatusChanged(other, true);
        assert !watch.blocked() && Handler.posted.isEmpty() : "an initial status is not a recovery";
        cb.onBlockedStatusChanged(approved, true);
        cb.onBlockedStatusChanged(other, false);
        assert watch.blocked() && Handler.posted.isEmpty() : "only this network may unblock";
        cb.onBlockedStatusChanged(approved, false);
        cb.onBlockedStatusChanged(approved, false);
        assert !watch.blocked() && polls == 0 && Handler.posted.size() == 1 : "post one poll outside the callback";
        Handler.posted.remove().run();
        assert polls == 1;
        cb.onBlockedStatusChanged(approved, true);
        cb.onBlockedStatusChanged(approved, false);
        cb.onBlockedStatusChanged(approved, true);
        assert watch.blocked() && Handler.posted.isEmpty() : "a new block cancels a pending poll";
        cb.onLost(other);
        cb.onBlockedStatusChanged(approved, false);
        assert Handler.posted.size() == 1 : "an unrelated network loss leaves this listener alone";
        cb.onLost(approved);
        cb.onBlockedStatusChanged(approved, true);
        cb.onBlockedStatusChanged(approved, false);
        assert !watch.blocked() && Handler.posted.isEmpty() : "loss requires a new route approval";
        watch.stop();
        assert manager.callbacks.isEmpty();
    }

    private static void staleCallbacks() {
        WifiAccess old = monitor();
        NetworkCallback stale = manager.callbacks.get(0);
        stale.onBlockedStatusChanged(approved, true);
        stale.onBlockedStatusChanged(approved, false);
        Runnable queued = Handler.posted.element();
        old.stop();
        old.stop();
        assert manager.callbacks.isEmpty() && Handler.posted.isEmpty() : "stop releases both registrations";
        WifiAccess next = monitor();
        stale.onBlockedStatusChanged(approved, true);
        assert !old.blocked() && !next.blocked();
        stale.onBlockedStatusChanged(approved, false);
        queued.run();
        assert polls == 1 && Handler.posted.isEmpty() : "a stale callback must not poll the replacement";
        next.stop();
    }

    private static void fallback() {
        Build.VERSION.SDK_INT = 28;
        WifiAccess legacy = monitor();
        assert manager.callbacks.isEmpty() && !legacy.blocked() : "older devices keep normal status polling";
        legacy.stop();
        Build.VERSION.SDK_INT = 29;
        manager.denied = true;
        WifiAccess refused = monitor();
        assert manager.callbacks.isEmpty() && !refused.blocked();
        refused.stop();
        WifiAccess mailbox = new WifiAccess(new Context(), approved, main);
        assert !mailbox.uninterrupted() : "a failed registration cannot authorize a check";
        mailbox.stop();
        manager.denied = false;
        WifiAccess retry = monitor();
        assert manager.callbacks.size() == 1 : "API 29 supports blocked-status callbacks";
        retry.stop();
        assert manager.callbacks.isEmpty();
    }

    public static void main(String[] args) {
        transitions();
        staleCallbacks();
        fallback();
        System.out.println("Wi-Fi blocked status, callback ownership and fallback passed.");
    }
}
