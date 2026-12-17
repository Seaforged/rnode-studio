package android.bluetooth;

import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

public class BluetoothGattCharacteristic {
    public static final int PROPERTY_WRITE = 8, PROPERTY_NOTIFY = 16, WRITE_TYPE_DEFAULT = 2;
    final UUID uuid;
    final int properties;
    final Map<UUID, BluetoothGattDescriptor> descriptors = new HashMap<>();
    byte[] value;
    public BluetoothGattCharacteristic(UUID uuid, int properties) { this.uuid = uuid; this.properties = properties; }
    public void add(BluetoothGattDescriptor d) { d.owner = this; descriptors.put(d.uuid, d); }
    public UUID getUuid() { return uuid; }
    public int getProperties() { return properties; }
    public BluetoothGattDescriptor getDescriptor(UUID u) { return descriptors.get(u); }
    public void setWriteType(int type) {}
    public boolean setValue(byte[] v) { value = v; return true; }
    public byte[] getValue() { return value; }
}
