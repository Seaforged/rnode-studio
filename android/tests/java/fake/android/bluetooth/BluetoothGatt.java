package android.bluetooth;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** JVM test fake. Callbacks arrive later on one other thread, like Android's binder thread. Peer scripts the RNode side. */
public class BluetoothGatt {
    public static final int GATT_SUCCESS = 0, GATT_WRITE_NOT_PERMITTED = 3, GATT_FAILURE = 257;

    public static final class Peer {
        public final ExecutorService thread = Executors.newSingleThreadExecutor(runnable -> {
            Thread worker = new Thread(runnable);
            worker.setDaemon(true);
            return worker;
        });
        public int descriptorStatus = GATT_SUCCESS, writeStatus = GATT_SUCCESS;
        public int linkStatus = GATT_SUCCESS, discoverStatus = GATT_SUCCESS, mtu = 517, mtuStatus = GATT_SUCCESS;
        // Optionally disconnect the first GATT before discovery. Later GATTs use the normal link script.
        public int firstDisconnectStatus = -1, linkState = BluetoothProfile.STATE_CONNECTED;
        public int simulatedFirstLinkMs, disconnectDuringDiscovery = -1;
        public Runnable afterDescriptor;
        public boolean mtuStarts = true;
        public int simulatedSubscribeMs, simulatedSetupMs, descriptorWrites;
        public boolean omitDescriptorCallback;
        public int simulatedWriteMs;
        public boolean omitWriteCallback;
        public boolean dropAfterWriteRejection;
        public boolean disconnectDuringWrite;
        public int disconnectOnWrite;
        public int disconnectState = BluetoothProfile.STATE_DISCONNECTED;
        public int disconnectDelayMs;
        public BluetoothGattService service;
        public BluetoothGattCharacteristic rx, tx;
        public BluetoothGatt first, last;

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
    public int discoveries;
    public final long dialedAt = android.os.SystemClock.elapsedRealtime();
    public long closedAt;
    public boolean disconnected, closed;

    BluetoothGatt(BluetoothGattCallback callback, Peer peer) {
        this.callback = callback;
        this.peer = peer;
        if (peer.first == null) peer.first = this;
        peer.last = this;
    }

    void later(Runnable r) { peer.thread.execute(r); }

    public boolean discoverServices() {
        discoveries++;
        if (peer.disconnectDuringDiscovery >= 0)
            later(() -> callback.onConnectionStateChange(this, peer.disconnectDuringDiscovery, BluetoothProfile.STATE_DISCONNECTED));
        else later(() -> callback.onServicesDiscovered(this, peer.discoverStatus));
        return true;
    }
    public BluetoothGattService getService(UUID u) { return peer.service; }

    public boolean requestMtu(int mtu) {
        mtuRequested = mtu;
        if (!peer.mtuStarts) return false;
        later(() -> callback.onMtuChanged(this, peer.mtu, peer.mtuStatus));
        return true;
    }

    public boolean setCharacteristicNotification(BluetoothGattCharacteristic c, boolean on) {
        android.os.SystemClock.offset += peer.simulatedSubscribeMs;
        return true;
    }

    public int writeDescriptor(BluetoothGattDescriptor d, byte[] v) {
        peer.descriptorWrites++;
        if (!peer.omitDescriptorCallback) later(() -> {
            synchronized (callback) {
                android.os.SystemClock.offset += peer.simulatedSetupMs;
                callback.onDescriptorWrite(this, d, peer.descriptorStatus);
                // Before the waiting worker can reacquire the monitor to adopt the port.
                if (peer.afterDescriptor != null) peer.afterDescriptor.run();
            }
        });
        return BluetoothStatusCodes.SUCCESS;
    }

    public boolean writeDescriptor(BluetoothGattDescriptor d) { writeDescriptor(d, d.value); return true; }

    public int writeCharacteristic(BluetoothGattCharacteristic c, byte[] v, int type) {
        synchronized (writes) { writes.add(v.clone()); }
        if (v.length > 512) throw new IllegalArgumentException("Android GATT attribute too long");
        later(() -> {
            if (peer.omitWriteCallback) {
                // The writer holds this monitor until it has armed its deadline
                // and entered wait(). Advance the fake clock, then wake it
                // without reporting a successful write or a disconnected link.
                synchronized (callback) {
                    android.os.SystemClock.offset += peer.simulatedWriteMs;
                    callback.notifyAll();
                }
                return;
            }
            synchronized (callback) {
                // Advance only after the writer has armed its timeout and released the monitor.
                android.os.SystemClock.offset += peer.simulatedWriteMs;
                if (peer.disconnectDuringWrite || peer.disconnectOnWrite == writes.size()) {
                    callback.onConnectionStateChange(this, peer.writeStatus, peer.disconnectState);
                } else {
                    callback.onCharacteristicWrite(this, c, peer.writeStatus);
                }
            }
            if (peer.disconnectDelayMs > 0) {
                try { Thread.sleep(peer.disconnectDelayMs); }
                catch (InterruptedException e) { Thread.currentThread().interrupt(); }
            }
        });
        // Same single-thread executor, separate callbacks in FIFO order.
        // The disconnect cannot run until the rejected-write callback returns.
        if (peer.dropAfterWriteRejection && peer.writeStatus != GATT_SUCCESS) drop();
        return BluetoothStatusCodes.SUCCESS;
    }

    public boolean writeCharacteristic(BluetoothGattCharacteristic c) { writeCharacteristic(c, c.value, 0); return true; }

    /** The RNode or the radio link drops. */
    public void drop() { later(() -> callback.onConnectionStateChange(this, GATT_SUCCESS, BluetoothProfile.STATE_DISCONNECTED)); }
    public void lateConnected() { later(() -> callback.onConnectionStateChange(this, GATT_SUCCESS, BluetoothProfile.STATE_CONNECTED)); }

    public void disconnect() { disconnected = true; }
    public void close() { closed = true; closedAt = android.os.SystemClock.elapsedRealtime(); }
}
