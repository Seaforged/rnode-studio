// SPDX-License-Identifier: GPL-3.0-or-later
// Host-only. Run from the firmware root:
// g++ -std=c++11 -Wall -Wextra -Werror tests/gps_test.cpp -o /tmp/gps_test && /tmp/gps_test
#include "../StudioGPS.h"
#include <array>
#include <cstdio>
#include <cstring>
#include <string>

using std::string;
using Frame = std::array<uint8_t,32>;
static unsigned checks, failures;
static void check(bool ok, const string& label) {
    ++checks;
    if (!ok) {
        ++failures;
        std::fprintf(stderr, "FAIL %s\n", label.c_str());
    }
}
static uint32_t readBE(const Frame& f, int at, int size=4) {
    uint32_t n=0;
    for (int i=0; i<size; ++i) n=(n<<8)|f.at(at+i);
    return n;
}
static Frame sample(StudioGPS& gps, uint32_t now, bool on=true) {
    Frame f;
    f.fill(0xa5);
    gps.snapshot(f.data(),now,on);
    return f;
}
static string sentence(const string& body) {
    unsigned char sum=0;
    for (char c:body) sum ^= c;
    char tail[8];
    std::snprintf(tail,sizeof tail,"*%02X\r\n",unsigned(sum));
    return "$"+body+tail;
}
static void feed(StudioGPS& gps, const string& bytes, uint32_t t) {
    for (char c:bytes) gps.feed(c,t);
}
static string gga(const string& coords="4807.038,N,01131.000,E", const string& q="1",
                  const string& t="123519", const string& extras="08,0.9,545.4,M") {
    return sentence("GNGGA,"+t+","+coords+","+q+","+extras+",46.9,M,,");
}
static string rmc(const string& day="010100", const string& time="123519.00", const string& status="A") {
    return sentence("GPRMC,"+time+","+status+",4807.038,N,01131.000,E,0.00,0.00,"+day+",,,A");
}
static bool redacted(const Frame& f) {
    if ((f[4]&0x3c) || f[6] || readBE(f,8)!=UINT32_MAX) return false;
    for (int i=12; i<30; ++i) if (f[i]) return false;
    return true;
}
static void wire() {
    StudioGPS gps;
    Frame f=sample(gps,0);
    check(std::memcmp(f.data(),"GPS\1",4)==0 && f[4]==1 && f[7]==0 && redacted(f),"empty snapshot");
    // Fixed checksum from the classic GP example, independent of the generator.
    feed(gps,"$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47\r\n",10);
    f=sample(gps,14);
    check(f[4]==0x5f && f[5]==8 && f[6]==1 && readBE(f,8)==4 && readBE(f,30,2)==1,"flags, age, satellites, quality and count");
    check(readBE(f,12)==481173000 && readBE(f,16)==115166667,"north east rounding");
    check(readBE(f,20)==54540 && readBE(f,24,2)==90,"altitude cm and HDOP hundredths");
    feed(gps,rmc(),15);
    f=sample(gps,16);
    check(f[4]==0x7f && readBE(f,26)==946730119 && readBE(f,30,2)==2,"2000 Jan 1 12:35:19 UTC");
    f=sample(gps,16,false);
    check(!f[4] && !f[5] && redacted(f),"off does not expose fix");
    feed(gps,gga("3450.000,S,05822.500,W","5","123520.5","12,1.23,-14.75,M"),20);
    f=sample(gps,21);
    check(f[6]==5 && !(f[4]&32) && readBE(f,26)==0,"different fix epoch clears UTC");
    check(readBE(f,12)==uint32_t(-348333333) && readBE(f,16)==uint32_t(-583750000),"signed south west");
    check(readBE(f,20)==uint32_t(-1475) && readBE(f,24,2)==123,"signed negative altitude");
    feed(gps,gga("0000.000,N,00000.000,E","2","000000",",,123.4,F"),22);
    f=sample(gps,22);
    check(f[4]==7 && f[6]==2 && !readBE(f,12) && !readBE(f,16) &&
          !readBE(f,20) && !readBE(f,24,2),"zero coordinates valid, unknown units and absent data cleared");
    feed(gps,gga("9000.000,S,18000.000,E","4"),23);
    f=sample(gps,23);
    check(f[6]==4 && readBE(f,12)==uint32_t(-900000000) && readBE(f,16)==1800000000,"poles and antimeridian");
    feed(gps,gga("8959.999999,N,17959.999999,W","3","123521"),24);
    f=sample(gps,24);
    check(f[6]==3 && readBE(f,12)==900000000 && readBE(f,16)==uint32_t(-1800000000),"rounding up to boundary");
}
static void validation() {
    for (const char* p: {"9000.01,N,00000,E","0000,N,18000.01,E","9000.000000001,N,00000,E",
            "0000,N,18000.000000001,E","9100,N,00000,E","0000,N,18100,E","1260,N,00100,E",
            "0000,N,00960,E","0000,E,00000,E","0000,N,00000,N","0000,NS,00000,E","0000,,00000,E",
            "0000,N,00000,","0000,N,,E",",N,00000,E","-100,N,00000,E","000,N,00000,E","0000,N,0000,E",
            "0000.,N,00000,E","0000.0123456789,N,00000,E","0000.00x,N,00000,E","0000,N,00000.2e1,E"}) {
        // A new epoch, so only the field under test can cause the rejection.
        StudioGPS gps;
        feed(gps,gga()+gga(p,"1","123520"),1);
        check(redacted(sample(gps,1)),string("reject coordinate ")+p);
    }
    for (const char* q: {"0","6","7","8","9","-1","11","A",""}) {
        StudioGPS gps;
        feed(gps,gga()+gga("0000,N,00000,E",q,"123520"),1);
        check(redacted(sample(gps,1)),string("reject non-GNSS quality ")+q);
    }
    for (const char* t: {"240000","126000","125960","123519.","12A456","12345","123519X",""}) {
        StudioGPS gps;
        feed(gps,gga()+gga("0000,N,00000,E","1",t),1);
        check(redacted(sample(gps,1)),string("reject malformed time ")+t);
    }
    StudioGPS gps;
    feed(gps,gga("0000,N,00000,E","1","120000","100,655.36,99999999.99,M"),2);
    check(sample(gps,2)[4]==7,"overflowing optional fields omitted");
    feed(gps,gga()+sentence("GPGGA,123520"),3);
    check(redacted(sample(gps,3)),"truncated GGA clears previous fix");
}
static void dates() {
    StudioGPS gps;
    feed(gps,rmc("290224"),1);
    check(redacted(sample(gps,1)),"RMC alone cannot establish fix");
    feed(gps,gga(),2);
    check(readBE(sample(gps,2),26)==1709210119,"leap day 2024 UTC before GGA");
    for (const char* date: {"290223","310424","000124","011324","320124","2902","2902AA",""}) {
        feed(gps,rmc(date),3);
        Frame f=sample(gps,3);
        check((f[4]&4) && !(f[4]&32) && !readBE(f,26),string("reject date ")+date);
    }
    feed(gps,rmc("311299","235959")+gga("0000,N,00000,E","1","235959"),4);
    check(readBE(sample(gps,4),26)==4102444799U,"end 2099 unsigned epoch");
    feed(gps,rmc("311299","235959","V"),5);
    check(redacted(sample(gps,5)),"void RMC clears fix immediately");
}
static void framing() {
    const string line=gga();
    string bad=line;
    bad[bad.size()-3]^=1;
    for (const string& input: {bad,line.substr(0,line.size()-5)+"\n",line.substr(0,line.size()-5)+"*ZZ\r\n",
            line.substr(0,line.size()-5)+"*0\n",line.substr(0,line.size()-2)+"JUNK\n",
            line.substr(0,15)+char(0)+line.substr(15),line.substr(0,15)+char(0xff)+line.substr(15),
            sentence("GPGGA,"+string(135,'X')),sentence("GPGGA,123*45"),sentence("XXGGA,123519")}) {
        StudioGPS gps;
        feed(gps,input,1);
        Frame f=sample(gps,1);
        check(f[4]==1 && !readBE(f,30,2) && redacted(f),"reject corrupt or unsupported sentence");
        feed(gps,"noise$GPGGA,partial"+line,2);
        check(sample(gps,2)[4]&4,"resynchronize at next dollar");
    }
    StudioGPS gps;
    feed(gps,line.substr(0,16),1);
    check(redacted(sample(gps,1)),"fragment pending");
    feed(gps,line.substr(16),80);
    check(sample(gps,80)[4]&4,"fragmented line recovered");
    feed(gps,bad,4090);
    check(readBE(sample(gps,4090),8)==4010,"checksum failure does not refresh age");
    StudioGPS partial;
    feed(partial,line.substr(0,line.size()-2),10);
    partial.tick(7000);
    feed(partial,"\r\n",7001);
    check(redacted(sample(partial,7001)),"old incomplete sentence cannot become a new fix");
}
static void timing() {
    StudioGPS gps;
    const uint32_t t=UINT32_MAX-2000U;
    feed(gps,rmc(),t-500);
    feed(gps,gga(),t);
    check(readBE(sample(gps,t+2500),8)==2500,"millis wrap maintains age");
    feed(gps,sentence("GPGSV,1,1,00"),t+4900);
    Frame f=sample(gps,t+4999);
    check(f[4]==0x5f && readBE(f,8)==4999 && !readBE(f,26),"fix live at 4999 ms, independent UTC expiry");
    f=sample(gps,t+5000);
    check(f[4]==3 && redacted(f),"fix expires at 5000 ms, GSV keeps link live, not position or satellites");
    f=sample(gps,t+9900);
    check(f[4]==1 && redacted(f),"all telemetry expired at 5000 ms");
    f=sample(gps,t+1);
    check(f[4]==1 && redacted(f),"expired fix stays expired after another wrap");
}
static void walkFeed(StudioGPS& gps, StudioGPSObservations& walk, const string& bytes, uint32_t t) {
    for (char c:bytes) gps.feed(c,t,&walk);
}
static void epochs() {
    StudioGPS gps;
    StudioGPSObservations walk;
    const string same=gga();
    bool withdrawn=true;
    for (uint32_t i=0; i<61; ++i) {
        walkFeed(gps,walk,same,i*1000);
        const Frame f=sample(gps,i*1000+1);
        if (!i) check((f[4]&4) && readBE(f,8)==1,"first epoch is a fix");
        else withdrawn=withdrawn && redacted(f) && !(f[4]&64);
    }
    check(withdrawn,"each repeated UTC epoch withdraws fix and satellites");
    check(walk.fixes==1 && walk.first==0 && walk.last==0,"61 repeated epochs never count or refresh");
    check(readBE(sample(gps,60001),30,2)==61,"repeats still counted as NMEA sentences");
    walkFeed(gps,walk,gga("4807.038,N,01131.000,E","1","123520"),61000);
    check(readBE(sample(gps,61000),8)==0 && walk.fixes==2,"next epoch after repeats is a new fix");

    const string at="4807.038,N,01131.000,E";
    StudioGPS v;
    feed(v,rmc("010100","123519.00","V")+gga(),1);
    check(redacted(sample(v,1)),"void RMC before same-epoch GGA wins");
    feed(v,gga(at,"1","123520"),2);
    check(sample(v,2)[4]&4,"void RMC blocks only its own epoch");
    feed(v,gga(at,"1","123521.5")+rmc("010100","123521.50","V"),3);
    check(redacted(sample(v,3)),"void RMC after same-epoch GGA wins, fractional epoch");
    feed(v,gga(at,"1","123522.5")+rmc("010100","123522.6","V"),4);
    check(redacted(sample(v,4)),"void RMC of any epoch still withdraws");
    feed(v,gga(at,"1","123523"),5);
    feed(v,sentence("GNRMC,,V,,,,,,,,,,N"),6);
    check(redacted(sample(v,6)),"void RMC without UTC withdraws");
    feed(v,gga(at,"1","123524"),7);
    check(sample(v,7)[4]&4,"void RMC without UTC blocks no later epoch");
    feed(v,gga(at,"1",""),8);
    check(redacted(sample(v,8)),"GGA without UTC is no fix");

    StudioGPS m;
    StudioGPSObservations mw;
    walkFeed(m,mw,rmc("311223","235959.00")+gga(at,"1","235959"),1);
    walkFeed(m,mw,rmc("010124","000000.00")+gga(at,"1","000000"),1001);
    Frame f=sample(m,1001);
    check((f[4]&36)==36 && readBE(f,26)==1704067200 && mw.fixes==2,"midnight is a new epoch with the new date");
    walkFeed(m,mw,gga(at,"1","000000"),2001);
    check(redacted(sample(m,2001)) && mw.fixes==2,"repeat after midnight withdraws");

    StudioGPS longRun;
    const uint32_t start=UINT32_MAX-2000U;
    feed(longRun,rmc("151226","123519","V"),start);
    feed(longRun,gga(at,"1","123520"),start+6000U);
    check(sample(longRun,start+6000U)[4]&4,"different GGA after delayed delivery recovers");
    feed(longRun,gga(),start+7000U);
    check(redacted(sample(longRun,start+7000U)),"late adjacent GGA still blocked by void RMC");
    feed(longRun,gga(at,"1","123518"),start+86399000U);
    feed(longRun,rmc("161226","123519")+gga(),start+86400000U);
    check((sample(longRun,start+86400000U)[4]&36)==36,
          "continuous operation does not veto yesterday's time after recovery");

    StudioGPS frozen;
    feed(frozen,rmc("151226","123519","V"),start);
    frozen.tick(start+86400000U);
    feed(frozen,gga(),start+86400000U);
    check(redacted(sample(frozen,start+86400000U)),"time alone cannot release a frozen void epoch");
}
using Sky = std::array<uint8_t,12>;
static Sky sky(StudioGPS& gps, uint32_t now, bool on=true) {
    Sky f;
    f.fill(0xa5);
    gps.sky(f.data(),now,on);
    return f;
}
static Sky expectedSky(uint8_t flags, char id=0, uint8_t view=0, uint8_t peak=0,
                       uint16_t age=65535, uint16_t count=0) {
    return {{'S','K','Y',1,flags,uint8_t(id),view,peak,uint8_t(age>>8),uint8_t(age),
             uint8_t(count>>8),uint8_t(count)}};
}
static void skyData() {
    StudioGPS gps;
    check(sky(gps,0)==expectedSky(1),"initial SKY response");
    // Quectel L76K GNSS Protocol v1.1 section 2.2.3, fixed checksums.
    feed(gps,"$GPGSV,3,3,12,29,48,275,42,30,20,069,38,193,69,062,42,195,46,160,42,0*6A\r\n",10);
    check(sky(gps,16)==expectedSky(7,'P',12,42,6,1),"GPS/QZSS four groups plus signal ID");
    const Frame previous=sample(gps,16);
    feed(gps,"$BDGSV,4,1,16,01,43,135,36,03,54,193,36,04,31,120,34,06,43,189,35,0*7B\r\n",16);
    check(sky(gps,17)==expectedSky(7,'D',16,42,1,2),"BeiDou count replaces GPS, retains window peak");
    check(sample(gps,16)==previous,"BeiDou does not modify original GPS telemetry");
    feed(gps,sentence("GLGSV,2,2,05,65,90,359,99,1"),20);
    check(sky(gps,20)==expectedSky(7,'L',5,99,0,3),"GLONASS max C/N0 and partial final page");
    check(sky(gps,20,false)==expectedSky(0,0,0,0,65535,3),"disabled returns no observations");
    feed(gps,sentence("GPGSV,1,1,04,01,00,000,,02,00,000,00,03,00,000,22,04,00,000,33"),25);
    check(sky(gps,25)==expectedSky(7,'P',4,99,0,4),"all four records without signal ID");
    feed(gps,sentence("GPGSV,1,1,00,0"),30);
    check(sky(gps,30)==expectedSky(7,'P',0,99,0,5),"zero view does not erase recent C/N0");
    check(sky(gps,5019)==expectedSky(7,'P',0,99,4989,5),"peak live at 4999 ms");
    check(sky(gps,5020)==expectedSky(7,'P',0,33,4990,5),"peak expires at 5000 ms, next best remains");
    check(sky(gps,5025)==expectedSky(3,'P',0,0,4995,5),"later report does not refresh older peak");
    check(sky(gps,5030)==expectedSky(1,0,0,0,65535,5),"aged observations withheld at 5000 ms");
    feed(gps,sentence("BDGSV,1,1,02,01,01,001,,63,89,001,00,1"),6000);
    check(sky(gps,6000)==expectedSky(3,'D',2,0,0,6),"null and zero SNR, signal id not mistaken for SNR");
    feed(gps,gga()+rmc(),6001);
    check(sky(gps,6001)==expectedSky(3,'D',2,0,1,6),"GGA and RMC do not expose location or change GSV");
    check(readBE(sample(gps,6001),30,2)==6,"original NMEA count includes G* only");
}
static void skyInvalid() {
    StudioGPS gps;
    feed(gps,sentence("GPGSV,1,1,01,11,12,345,24"),100);
    const Sky baseline=expectedSky(7,'P',1,24,200,1);
    for (const char* body: {
        "GPGSV,1,1","GPGSV,0,0,00","GPGSV,1,0,00","GPGSV,1,2,00","GPGSV,2,1,00",
        "GPGSV,1,1,00,9","GPGSV,1,1,00,","GPGSV,1,1,00,0,1","GPGSV,1,1,00,00",
        "GPGSV,1,1,01","GPGSV,2,1,05,01,50,000,99","GPGSV,9,9,33,01,00,000,99",
        "GPGSV,1,1,02,01,10,004,99,01,00,009,44","GPGSV,1,1,01,02,02,000,99,0,1",
        "GPGSV,1,1,01,02,02,000,99,2","GPGSV,1,1,01,02,02,000,99,X",
        "GPGSV,1,1,01,00,12,345,99","GPGSV,1,1,01,33,12,345,99",
        "GLGSV,1,1,01,89,12,345,99","BDGSV,1,1,01,64,12,345,99",
        "GNGSV,1,1,01,01,00,000,99","GDGSV,1,1,01,01,00,000,99",
        "GPGSV,1,1,01,02,91,000,99","GPGSV,1,1,01,02,10,360,99",
        "GPGSV,1,1,01,02,10,001,100","GPGSV,1,1,01,02,10,001,-1",
        "GPGSV,1,1,01,02,10,001,1A","GPGSV,1,1,01,02,10,X,99",
        "GPGSV,1,1,01,02,X,,99","GPGSV,1,1,01,02,,360,99",
        "GPGSV,1,1,01,,,,99","GPGSV,1,1,01,02,91,,99",
        "GPGSV,1,1,01,02,10,010","GPGSV,1,1,01,02,10,010,99,0.5",
        "GPGSV,1,1,04,01,00,000,99,02,00,000,,03,00,000,00,04,00,000,44,0,0",
        "GPGSV,1,1,04,01,00,000,99,02,00,000,,03,00,000,00,04,00,000,X,0"}) {
        feed(gps,sentence(body),300);
        check(sky(gps,300)==baseline,string("invalid GSV rejected atomically ")+body);
    }
    feed(gps,"$GPGSV,1,1,01,11,12,345,99*zz\r\n",301);
    check(sky(gps,301)==expectedSky(7,'P',1,24,201,1),"no refresh from corrupt checksum");
    string msg=sentence("GPGSV,1,1,00");
    feed(gps,msg.substr(0,7),310);
    feed(gps,msg.substr(7),811);
    check(sky(gps,811)==expectedSky(7,'P',1,24,711,1),"partial GSV expiry");
    StudioGPS partial;
    feed(partial,sentence("GPGSV,1,1,01,02,,,,0"),1);
    check(sky(partial,1)==expectedSky(3,'P',1,0,0,1),"blank geometry and C/N0 imply no measured signal");
    feed(partial,sentence("GPGSV,1,1,03,01,10,,05,02,,050,18,03,,,29,1"),2);
    check(sky(partial,2)==expectedSky(7,'P',3,29,0,2),"missing one or both angles preserves measured C/N0");
}
static void skyWrap() {
    StudioGPS gps;
    const uint32_t t=UINT32_MAX-20;
    feed(gps,sentence("GPGSV,1,1,01,06,10,000,85"),t);
    feed(gps,sentence("BDGSV,1,1,01,06,10,000,03"),t+500);
    check(sky(gps,t+501)==expectedSky(7,'D',1,85,1,2),"peak and age cross millis wrap");
    check(sky(gps,t+5001)==expectedSky(7,'D',1,3,4501,2),"pre-wrap peak expires independently");
    gps.tick(t+5501);
    check(sky(gps,t+501)==expectedSky(1,0,0,0,65535,2),"expired state stays expired through full wrap");
    string empty=sentence("GPGSV,1,1,00");
    feed(gps,empty,t+502);
    check(sky(gps,t+502)==expectedSky(3,'P',0,0,0,3),"no stale peak after wrap");
    for (unsigned i=3; i<65535; ++i) feed(gps,empty,t+503);
    check(sky(gps,t+503)==expectedSky(3,'P',0,0,0,65535),"count 65535");
    feed(gps,empty,t+504);
    check(sky(gps,t+504)==expectedSky(3,'P',0,0,0,0),"count wraps to zero");
}

