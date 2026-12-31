package android.net;

import java.util.List;

/** JVM test fake: an IPv6 address first, as a real interface may list one before IPv4. */
public class LinkProperties {
    private final Network network;
    LinkProperties(Network network) { this.network = network; }

    public String getInterfaceName() { return network.name; }

    public List<LinkAddress> getLinkAddresses() {
        return network.address == null ? List.of(new LinkAddress("fe80::1", 64))
                : List.of(new LinkAddress("fe80::1", 64), new LinkAddress(network.address, 24));
    }
}
