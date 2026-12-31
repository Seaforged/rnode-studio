package android.net;

import java.net.InetAddress;
import java.net.UnknownHostException;

/** JVM test fake. Literal addresses only, so nothing is resolved. */
public class LinkAddress {
    private final String address;
    private final int prefix;
    LinkAddress(String address, int prefix) {
        this.address = address;
        this.prefix = prefix;
    }

    public InetAddress getAddress() {
        try {
            return InetAddress.getByName(address);
        } catch (UnknownHostException impossible) {
            throw new AssertionError(impossible);
        }
    }

    @Override public String toString() { return address + "/" + prefix; }
}
