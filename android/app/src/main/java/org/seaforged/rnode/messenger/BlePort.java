package org.seaforged.rnode.messenger;

import android.Manifest;
import android.annotation.SuppressLint;
import android.bluetooth.*;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.SystemClock;
import java.io.IOException;
import java.util.Arrays;
import java.util.UUID;

/**
 * One already-paired RNode UART. No discovery, pairing or implicit reconnect.
 * Only connect() and write() block. They run on worker threads, never in a GATT
 * callback. The callback thread does not call Python or wait for an operation.
 */
@SuppressLint("MissingPermission") // Gate all access in connect(). Handle revocation at each GATT call.
public final class BlePort extends BluetoothGattCallback {
    private static final UUID SERVICE = UUID.fromString("6e400001-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID RX = UUID.fromString("6e400002-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID TX = UUID.fromString("6e400003-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID CCC = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
    private enum Phase { LINK, DISCOVER, MTU, SUBSCRIBE, READY, WRITING, CLOSED }
    private Phase phase = Phase.LINK;
    private BluetoothGatt gatt;
    private BluetoothGattCharacteristic rx, tx;
    private final byte[] buffer = new byte[16384];
    private final Object writer = new Object();
    private int head, size, payload = 20;
    private String failure = "Bluetooth connection closed.";

    private BlePort() {}

    static BlePort connect(Context context, BluetoothDevice device) throws IOException {
        BlePort port = new BlePort();
        synchronized (port) {
            try {
                if (Build.VERSION.SDK_INT >= 31 && context.checkSelfPermission(
                        Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                    throw new IOException("Allow Nearby devices and select a paired RNode.");
                }
                BluetoothManager manager = context.getSystemService(BluetoothManager.class);
                BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
                if (adapter == null) throw new IOException("Bluetooth is unavailable on this device.");
                if (!adapter.isEnabled()) throw new IOException("Turn on Bluetooth and try again.");
                if (device.getBondState() != BluetoothDevice.BOND_BONDED) {
                    throw new IOException("Allow Nearby devices and select a paired RNode.");
                }
                port.gatt = device.connectGatt(context, false, port, BluetoothDevice.TRANSPORT_LE);
                if (port.gatt == null) throw new IOException("Android could not start Bluetooth LE.");
                port.awaitReady(23000);
                return port;
            } catch (RuntimeException | IOException e) {
                port.close();
                if (e instanceof IOException) throw (IOException)e;
                throw new IOException("Check Bluetooth and Nearby devices access.");
            }
        }
    }

    private void awaitReady(long timeout) throws IOException {
        long until = SystemClock.elapsedRealtime() + timeout;
        while (phase != Phase.READY && phase != Phase.CLOSED) {
            long left = until - SystemClock.elapsedRealtime();
            if (left <= 0) {
                fail("Bluetooth timed out. Check that the RNode is on and free.");
                break;
            }
            try {
                wait(left);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                fail("Bluetooth operation cancelled.");
            }
        }
        if (phase != Phase.READY) throw new IOException(failure);
    }

    private void fail(String reason) {
        failure = reason;
        close();
    }

    public synchronized void close() {
        if (phase == Phase.CLOSED) return;
        phase = Phase.CLOSED;
        notifyAll();
        BluetoothGatt old = gatt;
        gatt = null;
        head = size = 0;
        if (old != null) {
            try { old.disconnect(); } catch (RuntimeException ignored) {}
            try { old.close(); } catch (RuntimeException ignored) {}
        }
    }

    @Override public synchronized void onConnectionStateChange(BluetoothGatt source, int status, int state) {
        if (gatt != source) return;
        if (status != BluetoothGatt.GATT_SUCCESS || state == BluetoothProfile.STATE_DISCONNECTED) {
            fail("Bluetooth disconnected. Check range, pairing and other active clients.");
        } else if (phase == Phase.LINK && state == BluetoothProfile.STATE_CONNECTED) {
            phase = Phase.DISCOVER;
            try { if (source.discoverServices()) return; } catch (RuntimeException ignored) {}
            fail("Bluetooth service discovery could not start.");
        }
    }

    @Override public synchronized void onServicesDiscovered(BluetoothGatt source, int status) {
        if (gatt != source || phase != Phase.DISCOVER) return;
        try {
            BluetoothGattService service = source.getService(SERVICE);
            if (status == BluetoothGatt.GATT_SUCCESS && service != null) {
                rx = service.getCharacteristic(RX);
                tx = service.getCharacteristic(TX);
                if (rx != null && tx != null
                        && (rx.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE) != 0
                        && (tx.getProperties() & BluetoothGattCharacteristic.PROPERTY_NOTIFY) != 0) {
                    phase = Phase.MTU;
                    if (!source.requestMtu(517)) fail("Bluetooth packet size request failed. Reconnect the RNode.");
                    return;
                }
            }
        } catch (RuntimeException ignored) {}
        fail("No usable RNode Bluetooth UART. Select a paired RNode.");
    }

    @Override public synchronized void onMtuChanged(BluetoothGatt source, int mtu, int status) {
        if (gatt != source) return;
        if (status != BluetoothGatt.GATT_SUCCESS || mtu < 23 || mtu > 517) {
            fail("Bluetooth packet size could not be confirmed. Reconnect the RNode.");
            return;
        }
        // Android caps attribute values at 512, even with an ATT MTU of 517.
        payload = Math.min(mtu - 3, 512);
        if (phase == Phase.MTU) subscribe();
    }

    private void subscribe() {
        phase = Phase.SUBSCRIBE;
        try {
            BluetoothGattDescriptor ccc = tx.getDescriptor(CCC);
            if (ccc != null && gatt.setCharacteristicNotification(tx, true)) {
                byte[] enable = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE;
                if (Build.VERSION.SDK_INT >= 33) {
                    if (gatt.writeDescriptor(ccc, enable) == BluetoothStatusCodes.SUCCESS) return;
                } else if (ccc.setValue(enable) && gatt.writeDescriptor(ccc)) return;
            }
        } catch (RuntimeException ignored) {}
        fail("Could not request RNode notifications.");
    }

    @Override public synchronized void onDescriptorWrite(BluetoothGatt source, BluetoothGattDescriptor descriptor, int status) {
        if (gatt != source || phase != Phase.SUBSCRIBE || !CCC.equals(descriptor.getUuid())
                || descriptor.getCharacteristic() != tx) return;
        if (status != BluetoothGatt.GATT_SUCCESS) {
            fail("RNode notification request failed. Check the Bluetooth pairing.");
        } else {
            phase = Phase.READY;
            notifyAll();
        }
    }

    @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c) {
        if (Build.VERSION.SDK_INT < 33) accept(g, c, c.getValue());
    }

    @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c, byte[] data) {
        accept(g, c, data);
    }

    private synchronized void accept(BluetoothGatt source, BluetoothGattCharacteristic characteristic, byte[] bytes) {
        if (gatt != source || characteristic != tx || bytes == null || !isOpen()) return;
        if (bytes.length > buffer.length - size) {
            fail("Bluetooth receive buffer full. Restart the connection.");
            return;
        }
        for (byte b : bytes) buffer[(head + size++) % buffer.length] = b;
    }

    public synchronized boolean isOpen() { return phase == Phase.READY || phase == Phase.WRITING; }
    public synchronized int available() { return size; }

    public synchronized byte[] read(int count) {
        int n = Math.min(size, Math.max(count, 0));
        byte[] result = new byte[n];
        for (int i = 0; i < n; i++) result[i] = buffer[(head+i) % buffer.length];
        head = (head+n) % buffer.length;
        size -= n;
        return result;
    }

    public void write(byte[] bytes) throws IOException {
        // Keep an entire KISS frame indivisible while awaitReady releases the port monitor.
        synchronized (writer) {
            synchronized (this) {
                int offset = 0;
                while (offset < bytes.length) {
                    if (phase != Phase.READY) throw new IOException(failure);
                    int end = Math.min(bytes.length, offset + payload);
                    byte[] chunk = Arrays.copyOfRange(bytes, offset, end);
                    phase = Phase.WRITING;
                    boolean started;
                    try {
                        int mode = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT;
                        if (Build.VERSION.SDK_INT >= 33) {
                            started = gatt.writeCharacteristic(rx, chunk, mode) == BluetoothStatusCodes.SUCCESS;
                        } else {
                            rx.setWriteType(mode);
                            started = rx.setValue(chunk) && gatt.writeCharacteristic(rx);
                        }
                    } catch (RuntimeException e) { started = false; }
                    if (!started) fail("Bluetooth write could not start.");
                    awaitReady(5000);
                    offset = end;
                }
            }
        }
    }

    @Override public synchronized void onCharacteristicWrite(BluetoothGatt source, BluetoothGattCharacteristic c, int status) {
        if (gatt != source || phase != Phase.WRITING || c != rx) return;
        if (status != BluetoothGatt.GATT_SUCCESS) fail("RNode rejected a Bluetooth write.");
        else {
            phase = Phase.READY;
            notifyAll();
        }
    }
}
