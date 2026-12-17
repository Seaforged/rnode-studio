package android.bluetooth;

import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

public class BluetoothGattService {
    final Map<UUID, BluetoothGattCharacteristic> chars = new HashMap<>();
    public void add(BluetoothGattCharacteristic c) { chars.put(c.uuid, c); }
    public BluetoothGattCharacteristic getCharacteristic(UUID u) { return chars.get(u); }
}
