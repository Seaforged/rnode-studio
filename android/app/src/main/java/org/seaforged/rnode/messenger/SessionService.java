package org.seaforged.rnode.messenger;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;

/**
 * Opt-in only. Keeps the process of an already running direct radio session in Android's foreground
 * service state while another app is on screen. The host may poll for recovery only after a
 * separate explicit opt-in. Android does not restart this service or restore either permission.
 */
public final class SessionService extends Service {
    static final String CHANNEL = "session";
    static final long MAX_AWAY_MS = 30 * 60 * 1000L;

    // Main thread only. One budget per opt-in, shared by rotations and trips
    // away from Messenger. The platform timeout also works if our poll stalls.
    private PowerManager.WakeLock cpu;
    private long remaining = MAX_AWAY_MS;
    private long since, sinceUptime, sleepGap;

    void inheritBudget(SessionService old) {
        old.releaseCpu();
        remaining = Math.min(remaining, old.remaining);
        sleepGap = old.sleepGap;
    }

    // Android may defer a timeout callback while suspended. Also enforce
    // elapsed time on the first scheduled access check after a suspension.
    void expireCpu() {
        if (cpu != null && SystemClock.elapsedRealtime() - since >= remaining) releaseCpu();
    }

    boolean holdWhileAway() {
        if (cpu != null || remaining == 0) return true;
        try {
            PowerManager manager = getSystemService(PowerManager.class);
            if (manager == null) return false;
            since = SystemClock.elapsedRealtime();
            sinceUptime = SystemClock.uptimeMillis();
            cpu = manager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "RNodeMessenger:RadioSession");
            cpu.setReferenceCounted(false);
            cpu.acquire(remaining);
            if (cpu.isHeld()) return true;
        } catch (RuntimeException refused) {
            // A failed acquisition must never leave retries authorized.
        }
        releaseCpu();
        return false;
    }

    void releaseCpu() {
        PowerManager.WakeLock lock = cpu;
        if (lock == null) return;
        cpu = null;
        long elapsed = Math.max(0, SystemClock.elapsedRealtime() - since);
        long awake = SystemClock.uptimeMillis() - sinceUptime;
        remaining = Math.max(0, remaining - elapsed);
        sleepGap += Math.max(0, elapsed - awake);
        // A timeout may have released the non-reference-counted lock already.
        if (lock.isHeld()) lock.release();
    }

    long remainingMs() { return remaining; } // Queried on screen, after release.
    long sleepGapMs() { return sleepGap; }

    /** Check system, runtime and channel permissions. A failed check grants nothing. */
    static String hidden(Context context) {
        try {
            NotificationManager manager = context.getSystemService(NotificationManager.class);
            NotificationChannel channel = manager == null ? null : manager.getNotificationChannel(CHANNEL);
            boolean shown = manager != null && manager.areNotificationsEnabled()
                    && (channel == null || channel.getImportance() != NotificationManager.IMPORTANCE_NONE)
                    && (Build.VERSION.SDK_INT < 33 || context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                        == PackageManager.PERMISSION_GRANTED);
            return shown ? null : "Allow notifications for RNode Messenger in Android settings first.";
        } catch (RuntimeException refused) {
            return "Could not check Android notification settings.";
        }
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        // The Direct manifest declares no service. A start that arrives anyway ends before any notification.
        if (BuildConfig.DIRECT) {
            stopSelf();
            return START_NOT_STICKY;
        }
        MessengerHost app = (MessengerHost) getApplication();
        // A late or restarted request finds no opted-in session. It ends without a notification.
        String why = app.keepRunning ? app.backgroundIssue() : null;
        if (why == null && app.keepRunning) why = hidden(this);
        if (why == null && app.keepRunning) {
            try {
                NotificationManager manager = getSystemService(NotificationManager.class);
                NotificationChannel channel = new NotificationChannel(CHANNEL, "Background radio session",
                        NotificationManager.IMPORTANCE_LOW);
                channel.setShowBadge(false);
                manager.createNotificationChannel(channel);
                Notification.Builder note = new Notification.Builder(this, CHANNEL)
                        .setSmallIcon(R.drawable.ic_session)
                        // Generic even on the lock screen. Never claim the link is healthy.
                        .setContentTitle("Messenger is running")
                        .setContentText("Up to 30 min of CPU wake time. Open to check the radio.")
                        .setCategory(Notification.CATEGORY_SERVICE)
                        .setOngoing(true);
                // The launcher entry, as from the home screen. A locked phone still asks to unlock.
                Intent open = getPackageManager().getLaunchIntentForPackage(getPackageName());
                if (open != null) note.setContentIntent(PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE));
                if (Build.VERSION.SDK_INT >= 29) {
                    startForeground(1, note.build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
                } else {
                    startForeground(1, note.build());
                }
            } catch (RuntimeException refused) {
                // Fail closed, as a plain started service: a background start or, from Android 14,
                // a missing type prerequisite. Never retried.
                why = "Android did not allow it.";
            }
            if (why == null) {
                app.promoted(this);
                return START_NOT_STICKY;
            }
        }
        stopSelf();
        if (why != null) {
            app.endBackground(why);
            if (app.listener != null) app.listener.changed("background");
        }
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        releaseCpu();
        ((MessengerHost) getApplication()).serviceEnded(this);
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
