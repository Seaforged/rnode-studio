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
import java.util.function.BooleanSupplier;

/**
 * One already-paired RNode UART. No scanning, pairing or implicit reconnect.
 * Only connect() and write() block. They run on worker threads, never in a GATT
 * callback. The callback thread does not call Python or wait for an operation.
 */
@SuppressLint("MissingPermission") // Gate all access in connect(). Handle revocation at each GATT call.
public final class BlePort extends BluetoothGattCallback {
    private static final long CONNECT_TIMEOUT_MS = 23000;
    private static final long START_RETRY_MS = 1200;
    private static final int GATT_ERROR_133 = 133;
    private static final UUID SERVICE = UUID.fromString("6e400001-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID RX = UUID.fromString("6e400002-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID TX = UUID.fromString("6e400003-b5a3-f393-e0a9-e50e24dcca9e");
    private static final UUID CCC = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");
    private enum Phase { LINK, DISCOVER, MTU, SUBSCRIBE, READY, WRITING, WRITE_FAILED, CLOSED }
    private Phase phase = Phase.LINK;
    private BluetoothGatt gatt;
    private BluetoothGattCharacteristic rx, tx;
    private final byte[] buffer = new byte[16384];
    // One complete local KISS DETECT, never a chunk of a DATA write.
    private static final byte[] DETECT = {(byte)0xc0, 0x08, 0x73, (byte)0xc0};
    private final Object writer = new Object();
    private int head, size, payload = 20;
    private boolean dropped;
    // Latched only for the current GATT on a confirmed disconnect between frames.
    private boolean disconnectedWhileReady;
    // Retain only this specific callback result for the startup report after close.
    private boolean writeNotPermitted;
    private boolean heartbeatTimedOut;
    private boolean writingHeartbeat;
    private boolean writingLookup;
    private boolean disconnectedDuringLookup;
    private long frameDeadline;
    private long lookupWriteDeadline;
    private long lossDeadline;
    // Only used while establishing a connection. A live UART
    // retains its normal independent frame and heartbeat timeouts.
    private long setupUntil = Long.MAX_VALUE;
    private boolean unavailable;
    private boolean failedBeforeDiscovery;
    // Recovery retries these silently, so only a start ever shows the words.
    static final class LinkUnavailable extends IOException {
        final boolean startup133;
        LinkUnavailable(String message) { this(message, false); }
        LinkUnavailable(String message, boolean startup133) {
            super(message);
            this.startup133 = startup133;
        }
    }
    private String failure = "Bluetooth connection closed.";

    private BlePort() {}

    // Called once for the reviewed device, before any radio operation. A successful link,
    // even one that fails discovery, consumes this opportunity. Recovery has its own policy.
    static BlePort start(Context context, BluetoothDevice device, boolean retry,
                         BooleanSupplier current) throws IOException {
        long until = SystemClock.elapsedRealtime() + CONNECT_TIMEOUT_MS;
        BlePort next;
        try {
            next = connect(context, device, until, current);
        } catch (LinkUnavailable failed) {
            long resume = SystemClock.elapsedRealtime() + START_RETRY_MS;
            if (!retry || !failed.startup133 || resume >= until) throw failed;
            // The old port is closed. Wait on the worker, outside all GATT monitors.
            for (;;) {
                if (!current.getAsBoolean()) throw new IOException("Bluetooth start cancelled.");
                long left = resume - SystemClock.elapsedRealtime();
                if (left <= 0) break;
                try {
                    Thread.sleep(Math.min(left, 100));
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new IOException("Bluetooth start cancelled.");
                }
            }
            next = connect(context, device, until, current);
        }
        boolean adopted = false;
        try {
            if (Build.VERSION.SDK_INT >= 31 && context.checkSelfPermission(
                    Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                throw new IOException(Ux.NEARBY);
            }
            if (device.getBondState() != BluetoothDevice.BOND_BONDED) {
                throw new IOException("The selected RNode is no longer paired.");
            }
            if (!next.isOpen() || !current.getAsBoolean() || SystemClock.elapsedRealtime() >= until) {
                throw new IOException("Bluetooth start interrupted. Check the RNode and start again.");
            }
            adopted = true;
            return next;
        } catch (SecurityException denied) {
            throw new IOException(Ux.NEARBY);
        } finally {
            if (!adopted) next.close();
        }
    }

    static BlePort connect(Context context, BluetoothDevice device) throws IOException {
        return connect(context, device, Long.MAX_VALUE, null);
    }

    static BlePort connect(Context context, BluetoothDevice device, long retryUntilMs,
                           BooleanSupplier allowed) throws IOException {
        BlePort port = new BlePort();
        synchronized (port) {
            try {
                if (Build.VERSION.SDK_INT >= 31 && context.checkSelfPermission(
                        Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                    throw new IOException(Ux.NEARBY);
                }
                BluetoothManager manager = context.getSystemService(BluetoothManager.class);
                BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
                if (adapter == null) throw new LinkUnavailable("Bluetooth is unavailable on this device.");
                if (!adapter.isEnabled()) throw new LinkUnavailable("Turn on Bluetooth and try again.");
                if (device.getBondState() != BluetoothDevice.BOND_BONDED) {
                    throw new IOException("This RNode is not paired. Pair it in Android settings, then choose it again.");
                }
                if (allowed != null) {
                    if (!allowed.getAsBoolean()) throw new LinkUnavailable("Bluetooth start cancelled.");
                    long now = SystemClock.elapsedRealtime();
                    if (now >= retryUntilMs) throw new LinkUnavailable("Bluetooth start timed out. Check that the RNode is on and free.");
                    port.setupUntil = Math.min(retryUntilMs, now + CONNECT_TIMEOUT_MS);
                }
                port.gatt = device.connectGatt(context, false, port, BluetoothDevice.TRANSPORT_LE);
                if (port.gatt == null) throw new IOException("Android could not start Bluetooth LE.");
                port.awaitReady(CONNECT_TIMEOUT_MS, false, allowed);
                return port;
            } catch (RuntimeException | IOException e) {
                port.close();
                if (e instanceof IOException) throw (IOException)e;
                throw new IOException("Check Bluetooth and Nearby devices access.");
            }
        }
    }

    // GATT callbacks must not advance a late attempt while its worker is still
    // waiting to regain the monitor. Only the worker consults the consent gate.
    private boolean abortExpiredSetup() {
        if (SystemClock.elapsedRealtime() < setupUntil) return false;
        unavailable = true;
        fail("Bluetooth start timed out. Check that the RNode is on and free.");
        return true;
    }

    private void awaitReady(long timeout, boolean heartbeat, BooleanSupplier allowed) throws IOException {
        long until = allowed == null ? SystemClock.elapsedRealtime() + timeout : setupUntil;
        while (phase != Phase.READY && phase != Phase.CLOSED) {
            if (allowed != null && !allowed.getAsBoolean()) {
                unavailable = true;
                fail("Bluetooth start cancelled.");
                break;
            }
            long left = until - SystemClock.elapsedRealtime();
            if (phase == Phase.WRITE_FAILED) {
                // A failed write can arrive just before the connection-state callback.
                // Only a local probe or recognized path request may wait. Never repeat a write.
                // The write callback already arrived. Its timeout no longer applies.
                // Give the independent disconnect callback its own bounded window.
                left = lossDeadline - SystemClock.elapsedRealtime();
                if ((!heartbeat && !writingLookup) || left <= 0) {
                    fail("RNode rejected a Bluetooth write.");
                    break;
                }
            }
            if (left <= 0) {
                unavailable = phase != Phase.WRITING;
                // Closing a stalled write can precede Android's disconnect callback.
                // Classify this local timeout before close invalidates the GATT handle.
                heartbeatTimedOut = heartbeat && phase == Phase.WRITING;
                fail("Bluetooth timed out. Check that the RNode is on and free.");
                break;
            }
            try {
                // Stop queues shutdown on this same worker. Do not wait for a
                // missing GATT callback for 23 seconds after consent is gone.
                wait(allowed == null ? left : Math.min(left, 250));
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                fail("Bluetooth operation cancelled.");
            }
        }
        if (phase != Phase.READY || (allowed != null && abortExpiredSetup())) {
            if (unavailable) throw new LinkUnavailable(failure, failedBeforeDiscovery);
            throw new IOException(failure);
        }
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
        rx = tx = null;
        head = size = 0;
        if (old != null) {
            try { old.disconnect(); } catch (RuntimeException ignored) {}
            try { old.close(); } catch (RuntimeException ignored) {}
        }
    }

    @Override public synchronized void onConnectionStateChange(BluetoothGatt source, int status, int state) {
        if (gatt != source) return;
        if (status != BluetoothGatt.GATT_SUCCESS || state == BluetoothProfile.STATE_DISCONNECTED) {
            if (phase == Phase.LINK && status == GATT_ERROR_133
                    && state == BluetoothProfile.STATE_DISCONNECTED) {
                unavailable = failedBeforeDiscovery = true;
                fail("Bluetooth could not open the link (133). Check that the RNode is on and free, then start again.");
                return;
            }
            disconnectedWhileReady = phase == Phase.READY && state == BluetoothProfile.STATE_DISCONNECTED;
            // A control write may race a real disconnect. No failed
            // payload, timeout or rejection alone authorizes this path.
            disconnectedDuringLookup = writingLookup && state == BluetoothProfile.STATE_DISCONNECTED
                    && ((phase == Phase.WRITING && SystemClock.elapsedRealtime() < lookupWriteDeadline)
                        || (phase == Phase.WRITE_FAILED && SystemClock.elapsedRealtime() < lossDeadline));
            dropped = disconnectedDuringLookup || phase == Phase.READY || (phase == Phase.WRITING && writingHeartbeat)
                    || (phase == Phase.WRITE_FAILED && writingHeartbeat && state == BluetoothProfile.STATE_DISCONNECTED
                        && SystemClock.elapsedRealtime() < lossDeadline);
            unavailable = !dropped;
            fail("Bluetooth disconnected. Check range, pairing and other active clients.");
        } else if (phase == Phase.LINK && state == BluetoothProfile.STATE_CONNECTED) {
            if (abortExpiredSetup()) return;
            phase = Phase.DISCOVER;
            try { if (source.discoverServices()) return; } catch (RuntimeException ignored) {}
            fail("Bluetooth service discovery could not start.");
        }
    }

    // API 31+. The UART handles are stale and a frame may be partially written.
    // Only a fresh, explicit connection may discover and adopt new handles.
    @Override public synchronized void onServiceChanged(BluetoothGatt source) {
        if (gatt == null || gatt != source) return;
        heartbeatTimedOut = false;
        fail("Bluetooth services changed. Check standby and reconnect the RNode.");
    }

    @Override public synchronized void onServicesDiscovered(BluetoothGatt source, int status) {
        if (gatt != source || phase != Phase.DISCOVER || abortExpiredSetup()) return;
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
        if (phase == Phase.MTU && !abortExpiredSetup()) subscribe();
    }

    private void subscribe() {
        phase = Phase.SUBSCRIBE;
        try {
            BluetoothGattDescriptor ccc = tx.getDescriptor(CCC);
            if (ccc != null && gatt.setCharacteristicNotification(tx, true)) {
                if (abortExpiredSetup()) return;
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
                || descriptor.getCharacteristic() != tx || abortExpiredSetup()) return;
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
            heartbeatTimedOut = false;
            fail("Bluetooth receive buffer full. Restart the connection.");
            return;
        }
        for (byte b : bytes) buffer[(head + size++) % buffer.length] = b;
    }

    public synchronized boolean isOpen() { return phase == Phase.READY || phase == Phase.WRITING; }
    public synchronized boolean linkLost() { return dropped; }
    public synchronized boolean writeNotPermitted() { return writeNotPermitted; }
    public synchronized boolean canRecoverLink() { return dropped || heartbeatTimedOut; }
    public synchronized void noteMissingHeartbeat() {
        // A completed GATT write does not prove the UART is responding.
        if (phase == Phase.READY) heartbeatTimedOut = true;
    }
    public synchronized String failureReason() { return failure; }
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
        writeFrame(bytes, false, false);
    }

    /** False only when a confirmed remote disconnect preceded this entire DATA frame.
     * Once submission starts, any failure throws. Never retry a fragment here. */
    public boolean writeDataIfConnected(byte[] bytes) throws IOException {
        return writeFrame(bytes, true, false);
    }

    /** Called only for the pending Direct recipient's validated Reticulum
     * path request. Drop the lookup on confirmed loss. Never replay it. */
    public boolean writePathRequestIfConnected(byte[] bytes) throws IOException {
        return writeFrame(bytes, true, true);
    }

    private boolean writeFrame(byte[] bytes, boolean skipDisconnectedData, boolean lookup) throws IOException {
        if (skipDisconnectedData && (bytes.length < 4 || bytes[0] != (byte)0xc0
                || bytes[1] != 0 || bytes[bytes.length-1] != (byte)0xc0)) {
            throw new IOException("Expected a Bluetooth data frame.");
        }
        // Keep an entire KISS frame indivisible while awaitReady releases the port monitor.
        synchronized (writer) {
            synchronized (this) {
                // Test under the same monitor as the first write. A separate
                // isOpen() check would race the disconnect callback.
                if (skipDisconnectedData && phase == Phase.CLOSED && disconnectedWhileReady) return false;
                int offset = 0;
                boolean heartbeat = Arrays.equals(bytes, DETECT);
                // A single maximum escaped frame can need 51 writes at MTU 23.
                // Do not restart the full wait budget for every fragment.
                frameDeadline = SystemClock.elapsedRealtime() + 12000;
                while (offset < bytes.length) {
                    if (phase != Phase.READY) throw new IOException(failure);
                    if (SystemClock.elapsedRealtime() >= frameDeadline) {
                        fail("Bluetooth frame timed out. Check standby before reconnecting.");
                        throw new IOException(failure);
                    }
                    int end = Math.min(bytes.length, offset + payload);
                    byte[] chunk = Arrays.copyOfRange(bytes, offset, end);
                    writingHeartbeat = heartbeat;
                    writingLookup = lookup;
                    if (lookup) lookupWriteDeadline = Math.min(frameDeadline, SystemClock.elapsedRealtime() + 5000);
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
                    try {
                        long remaining = (lookup ? lookupWriteDeadline : frameDeadline) - SystemClock.elapsedRealtime();
                        awaitReady(Math.min(5000, remaining), heartbeat, null);
                    } catch (IOException failure) {
                        // The disconnect can also follow a successful chunk
                        // before this writer reacquires the monitor.
                        if (lookup && started && (disconnectedDuringLookup || disconnectedWhileReady)) return false;
                        throw failure;
                    } finally {
                        writingLookup = false;
                    }
                    offset = end;
                }
                return true;
            }
        }
    }

    @Override public synchronized void onCharacteristicWrite(BluetoothGatt source, BluetoothGattCharacteristic c, int status) {
        if (gatt != source || phase != Phase.WRITING || c != rx) return;
        writeNotPermitted = status == BluetoothGatt.GATT_WRITE_NOT_PERMITTED;
        if (writingLookup && SystemClock.elapsedRealtime() >= lookupWriteDeadline) {
            fail("Bluetooth route lookup timed out.");
            return;
        }
        if (status == BluetoothGatt.GATT_SUCCESS) phase = Phase.READY;
        else if (!writingHeartbeat && !(writingLookup
                && (status == BluetoothGatt.GATT_FAILURE || status == GATT_ERROR_133))) {
            fail("RNode rejected a Bluetooth write.");
            return;
        } else {
            phase = Phase.WRITE_FAILED;
            lossDeadline = Math.min(frameDeadline, SystemClock.elapsedRealtime() + 750);
        }
        notifyAll();
    }
}