// Host doubles exercise request handling and replies. They do not model voltage,
// Arduino UART driver buffering or delivery through the real USB stack.
#define BOARD_HELTEC32_V4 0x3f
#define BOARD_MODEL BOARD_HELTEC32_V4
#define CONFIG_IDF_TARGET_ESP32S3 1
#define ARDUINO_USB_CDC_ON_BOOT 1
static const uint8_t FEND=0xc0, FESC=0xdb, TFEND=0xdc, TFESC=0xdd, CMD_GPS=0x76;
enum { INPUT, OUTPUT, LOW, HIGH, SERIAL_8N1 };
static uint32_t clockMs;
static bool hw_ready=true, console_active=false, trusted=true;
enum {MODE_HOST=0x11, BT_STATE_PAIRING=2, BT_STATE_CONNECTED=3};
static uint8_t op_mode=MODE_HOST, bt_state=0;
static uint32_t bt_ssp_pin=0;
static bool bt_allow_pairing=false;
static bool device_init_done=true, disp_ready=true, radio_online=false, radio_error=false;
static bool firmware_update_mode=false, disp_ext_fb=false, recondition_display=false;
static bool wifiHost=false;
static bool wifi_host_is_connected() { return wifiHost; }
static uint32_t millis() { return clockMs; }
static bool device_firmware_ok() { return trusted; }
static void pinMode(int, int) {}
static void digitalWrite(int, int) {}
static struct {
    string reply;
    size_t limit=0;
    unsigned writes=0;
    size_t write(const uint8_t* p, size_t n) {
        if (++writes==1 && limit && limit<n) n=limit;
        reply.append(reinterpret_cast<const char*>(p),n);
        return n;
    }
} Serial;
static struct {
    string queue;
    bool running=false;
    explicit operator bool() const { return running; }
    void setRxBufferSize(size_t) {}
    void begin(int baud, int format, int rx, int tx) {
        check(baud==9600 && format==SERIAL_8N1 && rx==39 && tx==38,"R2 UART configuration");
        running=true;
    }
    void end() { running=false; queue.clear(); }
    int available() const { return int(queue.size()); }
    int read() {
        if (queue.empty()) return -1;
        int c=uint8_t(queue.front());
        queue.erase(0,1);
        return c;
    }
} Serial1;
static bool bt_ready=false;
static char bt_devname[11]="RNode A0FF";
static const uint8_t ADDR_SERIAL=3;
static uint8_t eeprom_addr(uint8_t n) { return n; }
static struct {
    std::array<uint8_t,4> serial{{0,0,0,4}};
    uint8_t read(uint8_t n) {
        const bool valid=n>=ADDR_SERIAL && n<ADDR_SERIAL+serial.size();
        check(valid,"only read device serial");
        return valid ? serial[n-ADDR_SERIAL] : 0;
    }
} EEPROM;
#include "../StudioGPSPort.h"

