package android.app;

import android.content.Intent;

/** JVM test fake: records promotion and self-stop. The test assigns the application. */
public abstract class Service extends android.content.Context {
    public static final int START_NOT_STICKY = 2;
    public Application application;
    /** When set, startForeground throws it, as Android does when it refuses the promotion. */
    public RuntimeException refuseForeground;
    public Notification foreground;
    public int foregroundType = -1;
    public boolean stopped;

    public final Application getApplication() { return application; }
    public final void startForeground(int id, Notification notification) { promote(notification, 0); }
    public final void startForeground(int id, Notification notification, int type) { promote(notification, type); }
    public final void stopSelf() { stopped = true; }
    public void onDestroy() {}
    public abstract int onStartCommand(Intent intent, int flags, int startId);
    public abstract android.os.IBinder onBind(Intent intent);

    private void promote(Notification notification, int type) {
        if (refuseForeground != null) throw refuseForeground;
        foreground = notification;
        foregroundType = type;
    }
}
