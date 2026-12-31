package org.seaforged.rnode.messenger;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.ParcelFileDescriptor;
import java.io.IOException;
import java.net.Inet4Address;

/**
 * One connected Wi-Fi network for the user to approve, and the per-socket binding to it. Android
 * gives every connection its own Network, also when the phone rejoins the same access point, so an
 * approval never carries over. Nothing here picks a network, joins one or changes the process default.
 */
final class WifiRoute {
    static final String NONE = "No Wi-Fi network is connected. Join the RNode's network in Android settings, then try again.";
    static final String SEVERAL = "More than one Wi-Fi network is connected. Messenger will not guess. "
            + "Leave the others in Android settings, then try again.";
    static final String CHANGED = "The Wi-Fi network changed. Check it and approve again.";
    /** The connection is the one shown, but its label reads differently now, and the label is all the user can check. */
    static final String READDRESSED = "This phone's Wi-Fi address changed. Check it and approve again.";
    /** No approval is asked for any more: the retry ended, Android paused access or Messenger is stopping. */
    static final String WITHDRAWN = "The Wi-Fi approval closed. Nothing was approved.";
    /** While the session still reports a connected radio. No approval is offered until it reports a loss. */
    static final String GONE = "The approved Wi-Fi connection is gone.";

    /** Null when there is a problem instead. */
    final Network network;
    /** For the user to read. It never identifies a network to Messenger. */
    final String label;
    final String problem;

    private WifiRoute(Network network, String label, String problem) {
        this.network = network;
        this.label = label;
        this.problem = problem;
    }

    private static boolean wifi(NetworkCapabilities state) {
        return state != null && state.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                && !state.hasTransport(NetworkCapabilities.TRANSPORT_VPN);
    }

    /** The only connected Wi-Fi network right now, or why none can be offered. Never the default network. */
    @SuppressWarnings("deprecation")  // getAllNetworks: one list at a tap. A stale entry cannot be bound.
    static WifiRoute offer(Context context) {
        try {
            ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
            Network only = null;
            int count = 0;
            for (Network network : manager.getAllNetworks()) {
                if (wifi(manager.getNetworkCapabilities(network))) {
                    only = network;
                    count++;
                }
            }
            if (count != 1) return new WifiRoute(null, null, count == 0 ? NONE : SEVERAL);
            LinkProperties link = manager.getLinkProperties(only);
            String name = link == null ? null : link.getInterfaceName(), address = null;
            if (link != null) {
                for (LinkAddress item : link.getLinkAddresses()) {
                    if (item.getAddress() instanceof Inet4Address) {
                        address = item.toString();
                        break;
                    }
                }
            }
            return new WifiRoute(only, "Wi-Fi" + (name == null ? "" : " " + name)
                    + (address == null ? " (no IPv4 address yet)" : " (this phone: " + address + ")"), null);
        } catch (RuntimeException unavailable) {
            // No manager, or the install lacks ACCESS_NETWORK_STATE. Never fall back to an unbound socket.
            return new WifiRoute(null, null, "Android did not report its Wi-Fi networks.");
        }
    }

    /** True when this offer is for the exact connection an open approval names. Labels prove nothing. */
    boolean names(WifiRoute shown) {
        return network != null && shown != null && network.equals(shown.network);
    }

    /**
     * Why an open approval that shows {@code shown} cannot stand against the offer now, or null while it still
     * shows this exact connection as Android describes it. A reason to close and say so, never to approve.
     */
    static String stale(WifiRoute shown, WifiRoute now) {
        if (now == null) return WITHDRAWN;
        if (now.network == null) return now.problem;
        if (!now.names(shown)) return CHANGED;
        return now.label.equals(shown.label) ? null : READDRESSED;
    }

    /** True while Android still has this exact connection. A rejoined network is a different one. */
    static boolean connected(Context context, Network network) {
        try {
            return wifi(context.getSystemService(ConnectivityManager.class).getNetworkCapabilities(network));
        } catch (RuntimeException unavailable) {
            return false;
        }
    }

    /** Bind Python's unconnected socket to this network only. False when Android refuses. Never connects. */
    static boolean bind(Network network, int fd) {
        // A second descriptor for the same socket. Python keeps and closes its own.
        try (ParcelFileDescriptor socket = ParcelFileDescriptor.fromFd(fd)) {
            network.bindSocket(socket.getFileDescriptor());
            return true;
        } catch (IOException | RuntimeException refused) {
            return false;
        }
    }
}
