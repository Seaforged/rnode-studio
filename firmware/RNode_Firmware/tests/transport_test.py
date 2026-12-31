"""Host-side USB/TCP/BLE routing and BLE buffering. Run python -IB tests/transport_test.py.

Compile the production routing and BLE code against deterministic peripheral
doubles. This tests callback orderings, not the ESP32 scheduler or RF delivery.
"""
from pathlib import Path
import subprocess
import tempfile


root = Path(__file__).resolve().parents[1]


def read(path):
    return (root / path).read_text(encoding="utf-8")


def section(source, first, after):
    if source.count(first) != 1:
        raise RuntimeError(f"Expected one occurrence of {first}")
    start = source.index(first)
    return source[start:source.index(after, start)] + "\n"


def define(path, name):
    line, = (s for s in read(path).splitlines() if s.split()[:2] == ["#define", name])
    return line + "\n"


# Extend the GPS suite's existing write-only USB fixture with input bytes.
gps = read("tests/gps_test.cpp").replace("int main()", "int gps_suite()").replace(
    "static bool wifi_host_is_connected() { return wifiHost; }",
    "static bool wifi_host_is_connected();").replace("    string reply;", r"""
    string reply, queue;
    size_t write(uint8_t b) { reply+=char(b); return 1; }
    size_t available() const { return queue.size(); }
    int read() { int c=uint8_t(queue.at(0)); queue.erase(0,1); return c; }
""")
remote = read("Remote.h")
ble = read("BLESerial.cpp")
platform = r"""
#include <atomic>
#include <vector>
#define BOARD_HELTEC32_V4 0x3f
#define BOARD_MODEL BOARD_HELTEC32_V4
#define MCU_VARIANT 1
#define MCU_ESP32 1
#define STUDIO_GNSS_HELTEC_V4_R2 1
#define HAS_BLE true
#define HAS_BLUETOOTH false
#define HAS_WIFI true
struct WiFiClient {
    bool open=false;
    string sent;
    bool closeOnWrite=false;
    size_t write(uint8_t b) { sent+=char(b); if(closeOnWrite)stop(); return 1; }
    string queue;
    explicit operator bool() const { return open; }
    bool connected() const { return open; }
    void stop() { open=false; queue.clear(); }
    size_t available() const { return queue.size(); }
    int read() { int c=uint8_t(queue.at(0)); queue.erase(0,1); return c; }
} connection;
struct {
    WiFiClient next;
    WiFiClient available() { auto c=next; next=WiFiClient(); return c; }
} remote_listener;
static uint32_t wr_stream_epoch=0, wr_last_read=0;
static uint8_t wr_state=WR_STATE_ON;
static unsigned drops=0;
static void stopRadio();
static void host_disconnected() { ++drops; stopRadio(); }
static bool promisc=false;
static void reset_packet_queues(bool) {}
static struct FakeModem { void end() {} } modem;
static FakeModem *LoRa=&modem;
static struct {
    bool armed=false;
    bool active() const { return armed; }
    void stop() { armed=false; }
} studioBeacon;

// The loop's Stop against BLE callbacks as a finite schedule. A Stop that
// arrives while a callback holds the state lock runs when it is released,
// as it would on the other core. Shutdown may deliver callbacks.
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
portMUX_TYPE bt_state_lock=portMUX_INITIALIZER_UNLOCKED;
static bool lockHeld=false, lockNested=false, stopLocked=true;
static unsigned locks=0;
static void (*inPeerQuery)()=nullptr, (*inLock)()=nullptr, (*inShutdown)()=nullptr, (*onUnlock)()=nullptr;
static void fire(void (*&hook)()) { auto f=hook; hook=nullptr; if(f)f(); }
inline void portENTER_CRITICAL(portMUX_TYPE*) { if(lockHeld)lockNested=true; lockHeld=true; ++locks; fire(inLock); }
inline void portEXIT_CRITICAL(portMUX_TYPE*) { lockHeld=false; fire(onUnlock); }
void bt_stop();
static void stopArrives() {
    if (lockHeld) { onUnlock=bt_stop; return; }
    const unsigned before=locks;
    bt_stop();
    stopLocked&=locks>before;
}
struct BLEDevice { static void deinit() { fire(inShutdown); } };

struct BLEServer {
    int peers=1;
    int getConnectedCount() const { fire(inPeerQuery); return peers; }
    int getConnId() const { return 7; }
    void startAdvertising() {}
} server;
struct esp_ble_gatts_cb_param_t { struct { int conn_id; uint16_t mtu; } mtu; };
struct BLEServerCallbacks { virtual void onMtuChanged(BLEServer*, esp_ble_gatts_cb_param_t*) {} };
struct Stream {};
struct BLECharacteristicCallbacks {};
struct BLESecurityCallbacks {};
struct BLEAdvertising;
struct BLEService;
struct esp_ble_auth_cmpl_t { bool success; };
struct BLECharacteristic {
    struct ID { string toString() { return "6e400002-b5a3-f393-e0a9-e50e24dcca9e"; } };
    ID getUUID() { return {}; }
    string value;
    std::vector<string> sent;
    string getValue() const { return value; }
    void setValue(uint8_t *p, size_t n) { value.assign(reinterpret_cast<char*>(p),n); }
    void (*onNotify)()=nullptr;
    void notify(bool) { sent.push_back(value); if(onNotify)onNotify(); }
} rx, tx;
// The production connect, authentication and disconnect callbacks follow.
static std::atomic<bool> ble_authenticated{false};
static uint8_t cable_state=CABLE_STATE_CONNECTED;
static void display_unblank() {}
static void delay(uint32_t ms) { clockMs+=ms; }
static void bt_update_passkey() {}
static void bt_security_setup() {}
bool bt_client_authenticated();
void bt_connect_callback(BLEServer*);
void bt_disconnect_callback(BLEServer*);
"""
transport = r"""
static BLESerial SerialBT;
static StudioGPSPort studioGPS;
static string serialFIFO;
static bool IN_FRAME=false, ESCAPE=false, serial_buffering=false;
static uint8_t command=CMD_UNKNOWN;
static size_t frame_len=0;
static bool fifo_isempty(const string* f) { return f->empty(); }
static uint8_t fifo_pop(string* f) { uint8_t b=f->at(0); f->erase(0,1); return b; }
static unsigned callbacks=0;
static void serial_callback(uint8_t) { ++callbacks; }
static bool failStart=false, disconnectOnStart=false;
static bool startRadio() {
    if (disconnectOnStart) SerialBT.onDisconnect(&server);
    if (!failStart) radio_online=true;
    return !failStart;
}
static bool fifo_isfull(const string* f) { return f->size()>=32; }
static void fifo_flush(string* f) { f->clear(); }
static void fifo_push(string* f, uint8_t b) { f->push_back(char(b)); }
static struct {
    int resets=0, count=0;
    void reset(){++resets;count=0;}
    bool ready() const {return count>0;}
    uint16_t pop(uint8_t*) {if(!count)return 0;--count;return 10;}
} tx_packets;
static uint8_t tbuf[10];
static unsigned transmitted=0, dropDuringTx=0;
static void transmit(uint16_t) {
    ++transmitted;
    if (dropDuringTx==2) SerialBT.onDisconnect(&server);
    if (dropDuringTx==3) connection.stop();
    if (dropDuringTx==4) clockMs+=WR_READ_TIMEOUT_MS;
    dropDuringTx=0;
}
static void lora_receive() {}
static void led_tx_on() {}
static void led_tx_off() {}
static void update_airtime() {}
static uint32_t bt_pairing_started=0;
static unsigned indications=0;
static std::atomic<bool> bt_pin_pending{false};
void BLESerial::disconnect() {}
static void bt_disable_pairing() { bt_allow_pairing=false; }
static void kiss_indicate_btpin() {++indications;}
static void bt_flush() {if(bt_state==BT_STATE_CONNECTED)SerialBT.flush();}
static void wifi_remote_write(uint8_t b) {if(connection)connection.write(b);}
static void kiss_indicate_stat_rssi() {}
static void kiss_indicate_stat_snr() {}
static const uint8_t CMD_DATA=0;
static uint32_t stat_rx=0;
struct ReceivedPacket {uint16_t length; uint8_t data[48];};
"""
tests = r"""
// A usable BLE host: the link, then the stack's successful authentication.
static void join() {
    SerialBT.onConnect(&server);
    bt_authentication_complete_callback({true});
}
static void partial() {
    serialFIFO="old";
    IN_FRAME=ESCAPE=true;
    frame_len=10;
    command=0;
}
static void transition(const string& expected, const string& label) {
    const int resets=tx_packets.resets;
    buffer_serial();
    check(!IN_FRAME && !ESCAPE && !frame_len && command==CMD_UNKNOWN &&
          serialFIFO==expected && tx_packets.resets==resets+1 && !serial_buffering,label);
}
static void receive(const string& data) {
    rx.value=data;
    SerialBT.onWrite(&rx);
}
static void routing() {
    const string gps="\xc0\x76\x01\xc0";
    const string poll="\xc0\x08\x73\xc0";
    clockMs=1000;
    Serial.queue=gps.substr(0,3);
    buffer_serial();
    check(Serial.reply.empty() && serialFIFO==gps.substr(0,3),"USB partial");
    partial();
    remote_listener.next.open=true;
    Serial.queue=gps.substr(3);
    transition("","TCP owns the decoder on connect even when idle");
    check(Serial.reply.empty() && connection && wr_stream_epoch==1,"USB prefix expired");
    Serial.queue=poll+gps;
    buffer_serial();
    Frame f=decode();
    check(std::memcmp(f.data(),"GPS\1",4)==0 && redacted(f) && connection &&
          Serial.queue.empty() && serialFIFO.empty() && !drops,"idle TCP survives local GPS");
    Serial.reply.clear();
    check(wifi_remote_read()==-1 && connection,"empty TCP read keeps client");
    connection.queue=gps;
    buffer_serial();
    check(Serial.reply.empty() && serialFIFO==gps,"TCP bytes bypass USB GPS handling");
    serialFIFO.clear();
    Serial.queue=gps.substr(0,3);
    buffer_serial();
    connection.queue=poll;
    Serial.queue=gps.substr(3);
    buffer_serial();
    check(Serial.reply.empty() && serialFIFO==poll,"active TCP interrupts local GPS prefix");

    partial();
    connection.stop();
    remote_listener.next.open=true;
    remote_listener.next.queue=poll;
    transition(poll,"replacement TCP client starts clean");
    check(wr_stream_epoch==2,"replacement TCP generation");

    partial();
    join();
    receive(gps);
    connection.queue=poll;
    Serial.queue=poll;
    transition(gps,"BLE takes ownership");
    check(Serial.reply.empty() && Serial.queue.empty() && connection.queue.empty() && connection,
          "BLE owns decoder without retaining USB or TCP commands");
    for (size_t split=1; split<gps.size(); ++split) {
        serialFIFO.clear();
        receive(gps.substr(0,split));
        Serial.queue=gps.substr(split);
        buffer_serial();
        check(Serial.reply.empty() && Serial.queue.empty() && serialFIFO==gps.substr(0,split),
              "BLE prefix cannot complete a USB request");
        serialFIFO.clear();
        Serial.queue=gps.substr(0,split);
        receive(gps.substr(split));
        buffer_serial();
        check(Serial.reply.empty() && Serial.queue.empty() && serialFIFO==gps.substr(split),
              "USB prefix cannot complete a BLE command");
    }
    partial();
    receive("discard");
    SerialBT.onDisconnect(&server);
    join();
    receive("new");
    transition("new","BLE reconnect before next loop");
    partial();
    receive("discard");
    receive(string(RX_BUFFER_SIZE,'x'));
    check(!SerialBT.available(),"overflow purges partial BLE writes");
    receive("post");
    transition("post","overflow resets partial BLE command");

    partial();
    SerialBT.onDisconnect(&server);
    transition("","BLE release cannot deliver an old TCP command");
    connection.queue=poll;
    buffer_serial();
    check(Serial.queue.empty() && connection.queue.empty() && serialFIFO==poll,
          "TCP resumes with fresh data");
    for (size_t split=1; split<gps.size(); ++split) {
        serialFIFO.clear();
        Serial.queue=gps.substr(0,split);
        buffer_serial();
        connection.queue=gps.substr(split);
        buffer_serial();
        check(Serial.reply.empty() && serialFIFO==gps.substr(split),
              "TCP cannot supply a USB request suffix");
        serialFIFO.clear();
        connection.queue=gps.substr(0,split);
        Serial.queue=gps.substr(split);
        buffer_serial();
        check(Serial.reply.empty() && serialFIFO==gps.substr(0,split),
              "USB cannot supply a TCP request suffix");
    }
    partial();
    clockMs+=WR_READ_TIMEOUT_MS;
    Serial.queue=poll;
    transition(poll,"idle client timeout returns decoder to USB");
    check(!drops && !connection && wr_state==WR_STATE_ON,"idle TCP timeout without a radio owner");
    join();
    Serial.queue=string(MAX_CYCLES*2,'x')+poll;
    transition("","idle BLE owns decoder");
    check(Serial.queue.size()==MAX_CYCLES+poll.size(),"bounded BLE drain");
    SerialBT.onDisconnect(&server);
    buffer_serial();
    check(Serial.queue==poll && serialFIFO.empty() && !serial_buffering,
          "bounded drain continues before handoff");
    transition("","no deferred USB command after BLE disconnect");
    Serial.queue=poll;
    buffer_serial();
    check(serialFIFO==poll,"USB resumes with fresh data");
}
static void lifetime() {
    serialFIFO.clear();
    const string poll="\xc0\x08\x73\xc0";
    const auto tcp=[&]() {
        remote_listener.next.open=true;
        remote_listener.next.queue=poll;
        buffer_serial();
        check(decoderHost.source==3 && decoderCurrent(),"new TCP stream");
        serial_poll();
    };
    const auto ble=[&]() {
        join();
        receive(poll);
        buffer_serial();
        check(decoderHost.source==2 && decoderCurrent(),"new BLE stream");
        serial_poll();
    };
    // A previous USB or boot start is never claimed by an idempotent start.
    Serial.queue=poll;
    buffer_serial();
    serial_poll();
    startHostRadio();
    tcp(); startHostRadio();
    clockMs+=WR_READ_TIMEOUT_MS;
    buffer_serial();
    check(radio_online && !drops && !radioHost.source,"TCP timeout preserves USB radio");
    ble(); startHostRadio();
    SerialBT.onDisconnect(&server); checkRadioHost();
    check(radio_online && !drops && !radioHost.source,"BLE drop preserves existing radio");
    radio_online=false;
    tcp(); startHostRadio();
    connection.stop(); buffer_serial();
    check(!radio_online && drops==1 && wr_state==WR_STATE_ON,"TCP immediate FIN");
    tcp(); startHostRadio();
    connection.stop(); tcp();
    check(!radio_online && drops==2,"TCP replacement cannot inherit an online radio");
    startHostRadio(); clockMs+=WR_READ_TIMEOUT_MS;
    checkRadioHost(); buffer_serial();
    check(!radio_online && drops==3,"owned TCP idle timeout exactly once");
    tcp(); startHostRadio();
    ble(); startHostRadio();
    SerialBT.onDisconnect(&server); checkRadioHost();
    check(radio_online && drops==3 && radioHost.source==3,"parked TCP survives unrelated BLE drop");
    connection.stop(); checkRadioHost();
    check(!radio_online && drops==4,"parked TCP drop releases owner");
    ble(); startHostRadio();
    receive(string(RX_BUFFER_SIZE,'x')); checkRadioHost();
    check(radio_online && drops==4,"BLE overflow is not a disconnect");
    receive(poll); buffer_serial();
    const auto before=callbacks;
    SerialBT.onDisconnect(&server); join();
    serial_poll();
    check(serialFIFO.empty() && before==callbacks,"stale BLE FIFO bytes discarded");
    checkRadioHost(); checkRadioHost();
    check(!radio_online && drops==5,"rapid BLE reconnect stops old radio once");
    receive(poll); buffer_serial(); serial_poll();
    startHostRadio();
    Serial.queue=string(MAX_CYCLES*4,'x');
    SerialBT.onDisconnect(&server); checkRadioHost();
    check(!radio_online && drops==6,"release independent of busy parked USB");
    Serial.queue.clear();
    ble(); failStart=true; startHostRadio(); failStart=false;
    check(!radioHost.source && !radio_online,"failed start never takes ownership");
    disconnectOnStart=true; startHostRadio(); disconnectOnStart=false;
    check(!radio_online && drops==7,"drop during start releases owner");
    ble(); startHostRadio();
    check(radio_online && radioHost.source==2,"second BLE session can start");
    SerialBT.onDisconnect(&server); buffer_serial();
    check(!radio_online && drops==8,"normal BLE release");
    tcp(); startHostRadio(); stopRadio();
    radio_online=true;
    connection.stop(); buffer_serial();
    check(radio_online && !radioHost.source && drops==8,"explicit stop clears old ownership");
    op_mode=0;
    tcp(); startHostRadio(); connection.stop(); buffer_serial();
    check(radio_online && drops==8,"TNC boot remains independent");
    op_mode=MODE_HOST;
    radio_online=false;
    tcp(); startHostRadio();
    studioBeacon.armed=true;
    connection.stop(); buffer_serial();
    check(studioBeacon.armed && radio_online && drops==8,"active standalone session preserved");
    stopRadio();
    for (unsigned link : {2u,3u}) {
        if (link==2) ble(); else tcp();
        startHostRadio();
        transmitted=0; dropDuringTx=link; tx_packets.count=2;
        drain_queue(true);
        check(transmitted==1 && !tx_packets.ready(),"do not transmit the next packet after link loss");
        checkRadioHost();
        check(!radio_online,"lost owner stops after current transmission");
        buffer_serial();
    }
    radio_online=true;
    ble(); startHostRadio();
    transmitted=0; tx_packets.count=2;
    SerialBT.onDisconnect(&server);
    drain_queue(true);
    checkRadioHost();
    check(!transmitted && !tx_packets.ready() && radio_online,"stale BLE queue dropped without stopping USB radio");
    buffer_serial(); stopRadio();
    tcp(); startHostRadio();
    remote_listener.next.open=true;
    remote_listener.next.queue=poll;
    const auto epoch=wr_stream_epoch;
    clockMs+=WR_READ_TIMEOUT_MS;
    checkRadioHost(); buffer_serial();
    check(!radio_online && connection.open && wr_stream_epoch==epoch+1 && serialFIFO==poll,
          "timeout preserves the next TCP connection and its first poll");
    serial_poll();
    if (connection.open) {
        startHostRadio();
        tx_packets.count=2; transmitted=0;
        drain_queue(true);
        check(transmitted==2 && radio_online,"connected queue still drains");
        connection.stop(); buffer_serial();
    }
    tcp(); startHostRadio();
    transmitted=0; dropDuringTx=4; tx_packets.count=2;
    drain_queue(true);
    check(transmitted==1 && !tx_packets.ready(),"TCP idle timeout crossed during first transmit");
    checkRadioHost(); connection.stop(); buffer_serial();
    ble(); startHostRadio();
    ReceivedPacket packet={};
    packet.length=1;
    Serial.reply.clear();
    SerialBT.onDisconnect(&server);
    kiss_write_packet(packet);
    check(Serial.reply.empty(),"owner dropped before RX delivery cannot fall back to USB");
    join();
    tx.sent.clear();
    kiss_write_packet(packet);
    check(tx.sent.empty(),"replacement BLE cannot receive previous owner's queued RX");
    SerialBT.onDisconnect(&server);
    checkRadioHost(); buffer_serial();
    stat_rx=0;
}
static void ring() {
    BLEFIFO<5> fifo;
    const uint8_t bytes[]={0,0xc0,0xdb,0xff};
    check(fifo.push(bytes,3) && !fifo.push(bytes,2) && fifo.getLength()==3 &&
          fifo.get(2)==0xdb && fifo.get(3)==-1,"refuse whole write without replacing bytes");
    check(fifo.pop()==0 && fifo.pop()==0xc0 && fifo.push(bytes,3) && fifo.getLength()==4,
          "wrap to capacity");
    check(fifo.pop()==0xdb && fifo.pop()==0 && fifo.pop()==0xc0 &&
          fifo.pop()==0xdb && fifo.pop()==-1,"wrapped order");
    check(fifo.push(bytes,2),"pre-purge bytes");
    fifo.purge();
    check(fifo.push(bytes+2,2) && fifo.pop()==0xdb && fifo.pop()==255 &&
          fifo.pop()==-1,"retain only post-purge bytes");
}
static void send(size_t n, size_t expected) {
    tx.sent.clear();
    for (size_t i=0; i<n; ++i) SerialBT.write(uint8_t('a'));
    SerialBT.flush();
    check(tx.sent.size()==2 && tx.sent[0]==string(expected,'a') && tx.sent[1]=="a",
          "negotiated notification boundaries and bytes");
}
static void outputRoute() {
    ReceivedPacket packet={};
    packet.length=sizeof packet.data;
    packet.data[2]=FEND;
    packet.data[4]=FESC;
    Serial.reply.clear();
    connection.open=true;
    connection.closeOnWrite=true;
    kiss_write_packet(packet);
    check(Serial.reply.empty() && connection.sent.size()==1,"TCP loss cannot redirect a frame tail to USB");
    connection.closeOnWrite=false;
    connection.sent.clear();
    connection.open=true;
    join();
    tx.sent.clear();
    tx.onNotify=[](){ SerialBT.onDisconnect(&server); };
    kiss_write_packet(packet);
    check(tx.sent.size()==1 && connection.sent.empty(),"BLE loss cannot redirect a frame tail to TCP");
    join();
    tx.sent.clear();
    tx.onNotify=[](){ SerialBT.onDisconnect(&server); join(); };
    kiss_write_packet(packet);
    check(tx.sent.size()==1,"BLE reconnect cannot inherit a frame tail");
    tx.onNotify=nullptr;
    const auto old=SerialBT.linkEpoch();
    SerialBT.onDisconnect(&server); join();
    tx.sent.clear();
    const auto accepted=SerialBT.writeForLink('x',old);
    SerialBT.flush();
    check(!accepted && tx.sent.empty(),"stale epoch rejected inside write");
    SerialBT.onDisconnect(&server);
    connection.stop();
    Serial.reply.clear();
    kiss_write_packet(packet);
    check(Serial.reply.size()==53 && stat_rx==4*packet.length,"USB escaping and offered byte accounting");
}
static void preauth() {
    // Connect runs before SMP. GATT refuses RX writes until the link is
    // encrypted with MITM, so a raw link sends nothing. It may take nothing.
    const string gps="\xc0\x76\x01\xc0";
    const string poll="\xc0\x08\x73\xc0";
    ReceivedPacket packet={};
    packet.length=1;
    const int resets=tx_packets.resets;
    cable_state=CABLE_STATE_CONNECTED; // as after a USB host command
    serialFIFO.clear();
    Serial.reply.clear();
    tx.sent.clear();
    Serial.queue=poll.substr(0,2);
    buffer_serial();
    SerialBT.onConnect(&server);
    Serial.queue=poll.substr(2);
    buffer_serial();
    check(serialFIFO==poll && tx_packets.resets==resets,"raw BLE link cannot drop a USB frame or queue");
    check(bt_state==BT_STATE_ON && cable_state==CABLE_STATE_CONNECTED,"raw BLE link is not the host");
    kiss_write_packet(packet);
    check(!Serial.reply.empty() && tx.sent.empty(),"received packet still reaches USB");
    bt_authentication_complete_callback({false});
    Serial.queue=gps;
    buffer_serial();
    check(serialFIFO==poll+gps && tx_packets.resets==resets && bt_state==BT_STATE_ON &&
          !bt_client_authenticated(),"failed authentication leaves USB the owner");
    serialFIFO.clear();
    Serial.queue=gps.substr(0,2);
    buffer_serial();
    SerialBT.onDisconnect(&server);
    SerialBT.onConnect(&server);
    SerialBT.onDisconnect(&server);
    Serial.queue=gps.substr(2);
    buffer_serial();
    check(serialFIFO==gps && tx_packets.resets==resets,"unauthenticated links cannot split a USB frame");
    server.peers=0; // BLEServer lowers its count after onDisconnect returns
    bt_authentication_complete_callback({true});
    check(bt_state==BT_STATE_ON,"completion after the link closed claims nothing");
    server.peers=1;
    bt_state=BT_STATE_OFF; // bt_stop() sets OFF before SerialBT.end()
    bt_authentication_complete_callback({true});
    check(bt_state==BT_STATE_OFF,"completion after stop claims nothing");
    bt_state=BT_STATE_ON;
    serialFIFO.clear();
    Serial.queue=poll.substr(0,2);
    buffer_serial();
    join();
    receive(gps);
    Serial.queue=poll.substr(2);
    transition(gps,"authenticated BLE takes the decoder without the USB prefix");
    check(cable_state==CABLE_STATE_DISCONNECTED && Serial.queue.empty(),"authenticated BLE is the host");
    serialFIFO.clear();
    receive(poll.substr(0,2));
    buffer_serial();
    bt_authentication_complete_callback({false});
    transition("","failed authentication returns USB without the BLE prefix");
    SerialBT.onDisconnect(&server);
    buffer_serial();
}
static void stopRace() {
    // Stop at each point of a completion, then callbacks during shutdown.
    const auto raw=[]{ bt_state=BT_STATE_ON; cable_state=CABLE_STATE_CONNECTED; SerialBT.onConnect(&server); };
    bool stale=false;
    raw();
    inPeerQuery=stopArrives;
    bt_authentication_complete_callback({true});
    check(bt_state==BT_STATE_OFF && cable_state==CABLE_STATE_CONNECTED,"Stop during the open-link check wins");
    stale|=bt_client_authenticated();
    raw();
    inLock=stopArrives;
    bt_authentication_complete_callback({true});
    fire(inLock); // without a lock, Stop arrives after the completion
    check(bt_state==BT_STATE_OFF,"Stop that waits for the lock still ends the session");
    stale|=bt_client_authenticated();
    bt_state=BT_STATE_ON;
    join();
    inShutdown=[]{ bt_authentication_complete_callback({false}); };
    bt_stop();
    check(bt_state==BT_STATE_OFF,"late failure during shutdown cannot restart Bluetooth");
    bt_state=BT_STATE_ON;
    join();
    inShutdown=[]{ SerialBT.onDisconnect(&server); server.peers=0; };
    bt_stop();
    server.peers=1;
    check(bt_state==BT_STATE_OFF,"late disconnect during shutdown cannot restart Bluetooth");
    raw();
    inShutdown=[]{ bt_authentication_complete_callback({true}); };
    bt_stop();
    check(bt_state==BT_STATE_OFF && cable_state==CABLE_STATE_CONNECTED,"late success during shutdown claims nothing");
    stale|=bt_client_authenticated();
    check(!stale,"nothing stays authenticated after Stop");
    check(stopLocked && !lockNested,"Stop decides under the lock and releases it before shutdown");
    bt_state=BT_STATE_ON; // as bt_start() after shutdown
    join();
    serialFIFO.clear();
    receive(string("\xc0\x08",2));
    buffer_serial();
    bt_stop();
    transition("","Stop returns USB without the BLE prefix");
    bt_state=BT_STATE_ON;
    join();
    check(bt_state==BT_STATE_CONNECTED && bt_client_authenticated() &&
          cable_state==CABLE_STATE_DISCONNECTED,"authenticated reconnect after Stop takes the host");
    SerialBT.onDisconnect(&server);
    buffer_serial();
}
static void notifications() {
    join();
    send(21,20);
    esp_ble_gatts_cb_param_t event={{8,185}};
    SerialBT.onMtuChanged(&server,&event);
    send(21,20);
    event.mtu.conn_id=server.getConnId();
    SerialBT.onMtuChanged(&server,&event);
    send(183,182);
    event.mtu.mtu=517;
    SerialBT.onMtuChanged(&server,&event);
    send(513,512);
    SerialBT.write(uint8_t('x'));
    SerialBT.onDisconnect(&server);
    join();
    send(21,20);
    tx.sent.clear();
    ble_authenticated=false;
    check(!SerialBT.write(uint8_t('x')),"unauthenticated write refused");
    ble_authenticated=true;
    SerialBT.write(uint8_t('x'));
    server.peers=2;
    SerialBT.flush();
    check(tx.sent.empty() && !SerialBT.transmitBufferLength,"ambiguous peer drops pending TX");
}
int main() {
    SerialBT.ble_server=&server;
    SerialBT.TxCharacteristic=&tx;
    bt_state=BT_STATE_ON;
    ring();
    routing();
    lifetime();
    outputRoute();
    preauth();
    stopRace();
    bt_state=BT_STATE_PAIRING;
    bt_allow_pairing=true;
    bt_pairing_started=millis();
    bt_passkey_notify_callback(1);
    check(!indications,"callback cannot interrupt a serial frame");
    update_bt(); update_bt();
    check(indications==1,"loop emits pending indication exactly once");
    bt_passkey_notify_callback(2);
    bt_allow_pairing=false;
    update_bt();
    check(indications==1,"closed pairing cannot emit a stale indication");
    join();
    check(bt_state==BT_STATE_PAIRING && bt_client_authenticated(),"pairing completion never takes the host");
    SerialBT.onDisconnect(&server);
    notifications();
    std::printf("Transport tests: %u checks, %u failures\n",checks,failures);
    return failures ? 1 : 0;
}
"""
code = "".join([
    gps, define("Config.h", "WR_STATE_ON"), define("Config.h", "WR_STATE_CONNECTED"),
    define("Config.h", "BT_STATE_OFF"), define("Config.h", "BT_STATE_ON"),
    define("Config.h", "CABLE_STATE_DISCONNECTED"), define("Config.h", "CABLE_STATE_CONNECTED"),
    define("Framing.h", "CMD_UNKNOWN"), define("Remote.h", "WR_READ_TIMEOUT_MS"), platform,
    section(remote, "bool wifi_host_is_connected() {", "void wifi_remote_start_ap()"),
    section(remote, "void wifi_remote_close_all() {", "void wifi_remote_write("),
    section(read("BLESerial.h"), "#include <atomic>", "\n#endif"),
    section(ble, "BLESerial::BLESerial() {", "\n#endif"),
    section(ble, "void BLESerial::onConnect(", "bool BLESerial::onConfirmPIN("),
    section(ble, "bool BLESerial::connected() {", "\nint BLESerial::read() {"),
    section(ble, "int BLESerial::read() {", "size_t BLESerial::print("),
    section(ble, "size_t BLESerial::write(uint8_t byte) {", "void BLESerial::disconnect("),
    section(ble, "void BLESerial::end() {", "void BLESerial::onWrite("),
    section(ble, "void BLESerial::onWrite(", "void BLESerial::SetupSerialService("),
    transport,
    define("Bluetooth.h", "BT_PAIRING_TIMEOUT"), define("Bluetooth.h", "BLE_FLUSH_TIMEOUT"),
    section(read("Bluetooth.h"), "void bt_passkey_notify_callback(uint32_t passkey) {", "void bt_update_passkey() {").split("bool bt_confirm_pin_callback(")[0],
    section(read("Bluetooth.h").split("static bool bt_set_ble_name(")[1].split("#elif MCU_VARIANT")[0], "void update_bt() {", "\n  #endif"),
    section(read("Bluetooth.h").split("BLESecurity *ble_security = new BLESecurity();")[1],
            "    void bt_stop() {", "    bool bt_init() {"),
    section(read("Bluetooth.h"), "bool bt_client_authenticated() {", "bool bt_security_request_callback() {"),
    # The callbacks keep upstream's unused conn_id locals.
    '#pragma GCC diagnostic push\n#pragma GCC diagnostic ignored "-Wunused-variable"\n',
    section(read("Bluetooth.h"), "void bt_authentication_complete_callback(", "static bool bt_set_ble_name("),
    "#pragma GCC diagnostic pop\n",
    section(read("Utilities.h"), "struct WirelessHost {", "\n#endif"),
    section(read("Utilities.h"), "void serial_write(uint8_t byte) {", "void kiss_indicate_reset()"),
    section(read("PacketIO.h"), "inline void kiss_write_packet(", "class RxPacketQueue {"),
    "#define STUDIO_BATTERY_GPS 1\n",
    section(read("RNode_Firmware.ino"), "#if BOARD_MODEL == BOARD_HELTEC32_V4\n// The decoder", "\nvoid update_radio_lock()"),
    "#undef STUDIO_BATTERY_GPS\n",
    section(read("RNode_Firmware.ino"), "void drain_queue(bool all) {", "void add_airtime(uint16_t written) {"),
    section(read("RNode_Firmware.ino"), "volatile bool serial_polling = false;",
            "void serial_interrupt_init()"),
    tests,
])
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "transport.exe"
    subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                    "-O2", "-I", str(root / "tests"), "-x", "c++", "-", "-o", str(exe)],
                   input=code.encode(), check=True)
    subprocess.run([str(exe)], check=True, timeout=10)
