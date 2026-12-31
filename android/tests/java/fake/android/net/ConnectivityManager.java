package android.net;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

/** JVM test fake: the connections Android has now, for every context. */
public class ConnectivityManager {
    public static final ConnectivityManager shared = new ConnectivityManager();
    public final List<Network> networks = new CopyOnWriteArrayList<>();
    public final List<NetworkCallback> callbacks = new CopyOnWriteArrayList<>();

    public static class NetworkCallback {
        public void onBlockedStatusChanged(Network network, boolean blocked) {}
        public void onLost(Network network) {}
    }

    public void registerNetworkCallback(NetworkRequest request, NetworkCallback callback, android.os.Handler handler) {
        if (denied) throw new SecurityException("ACCESS_NETWORK_STATE");
        if (request.transport != NetworkCapabilities.TRANSPORT_WIFI || handler == null)
            throw new AssertionError("expected a Wi-Fi listener with an explicit handler");
        callbacks.add(callback);
    }

    public void unregisterNetworkCallback(NetworkCallback callback) {
        if (!callbacks.remove(callback)) throw new AssertionError("unregistered twice");
    }
    /** As an install without ACCESS_NETWORK_STATE. */
    public volatile boolean denied;
    public volatile Runnable afterQuery;

    private boolean known(Network network) {
        if (denied) throw new SecurityException("ACCESS_NETWORK_STATE");
        return networks.contains(network);
    }

    public Network[] getAllNetworks() {
        known(null);
        return networks.toArray(new Network[0]);
    }

    public NetworkCapabilities getNetworkCapabilities(Network network) {
        NetworkCapabilities result = known(network) ? new NetworkCapabilities(network.transports) : null;
        Runnable once = afterQuery;
        afterQuery = null;
        if (once != null) once.run();
        return result;
    }

    public LinkProperties getLinkProperties(Network network) {
        return known(network) ? new LinkProperties(network) : null;
    }
}
