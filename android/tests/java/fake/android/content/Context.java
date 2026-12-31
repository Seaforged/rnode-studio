package android.content;

import android.app.NotificationManager;
import android.bluetooth.BluetoothManager;
import android.content.pm.PackageManager;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;

/** JVM test fake: one switch for the Nearby devices grant, one Bluetooth manager, the networks, a service log. */
public class Context {
    /** Service requests from every context in order: "start" or "stop" and the class name. */
    public static final List<String> services = new CopyOnWriteArrayList<>();
    /** When set, startService throws it, as Android does for a start it does not allow. */
    public static RuntimeException refuseStart;
    public boolean nearbyGranted = true;
    public final Set<String> denied = new HashSet<>();
    public final BluetoothManager bluetooth = new BluetoothManager();
    public final android.os.PowerManager power = new android.os.PowerManager();

    public int checkSelfPermission(String permission) {
        return nearbyGranted && !denied.contains(permission)
                ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
    }

    @SuppressWarnings("unchecked")
    public <T> T getSystemService(Class<T> kind) {
        if (kind == android.os.PowerManager.class) return (T) power;
        if (kind == NotificationManager.class) return (T) NotificationManager.shared;
        if (kind == android.net.ConnectivityManager.class) return (T) android.net.ConnectivityManager.shared;
        return kind == BluetoothManager.class ? (T) bluetooth : null;
    }

    public void startService(Intent service) {
        if (refuseStart != null) throw refuseStart;
        services.add("start " + service.component);
    }

    public boolean stopService(Intent service) { return services.add("stop " + service.component); }
    public String getPackageName() { return "org.seaforged.rnode.messenger"; }
    public PackageManager getPackageManager() { return new PackageManager() {}; }
}
