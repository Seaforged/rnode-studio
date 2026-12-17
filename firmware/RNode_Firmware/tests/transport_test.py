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
    size_t available() const { return queue.size(); }
    int read() { int c=uint8_t(queue.at(0)); queue.erase(0,1); return c; }
""")
remote = read("Remote.h")
ble = read("BLESerial.cpp")
platform = r"""
#include <vector>
#define MCU_VARIANT 1
#define MCU_ESP32 1
#define STUDIO_GNSS_HELTEC_V4_R2 1
#define HAS_BLE true
#define HAS_BLUETOOTH false
#define HAS_WIFI true
struct WiFiClient {
    bool open=false;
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
static void host_disconnected() { ++drops; }

struct BLEServer {
    int peers=1;
    int getConnectedCount() const { return peers; }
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
struct esp_ble_auth_cmpl_t;
struct BLECharacteristic {
    struct ID { string toString() { return "6e400002-b5a3-f393-e0a9-e50e24dcca9e"; } };
    ID getUUID() { return {}; }
    string value;
    std::vector<string> sent;
    string getValue() const { return value; }
    void setValue(uint8_t *p, size_t n) { value.assign(reinterpret_cast<char*>(p),n); }
    void notify(bool) { sent.push_back(value); }
} rx, tx;
static bool authenticated=true;
static bool bt_client_authenticated() { return authenticated; }
static void bt_connect_callback(BLEServer*) { bt_state=BT_STATE_CONNECTED; }
static void bt_disconnect_callback(BLEServer*) { bt_state=0; }
"""
transport = r"""
static BLESerial SerialBT;
static StudioGPSPort studioGPS;
static string serialFIFO;
static bool IN_FRAME=false, ESCAPE=false, serial_buffering=false;
static uint8_t command=CMD_UNKNOWN;
static size_t frame_len=0;
static bool fifo_isfull(const string* f) { return f->size()>=32; }
static void fifo_flush(string* f) { f->clear(); }
static void fifo_push(string* f, uint8_t b) { f->push_back(char(b)); }
static struct { int resets=0; void reset(){++resets;} } tx_packets;
"""
tests = r"""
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
    SerialBT.onConnect(&server);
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
    SerialBT.onConnect(&server);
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
    check(drops==1 && !connection && wr_state==WR_STATE_ON,"TCP timeout reported once");
    SerialBT.onConnect(&server);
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
static void notifications() {
    SerialBT.onConnect(&server);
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
    SerialBT.onConnect(&server);
    send(21,20);
    tx.sent.clear();
    authenticated=false;
    check(!SerialBT.write(uint8_t('x')),"unauthenticated write refused");
    authenticated=true;
    SerialBT.write(uint8_t('x'));
    server.peers=2;
    SerialBT.flush();
    check(tx.sent.empty() && !SerialBT.transmitBufferLength,"ambiguous peer drops pending TX");
}
int main() {
    SerialBT.ble_server=&server;
    SerialBT.TxCharacteristic=&tx;
    ring();
    routing();
    notifications();
    std::printf("Transport tests: %u checks, %u failures\n",checks,failures);
    return failures ? 1 : 0;
}
"""
code = "".join([
    gps, define("Config.h", "WR_STATE_ON"), define("Config.h", "WR_STATE_CONNECTED"),
    define("Framing.h", "CMD_UNKNOWN"), define("Remote.h", "WR_READ_TIMEOUT_MS"), platform,
    section(remote, "bool wifi_host_is_connected() {", "void wifi_remote_start_ap()"),
    section(remote, "void wifi_remote_close_all() {", "void wifi_remote_write("),
    section(read("BLESerial.h"), "#include <atomic>", "\n#endif"),
    section(ble, "BLESerial::BLESerial() {", "\n#endif"),
    section(ble, "void BLESerial::onConnect(", "bool BLESerial::onConfirmPIN("),
    section(ble, "int BLESerial::read() {", "size_t BLESerial::print("),
    section(ble, "size_t BLESerial::write(uint8_t byte) {", "void BLESerial::disconnect("),
    section(ble, "void BLESerial::onWrite(", "void BLESerial::SetupSerialService("),
    transport,
    section(read("RNode_Firmware.ino"), "#if MCU_VARIANT != MCU_ESP32\n  #define MAX_CYCLES",
            "void serial_interrupt_init()"),
    tests,
])
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "transport.exe"
    subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                    "-O2", "-I", str(root / "tests"), "-x", "c++", "-", "-o", str(exe)],
                   input=code.encode(), check=True)
    subprocess.run([str(exe)], check=True, timeout=10)
