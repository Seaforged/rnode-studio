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
        if (!context.getSystemService(BluetoothManager.class).getAdapter().isEnabled()) return null;
        BluetoothGatt gatt = new BluetoothGatt(callback, peer);
        gatt.later(() -> callback.onConnectionStateChange(gatt, peer.linkStatus, BluetoothProfile.STATE_CONNECTED));
        return gatt;
    }
}
