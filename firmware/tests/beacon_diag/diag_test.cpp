// SPDX-License-Identifier: GPL-3.0-or-later
// Host only: no radio, serial port or board. Exercises the BGD1 sender summary
// against the real StudioBeacon, StudioGPSPort, StudioGPS and StudioBeaconWire,
// plus StudioRelay with -DSTUDIO_RELAY. Build and run through run.py.
// The fixed seeds and keys are public test vectors. Never use them for RF.
#define HARNESS_WIRE FlakyWire  // the production encoder with an injectable failure
#include "harness.h"

static uint32_t be(const Vec& r, size_t at, size_t n) {
    uint32_t v=0;
    for (size_t i=0;i<n;++i) v=v<<8|r.at(at+i);
    return v;
}
struct Diag { Vec raw; string text; uint32_t uptime=0; };
// Decode the 49-byte BGD1 reply into one comparable line.
static Diag diag(Beacon& b=tx, const char *fixture=nullptr) {
    Diag d;
    d.raw=send(head("BGD1",1),b);
    if (fixture) {
        std::printf("FIXTURE %s ",fixture);
        for (char c:lastFrame) std::printf("%02x",unsigned(uint8_t(c)));
        std::printf("\n");
    }
    check(d.raw.size()==49 && d.raw[13]==0,"BGD1 reply size and result");
    if (d.raw.size()!=49) return d;
    auto t=[&](size_t at){ const uint32_t v=be(d.raw,at,2); return v==0xffff?string("-"):std::to_string(v); };
    char line[320];
    std::snprintf(line,sizeof line,"state=%u reason=%u tag=%08x flags=%u secs=%u first=%s last=%s "
        "epochs=%u gap=%u encodes=%u handoffs=%u aged=%u withdrawn=%u wait=%u ok=%u failed=%u",
        d.raw[14],d.raw[15],unsigned(be(d.raw,16,4)),d.raw[24],unsigned(be(d.raw,25,2)),
        t(27).c_str(),t(29).c_str(),unsigned(be(d.raw,31,2)),unsigned(be(d.raw,33,2)),
        unsigned(be(d.raw,35,2)),unsigned(be(d.raw,37,2)),unsigned(be(d.raw,39,2)),
        unsigned(be(d.raw,41,2)),unsigned(be(d.raw,43,2)),unsigned(be(d.raw,45,2)),
        unsigned(be(d.raw,47,2)));
    d.text=line;
    d.uptime=be(d.raw,20,4);
    return d;
}
static void same(const Diag& d, const string& want, const string& label) {
    check(d.text==want,label);
    if (d.text!=want) std::fprintf(stderr,"  want %s\n  got  %s\n",want.c_str(),d.text.c_str());
}
static string tag(const Vec& request) {
    char s[9];
    std::snprintf(s,sizeof s,"%08x",unsigned(be(request,5,4)));
    return s;
}
static const char *none="flags=0 secs=0 first=- last=- epochs=0 gap=0 encodes=0 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0";

// Check the sender object's representation, independent of the public reply.
static bool retainsEpoch(uint32_t epoch) {
    const unsigned char *data=reinterpret_cast<const unsigned char *>(&tx);
    for (size_t i=0;i+sizeof(epoch)<=sizeof(tx);++i)
        if (!std::memcmp(data+i,&epoch,sizeof(epoch))) return true;
    return false;
}

