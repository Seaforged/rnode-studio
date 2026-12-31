package org.seaforged.rnode.messenger;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothProfile;
import android.content.Context;
import android.os.Build;
import android.os.SystemClock;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.function.BooleanSupplier;

/** BlePort on a plain JVM against fake Android Bluetooth classes. No radio, phone or real Bluetooth. */
public final class BlePortTest {
    static final Check check = new Check("BlePort");
    static final byte END = (byte) 0xc0;
    static final byte[] DETECT = {END, 8, 0x73, END};

    static void missingWriteCallback(byte[] frame, boolean recoverable, String label) throws Exception {
        BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        peer.omitWriteCallback = true;
        peer.simulatedWriteMs = 6000;
        long before = android.os.SystemClock.offset;
        try {
            BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            String failure = null;
            try { port.write(frame); } catch (IOException e) { failure = e.getMessage(); }
            check.that(failure != null && !port.isOpen() && peer.last.closed && peer.last.disconnected
                            && peer.last.writes.size() == 1 && !port.linkLost() && port.canRecoverLink() == recoverable,
                    label + " timeout", failure);

            // Android may deliver callbacks after local cancellation. They must
            // neither reopen the port nor manufacture a remote disconnect.
            port.onCharacteristicWrite(peer.last, peer.rx, BluetoothGatt.GATT_SUCCESS);
            port.onCharacteristicChanged(peer.last, peer.tx, new byte[]{END, 8, 0x46, END});
            peer.last.drop();
            peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(!port.isOpen() && port.available() == 0 && !port.linkLost()
                            && port.canRecoverLink() == recoverable,
                    label + " ignores late callbacks", null);
        } finally {
            peer.thread.shutdownNow();
            android.os.SystemClock.offset = before;
        }
    }

    static void rejectedThenDisconnected(byte[] frame, boolean recoverable, String label) throws Exception {
        BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        peer.writeStatus = BluetoothGatt.GATT_FAILURE;
        peer.dropAfterWriteRejection = true;
        try {
            BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            boolean failed = false;
            try { port.write(frame); } catch (IOException expected) { failed = true; }
            // Recovery is decided by the caller immediately after write throws.
            boolean recognized = port.linkLost() && port.canRecoverLink();
            peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(failed && peer.last.closed && !port.isOpen() && peer.last.writes.size() == 1
                            && recognized == recoverable && port.linkLost() == recoverable
                            && port.canRecoverLink() == recoverable,
                    label + " rejected before remote disconnect", recognized);
        } finally {
            peer.thread.shutdownNow();
        }
    }

    static void interruptedWrite(byte[] frame, int writeMs, boolean rejection, boolean drop,
                                 boolean recover, String label) throws Exception {
        BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        peer.simulatedWriteMs = writeMs;
        peer.writeStatus = BluetoothGatt.GATT_FAILURE;
        peer.disconnectDuringWrite = !rejection;
        peer.dropAfterWriteRejection = rejection && drop;
        peer.disconnectDelayMs = 60;
        long before = android.os.SystemClock.offset;
        try {
            BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            boolean failed = false;
            try { port.write(frame); } catch (IOException expected) { failed = true; }
            boolean eligible = port.canRecoverLink();
            peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(failed && peer.last.closed && peer.last.writes.size() == 1 &&
                    eligible == recover && port.canRecoverLink() == recover && port.linkLost() == recover,
                    label, port.failureReason());
        } finally {
            peer.thread.shutdownNow();
            android.os.SystemClock.offset = before;
        }
    }

    static void deniedProbe() throws Exception {
        for (int status : new int[]{BluetoothGatt.GATT_WRITE_NOT_PERMITTED, BluetoothGatt.GATT_FAILURE}) {
            BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
            peer.writeStatus = status;
            try {
                BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
                boolean failed = false;
                try { port.write(DETECT); } catch (IOException expected) { failed = true; }
                port.onCharacteristicWrite(peer.last, peer.rx, status == 3 ? 0 : 3);
                check.that(failed && !port.canRecoverLink() && peer.last.closed && peer.last.writes.size() == 1
                                && port.writeNotPermitted() == (status == BluetoothGatt.GATT_WRITE_NOT_PERMITTED),
                        "DETECT refusal survives close and ignores late callbacks, status " + status, port.failureReason());
            } finally {
                peer.thread.shutdownNow();
            }
        }
    }

