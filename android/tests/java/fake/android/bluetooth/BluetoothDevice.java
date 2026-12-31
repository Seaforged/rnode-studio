package android.bluetooth;

import android.content.Context;

/** JVM test fake. connectGatt returns null while Bluetooth is off, as Android does when its GATT service is unavailable. */
public class BluetoothDevice {
    public static final int BOND_NONE = 10, BOND_BONDED = 12, TRANSPORT_LE = 2;
    public int bond = BOND_BONDED;
    public int connectCalls;
    public final BluetoothGatt.Peer peer;
    public BluetoothDevice(BluetoothGatt.Peer peer) { this.peer = peer; }
    public int getBondState() { return bond; }

    public BluetoothGatt connectGatt(Context context, boolean auto, BluetoothGattCallback callback, int transport) {
        connectCalls++;
        if (auto || transport != TRANSPORT_LE) throw new AssertionError("Expected an explicit LE connection");
        if (!context.getSystemService(BluetoothManager.class).getAdapter().isEnabled()) return null;
        BluetoothGatt gatt = new BluetoothGatt(callback, peer);
        boolean first = peer.first == gatt;
        boolean failed = first && peer.firstDisconnectStatus >= 0;
        int status = failed ? peer.firstDisconnectStatus : peer.linkStatus;
        int state = failed ? BluetoothProfile.STATE_DISCONNECTED : peer.linkState;
        gatt.later(() -> {
            synchronized (callback) {
                if (first) android.os.SystemClock.offset += peer.simulatedFirstLinkMs;
                callback.onConnectionStateChange(gatt, status, state);
            }
        });
        return gatt;
    }
}
