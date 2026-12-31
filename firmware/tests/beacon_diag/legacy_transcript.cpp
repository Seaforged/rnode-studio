// SPDX-License-Identifier: GPL-3.0-or-later
// Host only. Prints every USB reply frame and every datagram handed to the modem
// for a fixed script over the pre-existing BGS1 and BRL1 paths, using the
// production StudioBeacon<StudioBeaconWire>. run.py builds this against the
// patched tree and a pristine one and requires identical output. With
// -DPROBE_BGD1 a BGD1 read follows every step on its own nonce and prints as a
// '#' line, which run.py strips before comparing. Fixes are the GPS suite's
// textbook sample and datagrams are encrypted to a public test key.
#include "harness.h"

static string hex(const uint8_t *p, size_t n) {
    string s;
    char b[3];
    for (size_t i=0;i<n;++i) { std::snprintf(b,sizeof b,"%02x",unsigned(p[i])); s+=b; }
    return s.empty()?"-":s;
}
static string hex(const string& s) { return hex(reinterpret_cast<const uint8_t*>(s.data()),s.size()); }
static void probe() {
#ifdef PROBE_BGD1
    static const Vec query={'B','G','D','1',1,0x11,0x22,0x33,0x44,0,0,0,4};
    Serial.reply.clear();
    feed(tx,frame(query));
    std::printf("# %s\n",hex(Serial.reply).c_str());
#endif
}
static Vec usb(const char *label, const Vec& p) {
    const Vec reply=send(p);
    std::printf("usb %s %s\n",label,hex(lastFrame).c_str());
    probe();
    return reply;
}
static void raw(const char *label, const Vec& bytes, int cut=0) {
    Serial.reply.clear();
    feed(tx,bytes,0,6);
    if (cut==1) step(1501);
    if (cut==2) tx.interrupt();
    feed(tx,bytes,6);
    std::printf("raw %s %s\n",label,hex(Serial.reply).c_str());
    probe();
}
static void state(const char *label) {
    std::printf("state %s active=%d pending=%d\n",label,int(tx.active()),int(tx.pending()));
    probe();
}
static void take(const char *label, int complete) {
    uint8_t out[254]={};
    const uint16_t n=tx.take(out);
    std::printf("take %s %u %s\n",label,unsigned(n),hex(out,n).c_str());
    if (n && complete>=0) tx.completed(complete==1);
    probe();
}
static void screen(const char *label) {
    Canvas c;
    const bool shown=tx.overlay(c,true,"7C1A");
    string rows=c.rows;
    for (char& ch:rows) if (ch=='\n') ch='|';
    std::printf("overlay %s %d %s\n",label,int(shown),rows.c_str());
    probe();
}
static void button(const char *label, uint32_t held) {
    std::printf("button %s %d\n",label,int(tx.consumeButton(held)));
    probe();
}
static Vec startRequest(const Vec& prepared) {
    Vec s=head("BGS1",3);
    s.insert(s.end(),prepared.begin()+21,prepared.begin()+101);
    return s;
}
static Vec session(uint8_t seed, bool routed=false) {
    Vec p=prepare(seed);
    if (routed) for (int i=0;i<16;++i) p[109+i]=uint8_t(0x20+i);
    const Vec prepared=usb("prepare",p);
    usb("start",startRequest(prepared));
    return prepared;
}
static void sender() {
    clockMs=1000;
    usb("boot-status",head("BGS1",1));
    Vec q=head("BGS1",1); q[12]=3;
    usb("other-serial",q);
    usb("unknown-op",head("BGS1",9));
    q=head("BGS1",1); q.pop_back();
    usb("short",q);
    raw("stalled",frame(head("BGS1",1)),1);
    raw("interrupted",frame(head("BGS1",1)),2);
    Vec big={FEND,CMD_BEACON};
    big.resize(150,'B'); big.push_back(FEND);
    raw("overlong",big);
    raw("gps-label",Vec{FEND,CMD_GPS,6,FEND});
    for (int bad:{2,301}) usb("bad-interval",prepare(1,bad));
    for (int bad:{59,3601}) usb("bad-duration",prepare(1,3,bad));
    Vec prepared=usb("prepare",prepare(1));
    const Vec go=startRequest(prepared);
    usb("start-offline",go);
    radio_online=true;
    lora_bitrate=2499; usb("start-slow",go); lora_bitrate=3125;
    Vec wrong=go; wrong[20]^=1;
    usb("start-mismatch",wrong);
    usb("start",go);
    usb("start-again",go);
    usb("prepare-while-running",prepare(2));
    state("running"); screen("search");
    advance(1000); report("123501"); state("first-fix"); screen("fix");
    advance(200); take("first",1);
    usb("status",head("BGS1",1));
    advance(800); report("123502");
    advance(1000); report("123503");
    advance(1000); report("123504"); state("interval");
    advance(500); state("mid-epoch");
    advance(500); report("123505"); state("next-epoch");
    input(rmc("151226","123505","V")); state("void");
    advance(3000); report("123508");
    advance(100); take("failed",0);
    usb("status",head("BGS1",1));
    advance(3000); report("123511"); state("queued");
    advance(1999); state("just-before-age");
    advance(1); state("aged"); take("aged",1);
    report("123512"); state("queued-at-stop");
    usb("stop",head("BGS1",4));
    state("stopped"); screen("stopped"); take("after-stop",1);
    usb("status",head("BGS1",1));

    session(2,true);
    advance(1000); report("123600");
    take("routed",1);
    advance(60000); state("lease-over");
    usb("status",head("BGS1",1));
    button("after-lease",200);

    session(3);
    advance(1000); report("123610");
    button("stop",50); button("repeat",10);
    session(4); tx.stop(); state("host-stop");
    session(5); radio_online=false; step(); state("offline"); radio_online=true;
    session(6); bt_state=BT_STATE_CONNECTED; step(); state("bluetooth"); bt_state=0;
    session(7); wifiHost=true; step(); state("tcp"); wifiHost=false;
    session(8); promisc=true; step(); state("promisc"); promisc=false;
    prepared=usb("prepare",prepare(9));
    advance(600000);
    usb("start-expired",startRequest(prepared));
    usb("prepare-bad-key",prepare(10,3,60,false));
    usb("status",head("BGS1",1));

    clockMs=UINT32_MAX-1500;
    session(11);
    advance(1000); report("123700");
    advance(1000); take("wrap",1);
    usb("status-wrap",head("BGS1",1));
    usb("stop",head("BGS1",4));
}
#ifdef STUDIO_RELAY
static Vec relay(int op, int cap=4) {
    Vec r=head("BRL1",op);
    if (op==2 || op==3) { r.resize(65); r[13]=FEND; r[29]=FESC; r[62]=60; r[64]=uint8_t(cap); }
    return r;
}
static void relayPath() {
    Vec packet(243,0);
    packet[0]=0x50; packet[2]=FEND; packet[18]=FESC; packet[35]=42;
    auto deliver=[&](const char *label){
        std::printf("relay-receive %s %d\n",label,int(tx.relayReceive(packet.data(),uint16_t(packet.size()))));
        probe();
    };
    usb("relay-status",relay(1));
    deliver("idle");
    usb("relay-prepare",relay(2));
    usb("sender-during-relay",prepare(20));
    usb("relay-start",relay(3));
    state("relay"); screen("relay");
    deliver("first");
    take("relay-first",1);
    usb("relay-status",relay(1));
    packet[36]++; deliver("second");
    advance(999); take("relay-early",1);
    advance(1); take("relay-second",0);
    state("relay-after-failure");
    usb("relay-status",relay(1));
    usb("relay-prepare",relay(2));
    usb("relay-start",relay(3));
    usb("sender-stop-during-relay",head("BGS1",4));
    button("relay",10);
    usb("relay-prepare",relay(2));
    usb("relay-start",relay(3));
    advance(60000); state("relay-lease-over");
    session(21);
    usb("relay-during-sender",relay(2));
    usb("relay-stop-during-sender",relay(4));
    usb("stop",head("BGS1",4));
}
#endif
int main() {
    sender();
#ifdef STUDIO_RELAY
    relayPath();
#endif
    std::fprintf(stderr,"%u harness checks, %u failures\n",checks,failures);
    return failures?1:0;
}