    static void closedBeforeFrame() throws Exception {
        byte[] frame = {END, 0, 1, END};
        BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        try {
            BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            peer.last.drop();
            peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(!port.writeDataIfConnected(frame) && peer.last.writes.isEmpty()
                    && port.canRecoverLink(), "drop before first DATA byte leaves recovery to reader", null);
            boolean threw = false;
            try { port.write(frame); } catch (IOException expected) { threw = true; }
            check.that(threw, "ordinary writes still throw on closed bridge", null);

            for (int i=0; i<3; ++i) {
                port = BlePort.connect(new Context(), new BluetoothDevice(peer));
                if (i==0) port.close();
                if (i==1) port.onServiceChanged(peer.last);
                if (i==2) port.onConnectionStateChange(peer.last, BluetoothGatt.GATT_FAILURE, BluetoothProfile.STATE_CONNECTED);
                peer.last.drop();
                peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
                threw = false;
                try { port.writeDataIfConnected(frame); } catch (IOException expected) { threw = true; }
                check.that(threw && peer.last.writes.isEmpty(), "only an actual disconnect can skip DATA " + i, null);
            }
            peer.mtu = 23;
            peer.disconnectOnWrite = 2;
            port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            byte[] longFrame = new byte[80];
            longFrame[0] = longFrame[79] = END;
            threw = false;
            try { port.writeDataIfConnected(longFrame); } catch (IOException expected) { threw = true; }
            check.that(threw && !port.canRecoverLink() && peer.last.writes.size()==2,
                    "mid-frame loss remains terminal after the first fragment", null);
            peer.disconnectOnWrite = 0;
            port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            check.that(port.writeDataIfConnected(frame) && peer.last.writes.size()==1,
                    "ordinary DATA accepted once", null);
            port.close();
        } finally {
            peer.thread.shutdownNow();
        }
    }

    static void lookupLoss() throws Exception {
        byte[] frame = new byte[86];
        frame[0] = frame[85] = END;
        long before = SystemClock.offset;
        for (int test = 0; test < 13; test++) {
            BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
            peer.mtu = 23;
            try {
                switch (test) {
                    case 0: peer.disconnectOnWrite = 2; break;
                    case 1: case 2: case 3: case 4:
                        peer.dropAfterWriteRejection = true;
                        peer.disconnectDelayMs = 35;
                        peer.writeStatus = test == 1 ? BluetoothGatt.GATT_FAILURE : test == 2 ? 133 :
                                test == 3 ? BluetoothGatt.GATT_WRITE_NOT_PERMITTED : 5;
                        break;
                    case 5: peer.writeStatus = BluetoothGatt.GATT_FAILURE; break;
                    case 6: peer.omitWriteCallback = true; peer.simulatedWriteMs = 5200; break;
                    case 7: peer.disconnectDuringWrite = true; peer.writeStatus = 133;
                            peer.disconnectState = BluetoothProfile.STATE_CONNECTED; break;
                    case 8: peer.disconnectDuringWrite = true; peer.simulatedWriteMs = 12001; break;
                    case 10: peer.disconnectDuringWrite = true; peer.simulatedWriteMs = 5200; break;
                    case 11: peer.dropAfterWriteRejection = true; peer.simulatedWriteMs = 5200;
                             peer.writeStatus = BluetoothGatt.GATT_FAILURE; break;
                    case 12: peer.simulatedWriteMs = 5200; break;
                    default: break;
                }
                BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
                boolean accepted = false, failed = false;
                try { accepted = port.writePathRequestIfConnected(frame); }
                catch (IOException expected) { failed = true; }
                boolean lost = test < 3, ok = test == 9;
                check.that(accepted == ok && failed == (!lost && !ok)
                                && port.canRecoverLink() == lost && port.isOpen() == ok
                                && port.writeNotPermitted() == (test == 3)
                                && peer.last.writes.size() == (ok ? 5 : test == 0 ? 2 : 1),
                        "route request is never replayed, case " + test, port.failureReason());
                if (lost) {
                    boolean threw = false;
                    try { port.writeDataIfConnected(frame); } catch (IOException expected) { threw = true; }
                    check.that(threw, "failed lookup cannot authorize a payload", null);
                }
                port.close();
            } finally {
                peer.thread.shutdownNow();
                SystemClock.offset = before;
            }
        }
    }

