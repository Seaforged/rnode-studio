package android.net;

import java.io.FileDescriptor;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

/** JVM test fake: one connection. A rejoin is a new instance. Binding works only while it is connected. */
public class Network {
    public final int[] transports;
    public String name = "wlan0", address = "10.0.0.7";
    /** The numbers of the sockets bound to this connection, in order. */
    public final List<Integer> bound = new ArrayList<>();

    public Network(int... transports) { this.transports = transports; }

    public void bindSocket(FileDescriptor socket) throws IOException {
        if (!ConnectivityManager.shared.networks.contains(this)) throw new IOException("ENONET");
        bound.add(android.os.ParcelFileDescriptor.number(socket));
    }
}
