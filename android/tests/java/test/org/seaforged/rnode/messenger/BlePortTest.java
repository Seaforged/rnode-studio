package org.seaforged.rnode.messenger;

import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.content.Context;
import android.os.Build;
import java.io.ByteArrayOutputStream;
import java.io.IOException;

/** BlePort on a plain JVM against fake Android Bluetooth classes. No radio, phone or real Bluetooth. */
public final class BlePortTest {
    static final Check check = new Check("BlePort");

    static String connectError(Context context, BluetoothDevice device) {
        try {
            BlePort port = BlePort.connect(context, device);
            port.close();
            return null;
        } catch (IOException e) {
            return e.getMessage();
        }
    }

    public static void main(String[] args) throws Exception {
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
        check.that(!port.isOpen() && dropped != null && dropped.startsWith("Bluetooth disconnected"), "link loss closes the port", dropped);
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[]{1,2,3});
        check.that(port.available()==0, "late notifications after closure ignored", port.available());
        peer.thread.shutdownNow();

        // A notification flood without reads closes the port instead of growing without bound.
        peer = new BluetoothGatt.Peer().uart();
        port = BlePort.connect(new Context(), new BluetoothDevice(peer));
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[16000]);
        port.onCharacteristicChanged(peer.last, peer.tx, new byte[1000]);
        check.that(!port.isOpen() && peer.last.closed, "receive overflow closes the port", port.isOpen());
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