static void queries() {
    clockMs=1000;
    const Vec before=send(head("BGS1",1));
    Diag d=diag(tx,"boot");
    same(d,string("state=0 reason=0 tag=00000000 ")+none,"no session since boot");
    check(d.uptime==1000,"uptime is millis at the reply");
    Vec q=head("BGD1",2);
    Vec r=send(q);
    std::printf("FIXTURE invalid_op ");
    for (char c:lastFrame) std::printf("%02x",unsigned(uint8_t(c)));
    std::printf("\n");
    bool zero=r.size()==49 && r[13]==1;
    for (size_t i=14;zero && i<49;++i) zero=!r[i];
    check(zero,"unknown operation refused without data");
    q=head("BGD1",1); q.push_back(0);
    r=send(q);
    check(r.size()==49 && r[13]==1 && !r[14] && !be(r,20,4),"oversized query refused without data");
    q=head("BGD1",1); q.pop_back();
    check(send(q).empty(),"short query is silent");
    q=head("BGD1",1); q[12]=3;
    check(send(q).empty(),"another board's serial is silent");
    for (const char *magic:{"BGD2","bgd1","BGDX","BGD"}) check(send(head(magic,1)).empty(),"unknown magic is silent");
    // Partial input: a stalled frame and a transport change both discard it.
    for (bool stall:{true,false}) {
        const Vec raw=frame(head("BGD1",1));
        Serial.reply.clear();
        feed(tx,raw,0,6);
        if (stall) step(1501); else tx.interrupt();
        feed(tx,raw,6);
        check(Serial.reply.empty(),"partial query discarded");
    }
    Serial.reply.clear();
    for (int i=0;i<140;++i) tx.usb(i==0?FEND:i==1?CMD_BEACON:uint8_t('B'),gpsPort);
    tx.usb(FEND,gpsPort);
    check(Serial.reply.empty(),"overlong frame discarded");
    const Vec after=send(head("BGS1",1));
    check(Vec(before.begin()+13,before.end())==Vec(after.begin()+13,after.end()),"queries leave BGS1 status unchanged");
}

static void noFix() {
    radio_online=true;
    const Vec p=prepare(1,3,60);
    const Vec prepared=send(p);
    check(prepared.size()==117 && !prepared[13],"prepare");
    same(diag(),"state=1 reason=0 tag="+tag(p)+" "+none,"prepared record carries the prepare nonce");
    check(start(prepared).at(13)==0,"start");
    same(diag(),"state=2 reason=0 tag="+tag(p)+" flags=1 secs=0 first=- last=- epochs=0 gap=0 "
         "encodes=0 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0","running");
    input(gga("4807.038,N,01131.000,E","0","123500"));
    advance(30000);
    same(diag(tx,"running_no_fix"),"state=2 reason=0 tag="+tag(p)+" flags=1 secs=30 first=- last=- epochs=0 "
         "gap=0 encodes=0 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0","startup without a fix");
    advance(30000);
    const string ended="state=3 reason=1 tag="+tag(p)+" flags=1 secs=60 first=- last=- epochs=0 gap=0 "
        "encodes=0 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0";
    same(diag(tx,"expired_no_fix"),ended,"timed expiry without a fix");
    check(!tx.active() && !(send(head("BGS1",1)).at(14)&3),"BGS1 still reports the lease as over");
    advance(600000);
    same(diag(),ended,"summary kept after expiry");
}

static void pipeline() {
    const Vec p=prepare(2,3,120);
    check(start(send(p)).at(13)==0,"start pipeline session");
    const string t="state=2 reason=0 tag="+tag(p)+" flags=";
    uint8_t out[243];
    advance(1000); report("123501");
    same(diag(),t+"7 secs=1 first=1 last=1 epochs=1 gap=0 encodes=1 handoffs=0 aged=0 withdrawn=0 "
         "wait=0 ok=0 failed=0","first fresh fix encoded and queued");
    advance(200);
    check(tx.take(out)==227,"handoff");
    tx.completed(true);
    advance(800); report("123502");
    advance(1000); report("123503");
    advance(1000); report("123504");
    same(diag(),t+"3 secs=4 first=1 last=4 epochs=4 gap=1 encodes=1 handoffs=1 aged=0 withdrawn=0 "
         "wait=200 ok=1 failed=0","interval holds fresh epochs without encoding");
    // The interval ends mid-epoch, so the older fresh fix is encoded. The next
    // epoch's first sentence withdraws it before any handoff (existing scheduler).
    advance(500);
    check(tx.pending(),"older fresh fix encoded when the interval ends");
    advance(500); report("123505");
    check(tx.pending(),"next epoch withdrew it and encoded its own");
    input(rmc("151226","123505","V"));
    check(!tx.pending(),"void RMC withdraws it");
    // Intermittent fix: three seconds with no fresh epoch, then a failed send.
    advance(3000); report("123508");
    advance(100);
    check(tx.take(out)==227,"second handoff");
    tx.completed(false);
    same(diag(),t+"3 secs=8 first=1 last=8 epochs=6 gap=3 encodes=4 handoffs=2 aged=0 withdrawn=2 "
         "wait=200 ok=1 failed=1","intermittent fix, success and failure");
    // Channel unavailable: nothing drains the queue before the report ages out.
    advance(3000); report("123511");
    check(tx.pending(),"third report waits for the channel");
    advance(2000);
    check(!tx.pending(),"aged out");
    same(diag(),t+"3 secs=13 first=1 last=11 epochs=7 gap=3 encodes=5 handoffs=2 aged=1 withdrawn=2 "
         "wait=200 ok=1 failed=1","channel unavailable");
    report("123512");
    check(tx.pending(),"fourth report queued");
    const uint32_t epoch=1797338112U; // The synthetic RMC at 2026-12-15 12:35:12 UTC.
    check(retainsEpoch(epoch),"sender holds the current epoch while running");
    check(send(head("BGS1",4)).at(13)==0,"operator stop");
    check(!retainsEpoch(epoch),"stop clears the sender's absolute GPS epoch");
    // encodes = handoffs + aged + withdrawn + the report dropped at stop (flag 8)
    const string ended="state=3 reason=3 tag="+tag(p)+" flags=9 secs=13 first=1 last=13 epochs=8 gap=3 "
        "encodes=6 handoffs=2 aged=1 withdrawn=2 wait=200 ok=1 failed=1";
    same(diag(tx,"usb_stop_counts"),ended,"stop keeps counts and marks the discarded report");
    // Kept until a new accepted prepare, never by status or a refused prepare.
    advance(600000);
    send(head("BGS1",1));
    check(send(prepare(3,2)).at(13)==1,"refused prepare");
    same(diag(),ended,"summary survives time, status and a refused prepare");
    const Vec next=prepare(4);
    check(send(next).at(13)==0,"restart");
    same(diag(),"state=1 reason=0 tag="+tag(next)+" "+none,"a new prepare starts a new record");
    send(head("BGS1",4));
}

