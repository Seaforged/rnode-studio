package android.content.pm;

import android.content.Intent;

public abstract class PackageManager {
    public static final int PERMISSION_GRANTED = 0, PERMISSION_DENIED = -1;

    public Intent getLaunchIntentForPackage(String name) {
        Intent launcher = new Intent();
        launcher.component = "launcher " + name;
        return launcher;
    }
}
