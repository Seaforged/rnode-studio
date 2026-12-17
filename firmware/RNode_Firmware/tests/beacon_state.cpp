// SPDX-License-Identifier: GPL-3.0-or-later
// Real USB recognizer, L76 parser and scheduler. Deterministic mock encoder.
#define STUDIO_BATTERY_GPS 1
#define main gps_regression_main
#include "gps_test.cpp"
#undef main
#include <vector>

static bool promisc=false,implicit=false;
static uint32_t lora_bitrate=3125;
static const uint8_t CMD_BEACON=0x77;
#include "../StudioBeacon.h"

static unsigned encoded=0;
struct MockWire {
    uint8_t pub[64]={},dst[16]={};
    void clear(){memset(pub,0,64);memset(dst,0,16);}
    bool begin(const uint8_t* seed,const uint8_t* key){
        if(seed[0]!=FEND||seed[1]!=FESC||!key[0])return false;
        memset(pub,FEND,64); memset(dst,FESC,16); return true;
    }
    const uint8_t* publicKey(){return pub;}
    const uint8_t* destination(){return dst;}
    size_t encode(uint8_t *out,const uint8_t *frame,const uint8_t *via){
        check((frame[4]&39)==39,"only signed fresh fixes with date");
        ++encoded;
        memset(out,42,243);
        return via?243:227;
    }
};
using Beacon=StudioBeacon<MockWire>;
using Vec=std::vector<uint8_t>;
static StudioGPSPort gpsPort;
static Beacon tx;
static Vec control(int op,int interval=3,int duration=60){
    Vec p={'B','G','S','1',uint8_t(op),1,FEND,FESC,0,0,0,0,4};
    if(op==2){
        p.resize(129);p[13]=FEND;p[14]=FESC;p[45]=42;
        p[125]=interval>>8;p[126]=interval;
        p[127]=duration>>8;p[128]=duration;
    }else if(op==3){p.resize(77,FEND);p.resize(93,FESC);}
    return p;
}
static Vec frame(const Vec& input){
    Vec raw={FEND,CMD_BEACON};
    for(uint8_t b:input){
        if(b==FEND||b==FESC) { raw.push_back(FESC);raw.push_back(b==FEND?TFEND:TFESC); }
        else raw.push_back(b);
    }
    raw.push_back(FEND);return raw;
}
static Vec send(const Vec& p){
    Serial.reply.clear();
    for(uint8_t b:frame(p)) check(tx.usb(b,gpsPort)==(b!=FEND),"private bytes consumed");
    if(Serial.reply.empty())return {};
    const string& r=Serial.reply;
    check(uint8_t(r[0])==FEND && uint8_t(r[1])==CMD_BEACON && uint8_t(r.back())==FEND,"framing");
    Vec reply;
    for(size_t i=2;i+1<r.size();++i){
        uint8_t b=r[i];
        if(b==FESC)b=uint8_t(r.at(++i))==TFEND?FEND:FESC;
        reply.push_back(b);
    }
    check(reply.size()==(p[1]=='R'?71U:117U) && !memcmp(reply.data(),p.data(),13),"nonce and serial echoed");
    return reply;
}
static void step(uint32_t ms=0){
    clockMs+=ms;
    gpsPort.service(); tx.service(gpsPort);
}
static void input(const string& nmea){
    Serial1.queue=nmea;
    while(Serial1.available()) step();
}
static void report(const char* t){
    input(rmc("151226",t)+gga("4807.038,N,01131.000,E","1",t));
}
static void start(bool routed=false){
    auto config=control(2);config[109]=routed;
    check(send(config).at(13)==0 && !tx.active(),"prepare is silent");
    check(send(control(3)).at(14)==3 && tx.active(),"explicit activation");
}
#ifdef STUDIO_RELAY
#include "relay_cases.h"
#endif
int main(){
    uint8_t out[243];
    auto p=control(2);
    check(send(control(1)).at(14)==0 && !tx.pending(),"off on boot");
    p[12]=3;
    check(send(p).empty(),"different board ignored");
    for(int period:{2,301})check(send(control(2,period)).at(13)==1,"interval bounds");
    for(int duration:{59,3601})check(send(control(2,3,duration)).at(13)==1,"duration bounds");
    for(bool interrupt:{false,true}) {
        Vec raw=frame(control(2)); size_t k=40;
        for(size_t i=0;i<k;++i)tx.usb(raw[i],gpsPort);
        if(interrupt)tx.interrupt();else step(1501);
        for(size_t i=k;i<raw.size();++i)tx.usb(raw[i],gpsPort);
        check(send(control(1)).at(14)==0,"partial request discarded");
    }
    check(send(control(2)).at(14)==1,"prepared");
    check(send(control(3)).at(13)==3 && !tx.active(),"offline");
    radio_online=true;
    lora_bitrate=2499;
    check(send(control(3)).at(13)==6 && !tx.active(),"slow profile refused");
    lora_bitrate=2500;
    p=control(3);p[15]^=1;
    check(send(p).at(13)==4 && !tx.active(),"mismatched session");
    step(600000);
    check(send(control(3)).at(13)==4,"expired preparation");
    clockMs=UINT32_MAX-2000;
    start();
    Canvas screen;
    check(tx.overlay(screen,false,"9062") && screen.rows.empty(),"visibility probe never paints sender");
    check(tx.overlay(screen,true,"9062") &&
          screen.rows=="9062\nGPS SHARE\n01:00 left\nSEARCH\nTX 0\nBTN stops\n","sender ID and controls");
    for (bool *flag:{&disp_ext_fb,&firmware_update_mode,&radio_error,&bt_allow_pairing}) {
        screen.rows="unchanged";
        *flag=true;
        check(!tx.overlay(screen,true,"9062") && screen.rows=="unchanged","sender respects display ownership");
        *flag=false;
    }
    check(send(control(3)).at(13)==2,"running start refused");
    input(gga());
    check(!tx.pending()&&!encoded,"no UTC");
    input(rmc("151226","123519"));
    check(tx.pending()&&tx.take(out)==227 && tx.take(out)==0,"one direct datagram");
    tx.completed(true);
    check(send(control(1)).at(20)==1,"count");
    step(1000); report("123520");
    check(!tx.pending(),"rate limit");
    step(2001);report("123522");
    check(tx.pending(),"resumes across millis wrap");
    clockMs+=2000;
    check(!tx.take(out),"busy-channel expiry at send");
    step(1000);report("123525");
    check(tx.pending(),"pending");
    input(rmc("151226","123525","V"));
    check(!tx.pending(),"void withdraws queued fix");
    step(3000);report("123528");
    check(tx.pending(),"new fix");
    Vec off=send(control(4));
    check(off[14]==0 && !tx.take(out) && !tx.active(),"stop cancels queue");
    for(size_t i=21;i<117;++i)check(off[i]==0,"public material cleared");
    start(true);report("123529");
    check(tx.take(out)==243,"via");
    step(60000);check(!tx.active()&&!tx.pending(),"lease expired");
    step(20);
    check(tx.consumeButton(200),"press begun during lease");
    check(!tx.consumeButton(10),"subsequent click");
    start();report("123530");
    check(tx.consumeButton(50) && !tx.active() && !tx.pending(),"physical stop");
    start();report("123531");
    bt_state=BT_STATE_CONNECTED;
    check(!tx.take(out)&&!tx.active(),"BLE takeover cancels queued report");
    bt_state=0;
    start();wifiHost=true;step();check(!tx.active(),"TCP ownership");
    wifiHost=false;
    start();promisc=true;step();check(!tx.active(),"promiscuous mode");
    promisc=false;
    // GGA and RMC arrive separately. A transmission near the end of
    // a UTC second puts the next deadline just before a new GGA breaks
    // the date match. A discarded report must not consume the next slot.
    clockMs=UINT32_MAX-2200;
    start();
    input(gga("4807.038,N,01131.000,E","1","123540"));
    step(400); input(rmc("151226","123540"));
    step(500); check(tx.take(out)==227,"late first handoff");
    step(100);
    for(const char* t:{"123541","123542","123543"}){
        input(gga("4807.038,N,01131.000,E","1",t));
        step(400); input(rmc("151226",t));
        check(!tx.pending(),"interval since handoff");
        if(t[5]!='3')step(600);
    }
    step(499); check(!tx.pending(),"one ms before deadline");
    step(1); check(tx.pending(),"due before epoch change");
    step(100); input(gga("4807.038,N,01131.000,E","1","123544"));
    check(!tx.pending() && !tx.take(out),"unmatched UTC withdraws pending data");
    step(400); input(rmc("151226","123544"));
    check(tx.take(out)==227,"new paired epoch retries after discard");
    step(500); report("123545");
    check(!tx.pending(),"a handoff consumes the interval even with no completion");
    step(2500); report("123548");
    check(tx.pending(),"next handoff eligible at the original limit");
    input(rmc("151226","123548","V"));
    const unsigned attempts=encoded;
    report("123549");
    step(249); check(!tx.pending() && encoded==attempts,"bound work after invalidation");
    step(1);check(tx.pending() && encoded==attempts+1,"retry on a new epoch after cooldown");
    send(control(4));
    start();radio_online=false;step();check(!tx.active(),"standby");
#ifdef STUDIO_RELAY
    relayCases();
#endif
    std::printf("%u repeated checks, %u failures\n",checks,failures);
    return failures?1:0;
}