static void reasons() {
    auto run=[](uint8_t seed){ const Vec p=prepare(seed); check(start(send(p)).at(13)==0,"start"); return tag(p); };
    auto ended=[](const string& id,int reason,int flags){
        return "state=3 reason="+std::to_string(reason)+" tag="+id+" flags="+std::to_string(flags)+
               " secs=0 first=- last=- epochs=0 gap=0 encodes=0 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0";
    };
    string id=run(10);
    check(tx.consumeButton(50),"button");
    same(diag(),ended(id,4,1),"button stop");
    id=run(11);
    tx.stop();
    same(diag(),ended(id,7,1),"firmware host or radio handler stop");
    id=run(12);
    radio_online=false; step();
    same(diag(),ended(id,5,1),"radio offline");
    radio_online=true;
    id=run(13);
    bt_state=BT_STATE_CONNECTED; step(); bt_state=0;
    same(diag(),ended(id,6,1),"ownership conflict");
    Vec p=prepare(14);
    send(p);
    advance(600000);
    same(diag(),ended(tag(p),2,0),"preparation expired before start");
    p=prepare(15);
    send(p);
    send(head("BGS1",4));
    same(diag(),ended(tag(p),3,0),"stopped before start");
    p=prepare(16);
    check(send(p).at(13)==0,"unstarted preparation");
    Vec bad=p;
    bad[5]^=1;  // A distinct replacement nonce.
    std::memset(bad.data()+45,0,64);
    check(send(bad).at(13)==5,"invalid replacement key");
    same(diag(tx,"setup_failed"),ended(tag(p),9,0),"failed replacement retires the previous preparation");
    id=run(17);
    failEncode=true;
    advance(1000); report("123600");
    failEncode=false;
    same(diag(tx,"encoder_failed"),"state=3 reason=8 tag="+id+" flags=1 secs=1 first=1 last=1 epochs=1 gap=0 "
         "encodes=1 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0","encoder failure");
}

static void readOnly() {
    const Vec p=prepare(20);
    check(start(send(p)).at(13)==0,"start");
    advance(1000); report("123700");
    clockMs+=2500;  // no service pass yet
    const string queued="state=2 reason=0 tag="+tag(p)+" flags=7 secs=3 first=1 last=1 epochs=1 gap=0 "
        "encodes=1 handoffs=0 aged=0 withdrawn=0 wait=0 ok=0 failed=0";
    same(diag(),queued,"BGD1 neither expires nor discards");
    same(diag(),queued,"repeated reads are identical");
    send(head("BGS1",1));
    check(!tx.pending(),"BGS1 status still applies expiry");
    same(diag(),"state=2 reason=0 tag="+tag(p)+" flags=3 secs=3 first=1 last=1 epochs=1 gap=0 "
         "encodes=1 handoffs=0 aged=1 withdrawn=0 wait=0 ok=0 failed=0","the next pass records the discard");
    send(head("BGS1",4));
}

