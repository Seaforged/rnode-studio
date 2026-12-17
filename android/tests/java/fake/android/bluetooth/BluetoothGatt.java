package android.bluetooth;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** JVM test fake. Callbacks arrive later on one other thread, like Android's binder thread. Peer scripts the RNode side. */
public class BluetoothGatt {
    public static final int GATT_SUCCESS = 0, GATT_FAILURE = 257;

    public static final class Peer {
        public final ExecutorService thread = Executors.newSingleThreadExecutor(runnable -> {
            Thread worker = new Thread(runnable);
            worker.setDaemon(true);
            return worker;
        });
        public int descriptorStatus = GATT_SUCCESS, writeStatus = GATT_SUCCESS;
        public int linkStatus = GATT_SUCCESS, discoverStatus = GATT_SUCCESS, mtu = 517, mtuStatus = GATT_SUCCESS;
        public boolean mtuStarts = true;
        public BluetoothGattService service;
        public BluetoothGattCharacteristic rx, tx;
        public BluetoothGatt last;

        /** A Nordic UART service with the RNode's write and notify characteristics. */
        public Peer uart() {
            service = new BluetoothGattService();
            rx = new BluetoothGattCharacteristic(UUID.fromString("6e400002-b5a3-f393-e0a9-e50e24dcca9e"), BluetoothGattCharacteristic.PROPERTY_WRITE);
            tx = new BluetoothGattCharacteristic(UUID.fromString("6e400003-b5a3-f393-e0a9-e50e24dcca9e"), BluetoothGattCharacteristic.PROPERTY_NOTIFY);
            tx.add(new BluetoothGattDescriptor(UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")));
            service.add(rx);
            service.add(tx);
            return this;
        }
    }

    final BluetoothGattCallback callback;
    final Peer peer;
    public final List<byte[]> writes = new ArrayList<>();
    public int mtuRequested = -1;
    public boolean disconnected, closed;

    BluetoothGatt(BluetoothGattCallback callback, Peer peer) {
        this.callback = callback;
        this.peer = peer;
        peer.last = this;
    }

    void later(Runnable r) { peer.thread.execute(r); }

    public boolean discoverServices() { later(() -> callback.onServicesDiscovered(this, peer.discoverStatus)); return true; }
    public BluetoothGattService getService(UUID u) { return peer.service; }

    public boolean requestMtu(int mtu) {
        mtuRequested = mtu;
        if (!peer.mtuStarts) return false;
        later(() -> callback.onMtuChanged(this, peer.mtu, peer.mtuStatus));
        return true;
    }

    public boolean setCharacteristicNotification(BluetoothGattCharacteristic c, boolean on) { return true; }

    public int writeDescriptor(BluetoothGattDescriptor d, byte[] v) {
        later(() -> callback.onDescriptorWrite(this, d, peer.descriptorStatus));
        return BluetoothStatusCodes.SUCCESS;
    }

    public boolean writeDescriptor(BluetoothGattDescriptor d) { writeDescriptor(d, d.value); return true; }

    public int writeCharacteristic(BluetoothGattCharacteristic c, byte[] v, int type) {
        synchronized (writes) { writes.add(v.clone()); }
        if (v.length > 512) throw new IllegalArgumentException("Android GATT attribute too long");
        later(() -> callback.onCharacteristicWrite(this, c, peer.writeStatus));
        return BluetoothStatusCodes.SUCCESS;
    }

    public boolean writeCharacteristic(BluetoothGattCharacteristic c) { writeCharacteristic(c, c.value, 0); return true; }

    /** The RNode or the radio link drops. */
    public void drop() { later(() -> callback.onConnectionStateChange(this, GATT_SUCCESS, BluetoothProfile.STATE_DISCONNECTED)); }

    public void disconnect() { disconnected = true; }
    public void close() { closed = true; }
}
