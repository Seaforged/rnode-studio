// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#include <string.h>

// Optional per-walk observations. No time of day, position or NMEA text.
// Only the foreground parser updates this record, once per valid sentence.
struct StudioGPSObservations {
    uint32_t first=0, last=0;
    uint16_t fixes=0;
    uint8_t peak=0, mostUsed=0;
    bool saturatedAge=false;
    void fix(uint32_t now, uint8_t used) {
        if (!fixes) first=now;
        if (fixes<UINT16_MAX) ++fixes;
        last=now;
        saturatedAge=false;
        if (used>mostUsed) mostUsed=used;
    }
};

// Single owner: loop(). No heap, float conversions, background task or raw NMEA logs.
// GGA is the sole authority for position. RMC contributes the date only if its
// time matches the fix. A void RMC or no-fix GGA withdraws a position immediately.
// A GGA repeating the previous GGA's UTC epoch, or the epoch of a void RMC, is not
// a new fix and withdraws instead. Epochs are UTC milliseconds of day, compared
// for equality only, so midnight needs no ordering. A GGA without UTC is no fix.
class StudioGPS {
    char line[112] = {};
    uint8_t used = 0;
    bool collecting = false, haveNmea = false, haveSat = false;
    bool haveAlt = false, haveHdop = false, haveRmc = false;
    uint32_t lineAt = 0, nmeaAt = 0, fixAt = 0, rmcAt = 0, utc = 0, rmcTime = 0;
    uint32_t fixTime = UINT32_MAX, ggaTime = UINT32_MAX, voidTime = UINT32_MAX; // none
    uint32_t voidAt = 0;
    uint16_t count = 0, hdop = 0;
    uint8_t satellites = 0, quality = 0;
    int32_t lat = 0, lon = 0, alt = 0;

    // 0x02 is a separate, position-free diagnostic. Store each possible
    // positive sentence peak's remaining lifetime as of gsvAt. This gives
    // an exact five-second sliding maximum with no sentence-rate assumption.
    uint16_t cnLife[99] = {};
    uint32_t gsvAt = 0;
    uint16_t gsvCount = 0;
    uint8_t talker = 0, inView = 0;