    static void heartbeatRecovery() throws Exception {
        interruptedWrite(DETECT, 4999, true, true, true, "DETECT rejection at deadline followed by independent disconnect");
        interruptedWrite(DETECT, 5100, true, false, false, "late negative DETECT alone stays terminal");
        interruptedWrite(DETECT, 12001, true, true, false, "disconnect after frame budget is too late");
        interruptedWrite(new byte[]{END, 0, 0x73, END}, 1, false, true, false, "disconnect during DATA stays terminal");
        interruptedWrite(DETECT, 1, false, true, true, "disconnect during heartbeat permits idle recovery");
        missingWriteCallback(DETECT, true, "standalone DETECT");
        missingWriteCallback(new byte[]{END, 0, 0x73, END}, false, "four-byte DATA");
        missingWriteCallback(new byte[]{END, 0, 1, END, 8, 0x73, END}, false, "DATA followed by DETECT");
        missingWriteCallback(new byte[]{END, 8, 0x46, END}, false, "DETECT response");
        rejectedThenDisconnected(DETECT, true, "standalone DETECT");
        rejectedThenDisconnected(new byte[]{END, 0, 0x73, END}, false, "four-byte DATA");

        BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        try {
            BlePort port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            port.write(DETECT);
            check.that(!port.canRecoverLink(), "successful DETECT keeps the live port", null);
            port.close();
            port.noteMissingHeartbeat();
            peer.last.drop();
            peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(!port.linkLost() && !port.canRecoverLink(), "late heartbeat timeout after close is ignored", null);

            port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            port.write(DETECT);
            port.noteMissingHeartbeat();
            check.that(port.canRecoverLink() && !port.linkLost(),
                    "missing DETECT reply permits recovery without a disconnect", null);
            port.close();
            check.that(port.canRecoverLink() && !port.linkLost(),
                    "missing reply evidence survives cleanup before reopen", null);

            peer.writeStatus = BluetoothGatt.GATT_FAILURE;
            port = BlePort.connect(new Context(), new BluetoothDevice(peer));
            boolean failed = false;
            try { port.write(DETECT); } catch (IOException expected) { failed = true; }
            check.that(failed && peer.last.closed && !port.linkLost() && !port.canRecoverLink(),
                    "rejected DETECT is terminal", null);
        } finally {
            peer.thread.shutdownNow();
        }
    }

    static String connectError(Context context, BluetoothDevice device) {
        try {
            BlePort port = BlePort.connect(context, device);
            port.close();
            return null;
        } catch (IOException e) {
            return e.getMessage();
        }
    }

    static void reconnectDeadline() throws Exception {
        // A status callback can be delivered long after the phone suspended.
        // Exercise both the remaining window and the per-attempt ceiling.
        for (int remaining : new int[]{1000, 2000, 120000}) {
            BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
            long before = SystemClock.offset;
            boolean beforeWrite = remaining == 1000;
            if (beforeWrite) peer.simulatedSubscribeMs = remaining;
            else peer.simulatedSetupMs = Math.min(remaining, 23000);
            try {
                boolean expired = false;
                try {
                    BlePort.connect(new Context(), new BluetoothDevice(peer),
                            SystemClock.elapsedRealtime() + remaining, () -> true);
                } catch (BlePort.LinkUnavailable expected) { expired = true; }
                check.that(expired && peer.last.closed && peer.last.disconnected && peer.last.writes.isEmpty()
                                && peer.descriptorWrites == (beforeWrite ? 0 : 1),
                        beforeWrite ? "deadline prevents a late notification subscription"
                                : "late successful subscription cannot reopen a timed-out port", remaining);
            } finally {
                peer.thread.shutdownNow();
                SystemClock.offset = before;
            }
        }
        // Initial gate and first wait are permitted. Simulate Stop during a
        // silent GATT setup without a callback that could wake the worker.
        BluetoothGatt.Peer stalled = new BluetoothGatt.Peer().uart();
        stalled.omitDescriptorCallback = true;
        int[] checks = {0};
        try {
            boolean cancelled = false;
            try {
                BlePort.connect(new Context(), new BluetoothDevice(stalled),
                        SystemClock.elapsedRealtime() + 120000, () -> ++checks[0] < 3);
            } catch (BlePort.LinkUnavailable expected) { cancelled = true; }
            check.that(cancelled && checks[0] == 3 && stalled.last.closed && stalled.last.writes.isEmpty(),
                    "Stop interrupts recovery without a GATT callback", checks[0]);
        } finally {
            stalled.thread.shutdownNow();
        }
    }

