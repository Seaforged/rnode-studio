package android.net;

/** Passive transport-only network request used by the Wi-Fi access listener. */
public final class NetworkRequest {
    final int transport;
    private NetworkRequest(int transport) { this.transport = transport; }
    public static final class Builder {
        private int transport = -1;
        public Builder addTransportType(int type) { transport = type; return this; }
        public NetworkRequest build() { return new NetworkRequest(transport); }
    }
}