static void rebootAndWrap() {
    {
        Beacon rebooted;  // RAM after a reset or power interruption
        same(diag(rebooted,"after_reboot"),string("state=0 reason=0 tag=00000000 ")+none,"nothing survives a reboot");
    }
    clockMs=UINT32_MAX-1500;
    const Vec p=prepare(30,3,60,true);
    check(start(send(p)).at(13)==0,"start before wrap");
    advance(1000); report("123800");
    advance(1000);
    uint8_t out[243];
    check(tx.take(out)==227,"handoff across wrap");
    tx.completed(true);
    advance(500);
    Diag d=diag(tx,"wrap");
    same(d,"state=2 reason=0 tag="+tag(p)+" flags=3 secs=2 first=1 last=1 epochs=1 gap=0 encodes=1 "
         "handoffs=1 aged=0 withdrawn=0 wait=1000 ok=1 failed=0","durations across millis wrap");
    check(d.uptime==999,"uptime wraps with millis");
    send(head("BGS1",4));
}
// A faulty receiver may step UTC faster than real time (a UART carries about 60
// fix pairs a second). No counter may wrap within one 3600 s lease.
static void runawayReceiver() {
    const Vec p=prepare(31,3,3600,true);
    check(start(send(p)).at(13)==0,"start for a runaway receiver");
    char t[7];
    for (unsigned i=0;i<70000;++i) {
        std::snprintf(t,sizeof t,"%02u%02u%02u",i/3600,i/60%60,i%60);
        report(t);
        step(40);
    }
    const Diag d=diag();
    check(be(d.raw,31,2)==0xffff,"fresh epochs saturate instead of wrapping");
    check(be(d.raw,35,2)==be(d.raw,37,2)+be(d.raw,39,2)+be(d.raw,41,2)+((d.raw[24]&4)?1:0),
          "every encode is still accounted for");
    check(tx.active() && be(d.raw,25,2)==2800,"still inside the lease");
    send(head("BGS1",4));
}

#ifdef STUDIO_RELAY
static Vec relay(int op) {
    Vec r=head("BRL1",op);
    if (op==2 || op==3) { r.resize(65); r[13]=FEND; r[29]=FESC; r[62]=60; r[64]=4; }
    return r;
}
static void roles() {
    const Vec p=prepare(40);
    check(start(send(p)).at(13)==0,"sender running");
    const string running=diag().text;
    check(send(relay(2)).at(13)==2,"relay refused while sender is prepared");
    same(diag(),running,"refused relay leaves the sender record");
    send(head("BGS1",4));
    const Diag ended=diag();
    check(send(relay(2)).at(13)==0 && send(relay(3)).at(13)==0 && tx.active(),"relay running");
    same(diag(),ended.text,"relay session leaves the sender summary");
    check(send(prepare(41)).at(13)==2,"sender refused while relay is prepared");
    check(tx.consumeButton(50) && !tx.active(),"button stops the relay");
    check(send(relay(2)).at(13)==0 && send(relay(3)).at(13)==0,"relay again");
    advance(60000);
    check(!tx.active(),"relay lease ends");
    same(diag(),ended.text,"relay stop and expiry leave the sender summary");
}
#endif

static void failedSetup() {
    const Vec bad=prepare(50,3,60,false);
    Beacon clean;
    check(send(bad,clean).at(13)==5,"first request rejected");
    same(diag(clean),string("state=0 reason=0 tag=00000000 ")+none,"failure cannot create a session");
    const Diag before=diag();
    check(before.raw.at(14)==3,"previous accepted session is complete");
    check(send(bad).at(13)==5,"setup rejected after completion");
    same(diag(),before.text,"failed key setup must preserve the completed summary");
}

int main() {
    queries();
    noFix();
    pipeline();
    reasons();
    readOnly();
    rebootAndWrap();
    runawayReceiver();
#ifdef STUDIO_RELAY
    roles();
#endif
    failedSetup();
    std::printf("%u diagnostics checks, %u failures\n",checks,failures);
    return failures?1:0;
}
