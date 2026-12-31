package org.seaforged.rnode.messenger;

/** The calls MainActivity.onResume and onPause make on the host. Keep both in step with the Activity. */
final class Lifecycle {
    static void resume(MessengerHost app, MessengerHost.Listener activity) {
        app.listener = activity;
        app.foreground = true;
        app.checkAccess();
        activity.changed("resume");
    }

    static void pause(MessengerHost app, MessengerHost.Listener activity) {
        if (app.listener == activity) {
            app.pauseSetup();
            app.listener = null;
            app.watchAccess();
        }
    }
}
