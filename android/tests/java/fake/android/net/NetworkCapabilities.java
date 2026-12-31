package android.net;

/** JVM test fake. The constants match Android's. */
public class NetworkCapabilities {
    public static final int TRANSPORT_CELLULAR = 0, TRANSPORT_WIFI = 1, TRANSPORT_VPN = 4;
    private final int[] transports;
    NetworkCapabilities(int[] transports) { this.transports = transports; }

    public boolean hasTransport(int kind) {
        for (int transport : transports) if (transport == kind) return true;
        return false;
    }
}