    /** All scripted setup callbacks run on the peer thread. No radio frames are legal before adoption. */
    static final class Opening implements AutoCloseable {
        final Context context = new Context();
        final BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        final BluetoothDevice device = new BluetoothDevice(peer);
        final long before = SystemClock.offset;

        void refused(boolean retry, BooleanSupplier current, int calls, String label) {
            boolean rejected = false;
            try {
                BlePort.start(context, device, retry, current).close();
            } catch (IOException expected) { rejected = true; }
            check.that(rejected && device.connectCalls == calls && (calls == 0 ||
                            (closed(peer.first) && closed(peer.last))), label, device.connectCalls);
        }

        boolean closed(BluetoothGatt gatt) {
            return gatt != null && gatt.closed && gatt.disconnected && gatt.writes.isEmpty();
        }

        @Override public void close() {
            peer.thread.shutdownNow();
            SystemClock.offset = before;
        }
    }

    static void serviceChanged() throws Exception {
        try (Opening o = new Opening()) {
            BluetoothDevice device = new BluetoothDevice(o.peer) {
                @Override public BluetoothGatt connectGatt(Context context, boolean auto,
                        BluetoothGattCallback callback, int transport) {
                    BluetoothGatt gatt = super.connectGatt(context, auto, callback, transport);
                    // connect() holds the callback monitor. Queue after LINK and before
                    // the fake peer can post its discovery result on the same thread.
                    o.peer.thread.execute(() -> callback.onServiceChanged(gatt));
                    return gatt;
                }
            };
            IOException failure = null;
            try { BlePort.start(o.context, device, true, () -> true).close(); }
            catch (IOException expected) { failure = expected; }
            o.peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(failure != null && !(failure instanceof BlePort.LinkUnavailable)
                            && device.connectCalls == 1 && o.closed(o.peer.first)
                            && o.peer.first.discoveries == 1 && o.peer.first.mtuRequested == -1
                            && o.peer.descriptorWrites == 0,
                    "service change during discovery refuses startup and ignores late discovery", failure);
        }
        try (Opening o = new Opening()) {
            BlePort port = BlePort.connect(o.context, o.device);
            BluetoothGatt old = o.peer.last;
            port.onCharacteristicChanged(old, o.peer.tx, DETECT);
            port.noteMissingHeartbeat();
            port.onServiceChanged(old);
            port.onCharacteristicChanged(old, o.peer.tx, DETECT);
            port.onConnectionStateChange(old, 0, BluetoothProfile.STATE_DISCONNECTED);
            boolean refused = false;
            try { port.write(DETECT); } catch (IOException expected) { refused = true; }
            check.that(refused && o.closed(old) && !port.isOpen() && port.available() == 0
                            && !port.canRecoverLink() && !port.linkLost() && !port.writeNotPermitted()
                            && port.failureReason().contains("services changed"),
                    "service change clears buffered data and refuses further writes", port.failureReason());
            port.close();

            BlePort next = BlePort.connect(o.context, o.device);
            next.onServiceChanged(old);
            check.that(next.isOpen(), "service change for a different GATT is ignored", null);
            next.onConnectionStateChange(o.peer.last, 0, BluetoothProfile.STATE_DISCONNECTED);
            String reason = next.failureReason();
            next.onServiceChanged(o.peer.last);
            check.that(next.linkLost() && next.canRecoverLink() && reason.equals(next.failureReason()),
                    "service change after close cannot reclassify a disconnect", next.failureReason());
        }
        try (Opening o = new Opening()) {
            BlePort port = BlePort.connect(o.context, o.device);
            BluetoothGatt live = o.peer.last;
            boolean refused = false;
            synchronized (port) {
                // Dispatch after the first chunk starts but before its success callback.
                o.peer.thread.execute(() -> port.onServiceChanged(live));
                try { port.write(new byte[600]); } catch (IOException expected) { refused = true; }
            }
            o.peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
            check.that(refused && live.writes.size() == 1 && live.closed && !port.isOpen()
                            && !port.canRecoverLink() && o.device.connectCalls == 1,
                    "service change interrupts a frame with no second chunk or replay", live.writes.size());
            port.close();
        }
    }

