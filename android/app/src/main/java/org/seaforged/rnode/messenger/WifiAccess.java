package org.seaforged.rnode.messenger;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Build;
import android.os.Handler;
import android.os.PowerManager;

/**
 * Passive access hints for one approved connection. The host still owns consent, route checks
 * and retry limits. Construction, callbacks and stop run on main. The worker may read blocked().
 */
final class WifiAccess {
    private final Handler main;
    private final Runnable resume;
    private ConnectivityManager manager;
    private ConnectivityManager.NetworkCallback callback;
    private boolean retired;
    private volatile boolean blocked, idleObserved, interrupted;
    private int blocks;

    // A mailbox check never resumes. API 26-28 reports network loss only,
    // so the host also keeps checking the approved route and radio heartbeat.
    WifiAccess(Context context, Network approved, Handler main) {
        this(context, approved, main, null);
    }

    WifiAccess(Context context, Network approved, Handler main, Runnable onUnblocked) {
        this.main = main;
        resume = () -> {
            if (!retired && !blocked && onUnblocked != null) onUnblocked.run();
        };
        if (approved == null || (Build.VERSION.SDK_INT < 29 && onUnblocked != null)) return;
        try {
            manager = context.getSystemService(ConnectivityManager.class);
            if (manager == null) return;
            // A local RNode hotspot need not provide Internet or be the default network.
            NetworkRequest wifi = new NetworkRequest.Builder()
                    .addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build();
            callback = new ConnectivityManager.NetworkCallback() {
                @Override public void onBlockedStatusChanged(Network network, boolean nowBlocked) {
                    if (retired || !approved.equals(network) || blocked == nowBlocked) return;
                    if (nowBlocked) interrupted = true;
                    blocked = nowBlocked;
                    if (nowBlocked) blocks++;
                    // Never query connectivity synchronously from Android's callback.
                    if (nowBlocked) main.removeCallbacks(resume);
                    else if (onUnblocked != null) main.post(resume);
                }

                @Override public void onLost(Network network) {
                    if (approved.equals(network)) retire();
                }
            };
            manager.registerNetworkCallback(wifi, callback, main);
        } catch (RuntimeException unavailable) {
            // No permission or callback capacity. Keep the existing route checks and status timer.
            callback = null;
            retire();
        }
    }

    boolean blocked() { return blocked; }

    boolean uninterrupted() { return callback != null && !interrupted; }

    int blocks() { return blocks; }

    boolean idleObserved() { return idleObserved; }

    // A local-only hotspot can get no blocked-status callback while the OS suspends
    // this app. Sample active restrictions on existing retry checks, without waking
    // the handset or treating a dark screen as proof of an idle restriction.
    boolean idleRestricted(Context context) {
        try {
            PowerManager power = context.getSystemService(PowerManager.class);
            if (power == null || !(power.isDeviceIdleMode()
                    || (Build.VERSION.SDK_INT >= 33 && power.isDeviceLightIdleMode()))) return false;
            if (power.isIgnoringBatteryOptimizations(context.getPackageName())) return false;
            idleObserved = true;
            return true;
        } catch (RuntimeException unavailable) {
            // No new permission or routing decision. The callback and all route checks still apply.
            return false;
        }
    }

    private void retire() {
        interrupted = true;
        retired = true;
        blocked = false;
        main.removeCallbacks(resume);
    }

    void stop() {
        retire();
        if (callback == null) return;
        try {
            manager.unregisterNetworkCallback(callback);
        } catch (RuntimeException unavailable) {
            // Late callbacks remain inert even if Android cannot unregister this listener.
        }
        callback = null;
    }
}
