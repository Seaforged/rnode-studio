package android.bluetooth;

import java.util.UUID;

public class BluetoothGattDescriptor {
    public static final byte[] ENABLE_NOTIFICATION_VALUE = {1, 0};
    final UUID uuid;
    BluetoothGattCharacteristic owner;
    byte[] value;
    public BluetoothGattDescriptor(UUID uuid) { this.uuid = uuid; }
    public UUID getUuid() { return uuid; }
    public BluetoothGattCharacteristic getCharacteristic() { return owner; }
    public boolean setValue(byte[] v) { value = v; return true; }
}