    static void startupRetry() throws Exception {
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            BlePort port = BlePort.start(o.context, o.device, true, () -> true);
            try {
                BluetoothGatt old = o.peer.first, live = o.peer.last;
                check.that(o.device.connectCalls == 2 && old != live && o.closed(old) && old.discoveries == 0
                                && live.dialedAt - old.closedAt >= 1200 && live.discoveries == 1
                                && o.peer.descriptorWrites == 1 && live.writes.isEmpty() && port.isOpen(),
                        "one new GATT after pre-discovery 133, close and backoff", o.device.connectCalls);
                old.lateConnected();
                old.drop();
                o.peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
                check.that(port.isOpen() && !live.closed && !port.linkLost() && old.discoveries == 0
                                && o.device.connectCalls == 2 && o.peer.descriptorWrites == 1,
                        "late callbacks from the first GATT cannot affect the second", null);
            } finally { port.close(); }
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            o.refused(false, () -> true, 1, "Connect once stops after the first 133");
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = o.peer.linkStatus = 133;
            o.peer.linkState = BluetoothProfile.STATE_DISCONNECTED;
            o.refused(true, () -> true, 2, "two pre-discovery failures never dial a third time");
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            boolean refused = false;
            try {
                BlePort.connect(o.context, o.device, SystemClock.elapsedRealtime() + 120000, () -> true).close();
            } catch (BlePort.LinkUnavailable expected) { refused = true; }
            check.that(refused && o.device.connectCalls == 1 && o.closed(o.peer.first),
                    "an existing recovery attempt does not gain a second dial", o.device.connectCalls);
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 8;
            o.refused(true, () -> true, 1, "a different disconnect status never retries startup");
        }
        try (Opening o = new Opening()) {
            o.peer.linkStatus = 133;
            o.refused(true, () -> true, 1, "status 133 without DISCONNECTED never retries startup");
        }
        try (Opening o = new Opening()) {
            o.peer.disconnectDuringDiscovery = 133;
            o.refused(true, () -> true, 1, "status 133 after LINK never retries startup");
        }
    }

    static void startupLimits() {
        try (Opening o = new Opening()) {
            o.refused(true, () -> false, 0, "expired startup consent prevents the first dial");
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            o.refused(true, () -> o.peer.first == null || !o.peer.first.closed, 1,
                    "withdrawal before backoff prevents the second dial");
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            o.refused(true, () -> {
                if (o.peer.first != null && o.peer.first.closed) o.context.nearbyGranted = false;
                return true;
            }, 1, "Nearby devices permission is rechecked before a second dial");
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            o.peer.simulatedFirstLinkMs = 21800;
            o.refused(true, () -> true, 1, "the backoff itself must fit the 23-second deadline");
        }
        try (Opening o = new Opening()) {
            o.peer.firstDisconnectStatus = 133;
            o.peer.simulatedFirstLinkMs = 12000;
            o.peer.simulatedSetupMs = 11000;
            o.refused(true, () -> true, 2, "the second GATT cannot borrow a new 23-second deadline");
        }
        try (Opening o = new Opening()) {
            boolean[] current = {true};
            o.peer.afterDescriptor = () -> current[0] = false;
            o.refused(true, () -> current[0], 1, "withdrawal after READY prevents adoption");
        }
        try (Opening o = new Opening()) {
            o.peer.afterDescriptor = () -> o.device.bond = BluetoothDevice.BOND_NONE;
            o.refused(true, () -> true, 1, "loss of the bond after READY prevents adoption");
        }
        try (Opening o = new Opening()) {
            o.peer.afterDescriptor = () -> o.context.nearbyGranted = false;
            o.refused(true, () -> true, 1, "loss of permission after READY prevents adoption");
        }
    }

    public static void main(String[] args) throws Exception {
        serviceChanged();
        startupRetry();
        startupLimits();
        reconnectDeadline();
        heartbeatRecovery();
        lookupLoss();
        closedBeforeFrame();
        deniedProbe();
        // Android GATT caps attribute values at 512 bytes, including on MTU 517.
        BluetoothGatt.Peer peer = new BluetoothGatt.Peer().uart();
        Context context = new Context();
        BlePort port = BlePort.connect(context, new BluetoothDevice(peer));
        byte[] frame = new byte[600];
        for (int i = 0; i < frame.length; i++) frame[i] = (byte) i;
        port.write(frame);
        ByteArrayOutputStream joined = new ByteArrayOutputStream();
        int largest = 0;
        for (byte[] w : peer.last.writes) { joined.write(w); largest = Math.max(largest, w.length); }
        check.that(port.isOpen() && peer.last.mtuRequested == 517, "ready after MTU and notifications", peer.last.mtuRequested);
        check.that(java.util.Arrays.equals(joined.toByteArray(), frame) && largest == 512 && peer.last.writes.size() == 2,
                "writes split at Android attribute limit, whole and in order", peer.last.writes.size() + " writes, largest " + largest);

        // Received bytes are kept in order until read.
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[]{(byte) 0xc0, 0, 1, 2, (byte) 0xc0});
        byte[] got = port.read(64);
        check.that(got.length == 5 && got[2] == 1, "notification bytes reach read()", got.length);

        // The link drops: the port closes and further writes fail with a Bluetooth message.
        peer.last.drop();
        peer.thread.submit(() -> {}).get(2, java.util.concurrent.TimeUnit.SECONDS);
        String dropped;
        try { port.write(new byte[]{1}); dropped = null; } catch (IOException e) { dropped = e.getMessage(); }
        check.that(!port.isOpen() && port.linkLost() && port.canRecoverLink() && dropped != null
                        && dropped.startsWith("Bluetooth disconnected"), "link loss closes the port", dropped);
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[]{1,2,3});
        check.that(port.available()==0, "late notifications after closure ignored", port.available());
        peer.thread.shutdownNow();

        // Each fragment can arrive within its own limit and still exhaust the frame budget.
        peer = new BluetoothGatt.Peer().uart();
        peer.mtu = 23;
        peer.simulatedWriteMs = 4100;
        port = BlePort.connect(new Context(), new BluetoothDevice(peer));
        boolean timedOut = false;
        try { port.write(new byte[1019]); } catch (IOException expected) { timedOut = true; }
        check.that(timedOut && !port.isOpen() && !port.canRecoverLink() && peer.last.writes.size() == 3,
                "slow fragmented write has a total deadline", peer.last.writes.size());
        peer.thread.shutdownNow();
        android.os.SystemClock.offset = 0;

        // A notification flood without reads closes the port instead of growing without bound.
        peer = new BluetoothGatt.Peer().uart();
        port = BlePort.connect(new Context(), new BluetoothDevice(peer));
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[16000]);
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[1000]);
        port.noteMissingHeartbeat();
        check.that(!port.isOpen() && peer.last.closed && !port.linkLost() && !port.canRecoverLink(),
                "overflow is terminal, not a link loss", port.isOpen());
        peer.thread.shutdownNow();

        // Not bonded, or Nearby devices refused: no connection attempt, and each cause named on its own.
        peer = new BluetoothGatt.Peer().uart();
        BluetoothDevice unbonded = new BluetoothDevice(peer);
        unbonded.bond = BluetoothDevice.BOND_NONE;
        String message = connectError(new Context(), unbonded);
        check.that("This RNode is not paired. Pair it in Android settings, then choose it again.".equals(message)
                        && unbonded.connectCalls == 0, "unpaired RNode is refused before connecting", message);
        Context refused = new Context();
        refused.nearbyGranted = false;
        BluetoothDevice device = new BluetoothDevice(peer);
        message = connectError(refused, device);
        check.that("Nearby devices permission is off. Choose the RNode again to allow it, or allow it in Android app settings."
                        .equals(message) && device.connectCalls == 0,
                "missing Nearby devices grant is refused before connecting", message);

        // No Nordic UART on the device: a clear refusal.
        BluetoothGatt.Peer empty = new BluetoothGatt.Peer();
        message = connectError(new Context(), new BluetoothDevice(empty));
        check.that(message != null && message.startsWith("No usable RNode Bluetooth UART"), "device without the RNode UART is refused", message);
        empty.thread.shutdownNow();

        // Bluetooth switched off: say so, and do not try to connect.
        Context off = new Context();
        off.bluetooth.adapter.enabled = false;
        device = new BluetoothDevice(peer);
        message = connectError(off, device);
        check.that(message != null && message.startsWith("Turn on Bluetooth") && device.connectCalls == 0,
                "Bluetooth off is reported as off", message);

        // MTU negotiation fails or cannot start: refuse, as RNS's Android RNode interface does (ERROR_INVALID_BLE_MTU),
        // instead of continuing with 20-byte writes and notifications.
        BluetoothGatt.Peer mtuFails = new BluetoothGatt.Peer().uart();
        mtuFails.mtuStatus = BluetoothGatt.GATT_FAILURE;
        message = connectError(new Context(), new BluetoothDevice(mtuFails));
        check.that(message != null && message.contains("packet size") && mtuFails.last.closed, "failed MTU negotiation is refused", message);
        mtuFails.thread.shutdownNow();
        BluetoothGatt.Peer mtuNoStart = new BluetoothGatt.Peer().uart();
        mtuNoStart.mtuStarts = false;
        message = connectError(new Context(), new BluetoothDevice(mtuNoStart));
        check.that(message != null && message.contains("packet size") && mtuNoStart.last.closed, "MTU request that cannot start is refused", message);
        mtuNoStart.thread.shutdownNow();

        // A confirmed default MTU remains valid. A 23-byte MTU leaves 20 payload bytes.
        BluetoothGatt.Peer small = new BluetoothGatt.Peer().uart();
        small.mtu=23;
        port=BlePort.connect(new Context(), new BluetoothDevice(small));
        port.write(new byte[41]);
        check.that(small.last.writes.size()==3 && small.last.writes.get(0).length==20
                        && small.last.writes.get(2).length==1, "default MTU fragments", small.last.writes.size());
        byte[] input = {(byte)0xc0, (byte)0xdb, (byte)0xff, 0};
        port.onCharacteristicChanged(small.last,small.rx,input);
        check.that(port.available()==0, "wrong characteristic ignored", port.available());
        boolean intact=true;
        for (int i=0;i<5001;i++) {
            port.onCharacteristicChanged(small.last,small.tx,input);
            intact &= java.util.Arrays.equals(input,port.read(8));
        }
        check.that(intact, "RX ring wrap preserves all byte values", null);
        small.writeStatus = BluetoothGatt.GATT_FAILURE;
        boolean failed = false;
        try { port.write(new byte[]{1}); } catch (IOException e) { failed=true; }
        check.that(failed && small.last.closed && !port.isOpen(), "write rejection closes the link", null);
        small.thread.shutdownNow();

        BluetoothGatt.Peer noNotify = new BluetoothGatt.Peer().uart();
        noNotify.descriptorStatus = BluetoothGatt.GATT_FAILURE;
        message = connectError(new Context(),new BluetoothDevice(noNotify));
        check.that(message!=null && message.contains("notification") && noNotify.last.closed,
                "CCCD rejection closes the link",message);
        noNotify.thread.shutdownNow();

        // Android 12 path (writeCharacteristic(characteristic) and setValue) behaves the same.
        Build.VERSION.SDK_INT = 31;
        peer = new BluetoothGatt.Peer().uart();
        port = BlePort.connect(new Context(), new BluetoothDevice(peer));
        port.write(new byte[]{(byte) 0xc0, 8, 0x73, (byte) 0xc0});
        check.that(peer.last.writes.size() == 1 && peer.last.writes.get(0).length == 4, "API 31 write path", peer.last.writes.size());
        peer.tx.setValue(input);
        port.onCharacteristicChanged(peer.last,peer.tx);
        check.that(java.util.Arrays.equals(input,port.read(8)), "API 31 notification path", null);
        port.close();
        peer.thread.shutdownNow();
        Build.VERSION.SDK_INT = 34;
        check.done();
    }
}