    static int digit(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        return -1;
    }
    static bool numeric(char c) { return c >= '0' && c <= '9'; }
    static bool number(const char *s, uint32_t &val, unsigned digits) {
        if (!numeric(*s)) return false;
        val = 0;
        while (*s) {
            if (!numeric(*s) || !digits--) return false;
            val = val * 10 + (*s++ - '0');
        }
        return true;
    }
    // Parse to fixed-point, with at most 7 whole digits and 9 fractional digits.
    static bool decimal(const char *s, uint32_t scale, int32_t &v, bool negative = false) {
        const bool neg = (*s == '-');
        if (neg && negative) ++s;
        if (!numeric(*s)) return false;
        int64_t n = 0;
        unsigned places = 0;
        while (numeric(*s)) {
            if (++places > 7) return false;
            n = n * 10 + (*s++ - '0');
        }
        n *= scale;
        if (*s == '.') {
            if (!numeric(*++s)) return false;
            places = 0;
            while (numeric(*s)) {
                if (++places > 9) return false;
                scale /= 10;
                n += (*s++ - '0') * scale;
            }
        }
        if (*s || n > 2147483647LL) return false;
        v = neg ? -int32_t(n) : int32_t(n);
        return true;
    }
    static bool position(const char *s, const char *hem, bool north, int32_t &v) {
        const unsigned width = north ? 2 : 3;
        const int32_t limit = north ? 90 : 180;
        const bool neg = *hem == (north ? 'S' : 'W');
        if (!*hem || hem[1] || (!neg && *hem != (north ? 'N' : 'E'))) return false;
        int32_t degrees = 0, minutes;
        for (unsigned i=0; i<width; ++i) {
            if (!numeric(*s)) return false;
            degrees = degrees*10 + (*s++ - '0');
        }
        if (!numeric(s[0]) || !numeric(s[1]) || (s[2] && s[2] != '.')) return false;
        if (!decimal(s,10000000,minutes) || minutes >= 600000000 ||
            degrees > limit || (degrees == limit && minutes)) return false;
        if (degrees == limit && strspn(s,"0.") != strlen(s)) return false;
        v = degrees*10000000 + (minutes + 30)/60;
        if (neg) v = -v;
        return true;
    }
    static unsigned pair(const char *s) { return (s[0]-'0')*10+(s[1]-'0'); }
    // UTC milliseconds of day. Fractional digits past milliseconds are ignored.
    static bool tod(const char *s, uint32_t &ms) {
        for (unsigned i=0; i<6; ++i) if (!numeric(s[i])) return false;
        uint32_t frac=0, scale=100;
        if (s[6]) {
            if (s[6] != '.' || !s[7]) return false;
            for (const char *c=s+7; *c; ++c) {
                if (!numeric(*c)) return false;
                frac+=uint32_t(*c-'0')*scale;
                scale/=10;
            }
        }
        unsigned h=pair(s), m=pair(s+2), sec=pair(s+4);
        if (h>23 || m>59 || sec>59) return false;
        ms=(h*3600UL+m*60UL+sec)*1000UL+frac;
        return true;
    }
    static bool date(const char *s, uint32_t &epoch) {
        uint32_t num;
        if (strlen(s)!=6 || !number(s,num,6)) return false;
        unsigned day=pair(s), month=pair(s+2), y=pair(s+4);
        if (!month || month>12 || !day) return false;
        const unsigned daysInMonth[]={31,28,31,30,31,30,31,31,30,31,30,31};
        uint32_t days=10957U + 365U*y + (y+3)/4; // 2000–2099
        for (unsigned m=1; m<=month; ++m) {
            unsigned md=daysInMonth[m-1]+(m==2 && y%4==0);
            if (m<month) days+=md;
            else if (day>md) return false;
        }
        epoch=(days+day-1)*86400UL;
        return true;
    }
    // Quectel L76K GNSS Protocol Specification v1.1, section 2.2.3,
    // Tables 2 and 16. GP includes QZSS. GN is not a GSV talker.
    static bool satellite(char id, uint32_t sv) {
        if (id=='P') return (sv>=1 && sv<=32) || (sv>=193 && sv<=197);
        if (id=='L') return sv>=65 && sv<=88;
        return id=='D' && sv>=1 && sv<=63;
    }
    void parseGsv(char **f, unsigned n, uint32_t now, StudioGPSObservations *walk) {
        const char id=f[0][1]; // GP, GL or BD
        if (f[0][0]=='G' && id!='P' && id!='L') return;
        uint32_t total, part, view, value;
        if (n<4 || !number(f[1],total,1) || !number(f[2],part,1) ||
            !number(f[3],view,2) || view>32 || !part || part>total ||
            total!=(view ? (view+3)/4 : 1)) return;
        // Full groups of four except on the final page. Accept an explicit
        // 1,1,00 empty-sky report, with or without a trailing signal ID.
        const unsigned groups=(part<total) ? 4 : view-(part-1)*4;
        const unsigned fields=4+4*groups;
        if (n!=fields && (n!=fields+1 || !number(f[fields],value,1) || value>1)) return;
        uint32_t peak=0;
        uint8_t ids[4];
        for (unsigned i=0; i<groups; ++i) {
            char **s=f+4+i*4;
            if (!number(s[0],value,3) || !satellite(id,value)) return;
            for (unsigned j=0; j<i; ++j) if (ids[j]==value) return;
            ids[i]=uint8_t(value);
            // Geometry can be unavailable before the receiver has ephemeris.
            // Missing coordinates never stand in for a measurement.
            if ((*s[1] && (!number(s[1],value,2) || value>90)) ||
                (*s[2] && (!number(s[2],value,3) || value>359))) return;
            if (*s[3]) {
                if (!number(s[3],value,2)) return;
                if (value>peak) peak=value;
            }
        }
        // Commit only after the entire sentence validates. If the previous
        // report expired, stale bins cannot be revived after millis wraps.
        const uint32_t elapsed=talker ? now-gsvAt : 5000;
        for (uint16_t &life:cnLife) life=life>elapsed ? uint16_t(life-elapsed) : 0;
        if (peak) cnLife[peak-1]=5000; // live while age < 5000 ms
        talker=uint8_t(id);
        inView=uint8_t(view);
        gsvAt=now;
        ++gsvCount;
        if (walk && peak>walk->peak) walk->peak=uint8_t(peak);
    }
    void parse(uint32_t now, StudioGPSObservations *walk) {
        if (used<10 || line[used-3]!='*') return;
        int hi=digit(line[used-2]), lo=digit(line[used-1]);
        if (hi<0 || lo<0) return;
        uint8_t check=0;
        line[used-3]=0;
        for (unsigned i=0; i<unsigned(used)-3; ++i) {
            if (line[i]=='*') return;
            check ^= uint8_t(line[i]);
        }
        if (check != (hi*16+lo) || line[5]!=',') return;
        if (line[0]=='G' && line[1]>='A' && line[1]<='Z') {
            ++count;
            nmeaAt=now;
            haveNmea=true;
        } else if (strncmp(line,"BDGSV",5)) return; // keep 0x01 G* count unchanged
        char *f[21]={line}; // header + three counters + four groups + signal ID
        unsigned n=1;
        for (char *c=line; *c && n<21; ++c) if (*c==',') { *c=0; f[n++]=c+1; }
        if (!strcmp(line+2,"GSV")) { parseGsv(f,n,now,walk); return; }
        uint32_t ms=0, d=0;
        if (!strcmp(line+2,"RMC")) {
            haveRmc=false;
            const bool timed=n>1 && tod(f[1],ms);
            if (n<3 || strcmp(f[2],"A")) {
                quality=0;
                if (timed) { voidTime=ms; voidAt=now; }
                return;
            }
            if (n>9 && timed && date(f[9],d)) {
                haveRmc=true; rmcAt=now; rmcTime=ms; utc=d+ms/1000UL;
            }
            return;
        }
        if (strcmp(line+2,"GGA")) return;
        quality=0;
        haveAlt=haveHdop=haveSat=false;
        const bool timed=n>1 && tod(f[1],ms), repeat=timed && ms==ggaTime;
        if (timed) ggaTime=ms;
        if (n<8 || repeat) return; // a repeated GGA epoch refreshes nothing
        if (number(f[7],d,2)) { satellites=uint8_t(d); haveSat=true; }
        satAt=now;
        if (n<10 || !number(f[6],d,1) || d<1 || d>5 || !timed || ms==voidTime ||
            !position(f[2],f[3],true,lat) || !position(f[4],f[5],false,lon)) return;
        int32_t scaled;
        if (decimal(f[8],100,scaled) && scaled<=65535) {
            hdop=uint16_t(scaled); haveHdop=true;
        }
        if (n>10 && !strcmp(f[10],"M") && decimal(f[9],100,alt,true)) haveAlt=true;
        // GGA has no date. Retire yesterday's veto on a distinct valid fix
        // at least half a day later. Elapsed time alone cannot revive a
        // frozen epoch, and a late adjacent GGA still sees the veto.
        if (voidTime!=UINT32_MAX && now-voidAt>=12UL*3600000UL) voidTime=UINT32_MAX;
        quality=uint8_t(d);
        fixTime=ms;
        fixAt=now;
        if (walk) walk->fix(now,haveSat ? satellites : 0);
    }
    uint32_t satAt=0;
    static void put16(uint8_t *p, uint16_t v) { p[0]=v>>8; p[1]=uint8_t(v); }
    static void put32(uint8_t *p, uint32_t v) { put16(p,v>>16); put16(p+2,uint16_t(v)); }
public:
    // A stalled queue invalidates all samples and partial input. The receiver
    // is still running, so preserve the last GGA epoch and void RMC veto.
    void discardBacklog() {
        const uint32_t gga=ggaTime, veto=voidTime, at=voidAt;
        *this=StudioGPS();
        ggaTime=gga;
        voidTime=veto;
        voidAt=at;
    }
    void tick(uint32_t now) {
        if (now-lineAt>500) collecting=false;
        // Latch expiration so a 32-bit millis rollover cannot resurrect old data.
        if (now-nmeaAt>=5000) haveNmea=false;
        if (now-gsvAt>=5000) talker=0;
        if (now-satAt>=5000) haveSat=false;
        if (now-rmcAt>=5000) haveRmc=false;
        if (now-fixAt>=5000) quality=0;
    }
    // Call after tick(now). Expose only the non-location fields for the OLED.
    bool recentNmea() const { return haveNmea; }
    bool currentFix() const { return haveNmea && quality; }
    uint8_t usedSatellites() const { return haveSat ? satellites : 255; }
    void feed(char c, uint32_t now, StudioGPSObservations *walk=nullptr) {
        if (c=='$') { collecting=true; used=0; lineAt=now; return; }
        if (now-lineAt>500) collecting=false;
        if (!collecting) return;
        if (c=='\n' || c=='\r') { collecting=false; parse(now,walk); return; }
        if (used>=sizeof(line)-1 || c<' ' || c>'~') { collecting=false; return; }
        line[used++]=c;
    }
    void sky(uint8_t out[12], uint32_t now, bool enabled) {
        tick(now);
        memset(out,0,12);
        memcpy(out,"SKY\1",4);
        put16(out+8,UINT16_MAX);
        put16(out+10,gsvCount);
        if (!enabled) return;
        out[4]=1;
        if (!talker) return;
        out[4]|=2;
        out[5]=talker;
        out[6]=inView;
        const uint32_t age=now-gsvAt;
        put16(out+8,uint16_t(age));
        for (unsigned i=99; i>0; --i) {
            if (cnLife[i-1]>age) {
                out[4]|=4;
                out[7]=uint8_t(i);
                break;
            }
        }
    }
    void snapshot(uint8_t out[32], uint32_t now, bool enabled) {
        tick(now);
        memset(out,0,32);
        memcpy(out,"GPS\1",4);
        put32(out+8,UINT32_MAX);
        put16(out+30,count);
        if (!enabled) return;
        out[4]=1;
        if (!haveNmea) return;
        out[4]|=2;
        if (haveSat) { out[4]|=64; out[5]=satellites; }
        if (!quality) return;
        out[4]|=4; out[6]=quality;
        put32(out+8,now-fixAt);
        put32(out+12,uint32_t(lat)); put32(out+16,uint32_t(lon));
        if (haveAlt) { out[4]|=8; put32(out+20,uint32_t(alt)); }
        if (haveHdop) { out[4]|=16; put16(out+24,hdop); }
        if (haveRmc && rmcTime==fixTime) { out[4]|=32; put32(out+26,utc); }
    }
};
