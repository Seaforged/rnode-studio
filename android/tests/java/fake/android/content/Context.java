package android.content;

import android.bluetooth.BluetoothManager;
import android.content.pm.PackageManager;

/** JVM test fake: one switch for the Nearby devices grant, one Bluetooth manager. */
public class Context {
    public boolean nearbyGranted = true;
    public final BluetoothManager bluetooth = new BluetoothManager();

    public int checkSelfPermission(String permission) {
        return nearbyGranted ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
    }

    @SuppressWarnings("unchecked")
    public <T> T getSystemService(Class<T> kind) {
        return kind == BluetoothManager.class ? (T) bluetooth : null;
    }
}