static void request(StudioGPSPort& p, uint8_t query=1) {
    Serial.reply.clear();
    for (uint8_t b: {FEND,CMD_GPS,query,FEND}) p.usb(b);
}
template <size_t N=32>
static std::array<uint8_t,N> decode() {
    const string& raw=Serial.reply;
    std::array<uint8_t,N> f={};
    if (raw.size()<N+3 || raw.size()>2*N+3 || uint8_t(raw[0])!=FEND ||
        uint8_t(raw[1])!=CMD_GPS || uint8_t(raw.back())!=FEND) {
        check(false,"KISS frame header and bounds");
        return f;
    }
    size_t n=0;
    for (size_t i=2; i+1<raw.size(); ++i) {
        uint8_t b=uint8_t(raw[i]);
        if (b==FEND || n>=f.size()) {
            check(false,"unexpected frame boundary or length");
            return f;
        }
        if (b==FESC) {
            b=uint8_t(raw[++i]);
            check(b==TFEND || b==TFESC,"valid escape sequence");
            b=(b==TFEND)?FEND:FESC;
        }
        f[n++]=b;
    }
    check(n==N,"wire payload length");
    return f;
}
static void port() {
    StudioGPSPort p;
    p.stop();
    const auto originalSerial=EEPROM.serial;
    EEPROM.serial={{0,0xdb,0xc0,7}};
    request(p,6);
    check(decode<12>()==std::array<uint8_t,12>{{'R','I','D',1,0,0xdb,0xc0,7,'-','-','-','-'}},
          "unavailable Bluetooth name is explicit");
    bt_ready=true;
    request(p,6);
    check(decode<12>()==std::array<uint8_t,12>{{'R','I','D',1,0,0xdb,0xc0,7,'A','0','F','F'}},
          "actual Bluetooth suffix bound to serial including escapes");
    check(!Serial1.running,"ID read cannot start GNSS");
    EEPROM.serial=originalSerial;
    bt_ready=false;
    hw_ready=false; request(p); hw_ready=true;
    check(Serial.reply.empty() && !Serial1.running,"unready device");
    console_active=true; request(p); console_active=false;
    check(Serial.reply.empty() && !Serial1.running,"console active");
    trusted=false; request(p); trusted=true;
    check(Serial.reply.empty() && !Serial1.running,"firmware guard");
    p.usb(FEND); p.usb(CMD_GPS); p.usb(1); p.usb(0); p.usb(FEND);
    check(Serial.reply.empty() && !Serial1.running,"extra payload rejected");
    p.usb(FEND); p.usb(CMD_GPS); p.interruptRequest(); p.usb(1); p.usb(FEND);
    check(Serial.reply.empty() && !Serial1.running,"transport change cancels request");
    clockMs=UINT32_MAX-200;
    p.usb(FEND); p.usb(CMD_GPS); p.usb(1); clockMs+=501; p.usb(FEND);
    check(Serial.reply.empty() && !Serial1.running,"501 ms partial USB header expires across wrap");
    p.usb(FEND); p.usb(CMD_GPS); p.usb(1); clockMs+=500; p.usb(FEND);
    check(Serial1.running && decode()[4]==1,"bounded fragment at 500 ms starts UART");
    Serial.limit=7; Serial.writes=0;
    request(p);
    check(Serial.writes==2 && decode()[4]==1,"resume short USB write from suffix");
    Serial.limit=0;
    Serial1.queue=gga();
    p.service();
    for (uint8_t age: {FEND,FESC}) {
        clockMs=800+age;
        request(p);
        Frame f=decode();
        check((f[4]&4) && readBE(f,8)==age && readBE(f,12)==481173000,"KISS round trip for escaped age");
    }
    Serial1.queue=gga();
    clockMs+=1000;
    p.service();
    request(p);
    check(redacted(decode()) && Serial1.queue.empty(),"discard stale UART after stall");
    Serial1.queue=string(960,'x')+gga();
    p.service();
    request(p);
    check(redacted(decode()) && Serial1.queue.empty(),"discard large UART backlog");
    Serial1.queue=gga();
    p.service();
    clockMs+=119999;
    p.service();
    check(Serial1.running,"UART remains active before timeout");
    ++clockMs;
    p.service();
    check(!Serial1.running,"UART stops after 120 seconds");
    request(p);
    Frame f=decode();
    check(f[4]==1 && redacted(f) && readBE(f,30,2)==0,"restart clears previous fix and count");
    p.stop();
}
static void backlog() {
    StudioGPSPort p;
    p.stop();
    clockMs=0;
    request(p); // UART starts empty at 0
    const string fix=gga();
    Serial1.queue=string(835-fix.size(),'x')+fix; // all queued by t=900
    for (clockMs=900; clockMs<=6300; clockMs+=900) p.service(); // 128 bytes per call
    clockMs=6300;
    request(p);
    check(redacted(decode()),"835 byte backlog drained every 900 ms never reports a fresh fix");
    check(Serial1.queue.empty(),"backlog not seen empty for a second is discarded");

    clockMs=7300;
    p.service(); // seen empty at 7300
    Serial1.queue=string(150,'x')+fix;
    clockMs=7400;
    p.service(); // 128 bytes, still not empty
    clockMs=7500;
    p.service();
    request(p);
    check(readBE(decode(),8)==200,"age counts from the last empty UART check, not the read");
    p.stop();

    for (bool queued: {false,true}) for (bool noFix: {false,true}) {
        clockMs=UINT32_MAX-500U;
        request(p);
        Serial1.queue=noFix ? rmc("151226","123519","V") : gga();
        p.service();
        clockMs+=queued ? 999U : 1000U;
        if (queued) Serial1.queue=string(960,'x');
        p.service();
        request(p);
        check(redacted(decode()) && Serial1.queue.empty(),"automatic discard clears observations");
        Serial1.queue=gga();
        p.service();
        request(p);
        check(redacted(decode()),noFix ? "void epoch survives discard" : "duplicate survives discard");
        Serial1.queue=gga("4807.038,N,01131.000,E","1","123520");
        p.service();
        request(p);
        check(decode()[4]&4,"subsequent valid epoch recovers after discard");
        p.stop();
    }
}
static void skyPort() {
    StudioGPSPort p;
    clockMs=0;
    p.stop();
    for (unsigned q=0; q<256; ++q) {
        if (q==1 || q==2 || q==4 || q==5 || q==6) continue;
        request(p,uint8_t(q));
        check(Serial.reply.empty() && !Serial1.running,"unknown query rejected");
    }
    for (uint8_t q: {1,2,6}) {
        hw_ready=false; request(p,q); hw_ready=true;
        check(Serial.reply.empty(),"unready guard both queries");
        console_active=true; request(p,q); console_active=false;
        check(Serial.reply.empty(),"console guard both queries");
        trusted=false; request(p,q); trusted=true;
        check(Serial.reply.empty(),"firmware guard both queries");
        p.usb(FEND); p.usb(CMD_GPS); p.usb(q); p.usb(0); p.usb(FEND);
        check(Serial.reply.empty(),"reject extra byte for both queries");
        p.usb(FEND); p.usb(CMD_GPS); p.usb(q); p.interruptRequest(); p.usb(FEND);
        check(Serial.reply.empty(),"reject cross-transport command");
        p.usb(FEND); p.usb(CMD_GPS); p.usb(q); clockMs+=501; p.usb(FEND);
        check(Serial.reply.empty(),"reject expired command for both queries");
        p.interruptRequest(); p.usb(CMD_GPS); p.usb(q); p.usb(FEND);
        check(Serial.reply.empty(),"reject missing opening delimiter");
    }
    request(p,2);
    check(decode<12>()==expectedSky(1),"SKY starts receiver independently");
    Serial1.queue=gga()+rmc()+sentence("GPGSV,1,1,01,06,40,007,42");
    while (Serial1.available()) p.service();
    request(p);
    Frame before=decode();
    check(before[4]==127 && readBE(before,12)==481173000,"known fix for privacy test");
    const uint32_t at=clockMs;
    for (uint8_t age: {FEND,FESC}) {
        clockMs=at+age;
        request(p,2);
        check(decode<12>()==expectedSky(7,'P',1,42,age,1),"SKY escaping, no GPS tail or raw data");
        request(p);
        before[11]=age;
        check(decode()==before,"SKY request preserves 01 fix and framing");
    }
    p.stop();
    request(p,2);
    check(decode<12>()==expectedSky(1),"stop and restart erase SKY observations and counter");
    p.stop();
}
using Field=std::array<uint8_t,16>;
static Field expectedField(uint8_t flags=0, uint8_t used=0, uint8_t best=0,
                           uint8_t most=0, uint16_t elapsed=0, uint16_t ttff=65535,
                           uint16_t age=65535, uint16_t count=0) {
    return {{'F','L','D',1,flags,used,best,most,uint8_t(elapsed>>8),uint8_t(elapsed),
             uint8_t(ttff>>8),uint8_t(ttff),uint8_t(age>>8),uint8_t(age),
             uint8_t(count>>8),uint8_t(count)}};
}
static void arm(StudioGPSPort &p, const string& token="FIELD") {
    Serial.reply.clear();
    p.usb(FEND); p.usb(CMD_GPS); p.usb(3);
    for (char ch: token) p.usb(uint8_t(ch));
    p.usb(FEND);
}
static Field field(StudioGPSPort &p, uint8_t q=4) {
    request(p,q);
    return decode<16>();
}
struct Canvas {
    string rows;
    int x=0,y=0,size=1,bottom=0;
    void fillScreen(int) { rows.clear(); bottom=0; }
    void setFont(const void*) {}
    void setTextWrap(bool) {}
    void setTextColor(int) {}
    void setTextSize(int s) { size=s; }
    void setCursor(int left, int top) { x=left; y=top; }
    void print(const char *s) {
        check(x>=0 && x+int(strlen(s))*6*size<=64 && y>=0 && y+size*8<=64,"text fits 64x64");
        check(y>=bottom,"display rows do not overlap");
        bottom=y+size*8;
        rows+=s;
        rows+='\n';
    }
    template <typename... A>
    void printf(const char *format, A... args) {
        char text[64];
        std::snprintf(text,sizeof text,format,args...);
        print(text);
    }
};
static void fieldGuards() {
    StudioGPSPort p;
    p.stop();
    clockMs=0;
    Canvas canvas;
    check(field(p)==expectedField() && field(p,5)==expectedField() && !Serial1.running,
          "04 and 05 neither arm a walk nor turn on GPS");
    for (const char *bad: {"","F","FI","FIE","FIEL","FIELDX","field","xFIELD","FIEL0","FFIELD"}) {
        arm(p,bad);
        check(Serial.reply.empty() && !Serial1.running,"arm token must be exact");
    }
    for (int action=0; action<3; ++action) {
        p.usb(FEND); p.usb(CMD_GPS); p.usb(3); p.usb('F');
        if (action==0) p.interruptRequest();
        if (action==1) clockMs+=501;
        if (action==2) p.usb(FEND);
        p.usb('I'); p.usb('E'); p.usb('L'); p.usb('D'); p.usb(FEND);
        check(Serial.reply.empty() && !Serial1.running,"partial or expired arm rejected");
    }
    hw_ready=false; arm(p); hw_ready=true;
    check(Serial.reply.empty() && !Serial1.running,"unready device cannot arm");
    trusted=false; arm(p); trusted=true;
    check(Serial.reply.empty() && !Serial1.running,"untrusted firmware cannot arm");
    console_active=true; arm(p); console_active=false;
    check(Serial.reply.empty() && !Serial1.running,"console active cannot arm");
    for (bool *flag: {&radio_online,&radio_error,&firmware_update_mode,&wifiHost,
                      &disp_ext_fb,&recondition_display,&disp_ready,&device_init_done}) {
        *flag=!*flag; arm(p); *flag=!*flag;
        check(decode<16>()==expectedField(64) && !Serial1.running,"refuse conflicting mode");
    }
    bt_state=BT_STATE_PAIRING; arm(p); bt_state=0;
    check(decode<16>()==expectedField(64) && !Serial1.running,"refuse pairing");
    bt_allow_pairing=true; arm(p); bt_allow_pairing=false;
    check(decode<16>()==expectedField(64) && !Serial1.running,"refuse active pairing window");
    bt_state=BT_STATE_CONNECTED; arm(p); bt_state=0;
    check(decode<16>()==expectedField(64) && !Serial1.running,"refuse BLE connection");
    op_mode=0; arm(p); op_mode=MODE_HOST;
    check(decode<16>()==expectedField(64) && !Serial1.running,"refuse non-host mode");
    bt_ssp_pin=123;
    arm(p);
    check(decode<16>()==expectedField(17) && Serial1.running,"BLE startup passkey permits field mode");
    canvas.rows="unchanged";
    check(p.overlay(canvas,false,"3B16") && canvas.rows=="unchanged","visibility probe never draws");
    for (bool *flag: {&disp_ext_fb,&recondition_display,&disp_ready,&device_init_done,
                      &firmware_update_mode,&radio_error,&radio_online,&console_active}) {
        *flag=!*flag;
        check(!p.overlay(canvas,true,"3B16") && canvas.rows=="unchanged","priority screens untouched");
        *flag=!*flag;
    }
    bt_allow_pairing=true;
    check(!p.overlay(canvas,true,"3B16") && canvas.rows=="unchanged","PIN remains visible");
    bt_allow_pairing=false; bt_state=BT_STATE_PAIRING;
    check(!p.overlay(canvas,true,"3B16") && canvas.rows=="unchanged","pairing priority");
    bt_state=0;
    check(p.overlay(canvas,true,"3B16") && canvas.rows=="3B16 00:00\nWAIT\nUsed   --\nMax CN --\nNo fix yet\n","initial display");
    radio_online=true; p.service();
    check(!Serial1.running && radio_online && field(p)==expectedField(80),"radio startup ends walk without touching radio");
    radio_online=false;
    p.stop();
}
static void walkData() {
    StudioGPSPort p;
    Canvas canvas;
    p.stop();
    clockMs=UINT32_MAX-1500;
    request(p);
    Serial1.queue=gga();
    p.service();
    Serial1.queue=gga();
    arm(p);
    check(decode<16>()==expectedField(17) && Serial1.queue.empty(),"arming drops preexisting live and queued data");
    const uint32_t start=clockMs;
    Serial.reply.clear();
    clockMs+=750;
    Serial1.queue=sentence("GPGSV,1,1,01,08,,,41");
    p.service();
    check(p.overlay(canvas,true,"3B16") && canvas.rows=="3B16 00:00\nSCAN\nUsed   --\nMax CN 41\nNo fix yet\n","search display");
    clockMs+=750;
    p.service();
    clockMs+=750;
    p.service(); // UART seen empty, so the next bytes are stamped from here
    Serial1.queue=gga()+sentence("GPGGA,123520,,,,,0,00,,,,,,,");
    p.service();
    check(Serial.reply.empty(),"walk sends no unsolicited USB traffic");
    check(field(p)==expectedField(181,0,41,8,2,2,0,1),"valid then invalid in same drain retained as ever fix");
    check(p.overlay(canvas,true,"3B16") && canvas.rows=="3B16 00:02\nLOST\nUsed   00\nMax CN 41\nTTFF 00:02\n","lost fix display");
    clockMs+=800;
    p.service();
    Serial1.queue=gga("0000,N,00000,E","1","111111","12,0.4,11,M")+sentence("BDGSV,1,1,01,07,02,099,34");
    p.service();
    check(field(p)==expectedField(183,12,41,12,3,2,0,2),"new current fix, first fix and maximum retained");
    check(p.overlay(canvas,true,"3B16") && canvas.rows=="3B16 00:03\nFIX\nUsed   12\nMax CN 41\nTTFF 00:02\n","current display");
    request(p);
    check(decode()[4]&4,"explicit GPS 01 still returns live fix");
    request(p,2);
    check(decode<12>()==expectedSky(7,'D',1,41,0,2),"02 unchanged during walk");
    arm(p);
    check(decode<16>()==expectedField(183,12,41,12,3,2,0,2),"duplicate arm cannot reset statistics");
    Serial.reply.clear();
    // No host requests for almost 15 minutes, including a long loop stall.
    clockMs=start+899999;
    Serial1.queue=gga();
    p.service();
    check(Serial1.running && Serial1.queue.empty() && Serial.reply.empty(),"no USB keepalive, no stale backlog");
    check(field(p)==expectedField(21,0,41,12,899,2,896,2),"summary survives USB disconnect");
    check(p.overlay(canvas,true,"3B16") && canvas.rows=="3B16 14:59\nLOST\nUsed   --\nMax CN 41\nTTFF 00:02\n","max elapsed display");
    arm(p);
    ++clockMs;
    p.service();
    check(!Serial1.running && !p.overlay(canvas,true,"3B16"),"hard cap restores normal display and powers receiver off");
    check(field(p)==expectedField(28,0,41,12,900,2,896,2),"timed out summary retained");
    clockMs+=2000;
    check(field(p,5)==expectedField(28,0,41,12,900,2,898,2),"stop after timeout is idempotent");
    clockMs+=65534000U;
    p.service();
    check(field(p)==expectedField(28,0,41,12,900,2,65534,2),"age saturation distinct from absent");
    clockMs=start+4000;
    check(field(p)==expectedField(28,0,41,12,900,2,65534,2),"later wrap never revives stale age");
    arm(p);
    check(decode<16>()==expectedField(17),"fresh explicit walk clears previous summary");
    Serial1.queue=gga();
    p.service();
    clockMs+=192000;
    check(field(p,5)==expectedField(20,0,0,8,192,0,192,1) && !Serial1.running,"stop, TTFF zero and escaped elapsed");
    request(p);
    check(redacted(decode()),"normal query cannot recover coordinates after field stop");
    clockMs+=120000;
    p.service();
    check(field(p)==expectedField(20,0,0,8,192,0,312,1),"ordinary GPS idle timeout preserves walk summary");
    p.stop();
    check(field(p)==expectedField() && !Serial1.running,"reset or sleep erases summary");
}
int main() {
    wire();
    validation();
    dates();
    framing();
    timing();
    epochs();
    port();
    backlog();
    skyData();
    skyInvalid();
    skyWrap();
    skyPort();
    fieldGuards();
    walkData();
    std::printf("%u checks, %u failures\n", checks, failures);
    return failures ? 1 : 0;
}
