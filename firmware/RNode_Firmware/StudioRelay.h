// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <SHA256.h>

// One explicit route per volatile USB session. The forwarding hop cannot
// authenticate the encrypted sender. Only the destination may do that.
// All calls come from the loop, never the modem ISR.
static bool studioRelayIdle();
static void studioRelayResetRX();
static void studioRelayRetireRX();

class StudioRelay {
    static constexpr uint8_t slots=4;
    static constexpr uint16_t maxPackets=120;
    struct Item {
        uint32_t received;
        uint8_t size;
        uint8_t data[254];
    } queue[slots]{};
    uint8_t config[52]={}, seen[maxPackets][16]={};
    uint32_t opened=0, previous=0;
    uint16_t duration=0, limit=0, attempts=0, sent=0, dropped=0, remembered=0;
    uint8_t head=0, count=0;
    bool running=false, finalHop=false;
    static uint16_t word(const uint8_t *p) { return (uint16_t(p[0])<<8)|p[1]; }
    static void put(uint8_t *p,uint16_t n) { p[0]=uint8_t(n>>8); p[1]=uint8_t(n); }
    static bool emptyID(const uint8_t *p) {
        uint8_t b=0;
        for (int i=0;i<16;++i) b|=p[i];
        return b==0;
    }
    void drop() { if (dropped!=UINT16_MAX) ++dropped; }
    void pop() {
        memset(&queue[head],0,sizeof(Item));
        head=(head+1)%slots;
        --count;
    }
    void prune(uint32_t now) {
        while (count && now-queue[head].received>=2500U) { drop(); pop(); }
    }
public:
    bool active() const { return running; }
    bool prepared() const { return duration!=0; }
    bool expired(uint32_t now) const {
        return prepared() && now-opened>=(running?uint32_t(duration)*1000U:600000U);
    }
    bool pending(uint32_t now) const {
        return running && count && (!attempts || now-previous>=1000U);
    }
    void stop() {
        if (running) studioRelayRetireRX();
        while (count) { drop(); pop(); }
        memset(config,0,sizeof(config));
        memset(seen,0,sizeof(seen));
        duration=limit=remembered=attempts=0;
        head=0;
        running=finalHop=false;
    }
    uint8_t control(uint8_t op,const uint8_t *body,size_t size,bool allowed) {
        if (op==1 && !size) return 0;
        if ((op!=2 && op!=3) || size!=sizeof(config)) return 1;
        if (running || !allowed || !studioRelayIdle()) return 2;
        if (op==2) {
            const uint16_t seconds=word(body+48), budget=word(body+50);
            if (seconds<60 || seconds>3600 || !budget || budget>maxPackets ||
                emptyID(body) || emptyID(body+16) || !memcmp(body,body+16,16) ||
                !memcmp(body,body+32,16) || !memcmp(body+16,body+32,16)) return 1;
            stop();
            memcpy(config,body,sizeof(config));
            duration=seconds;
            limit=budget;
            finalHop=emptyID(body+32);
            sent=dropped=0;
        } else {
            if (!prepared() || memcmp(config,body,sizeof(config))) return 4;
            if (!radio_online) return 3;
            if (lora_bitrate<2500U) return 6;
            studioRelayResetRX(); // reject packets that predate Start
            running=true;
        }
        opened=millis();
        return 0;
    }
    void status(uint8_t *out,uint32_t now) {
        prune(now);
        out[14]=(prepared()?1:0)|(running?2:0)|(count?4:0);
        const uint32_t elapsed=running?(now-opened)/1000U:0;
        put(out+15,elapsed<duration?uint16_t(duration-elapsed):0);
        put(out+17,sent);
        put(out+19,dropped);
        put(out+21,limit);
        memcpy(out+23,config,48);
    }
    void receive(const uint8_t *p,uint16_t n,uint32_t now) {
        if (!running || n<36 || n>254 || p[0]!=0x50 || p[34]!=0 ||
            memcmp(p+2,config,32)) return;
        prune(now);
        if (p[1]>=7 || count>=slots || attempts+count>=limit || remembered>=maxPackets) {
            drop(); return;
        }
        // Reticulum's hashable part omits the hop count and transport ID.
        // Retain it for this entire session, including expired queue entries.
        uint8_t id[16], flags=0;
        SHA256 sha;
        sha.update(&flags,1);
        sha.update(p+18,n-18);
        sha.finalize(id,sizeof(id));
        for (uint16_t i=0;i<remembered;++i) {
            if (!memcmp(seen[i],id,sizeof(id))) { drop(); return; }
        }
        memcpy(seen[remembered++],id,sizeof(id));
        Item &q=queue[(head+count)%slots];
        q.received=now;
        q.size=uint8_t(n-(finalHop?16:0));
        q.data[0]=finalHop?0:0x50;
        q.data[1]=p[1]+1;
        if (!finalHop) memcpy(q.data+2,config+32,16);
        memcpy(q.data+(finalHop?2:18),p+18,n-18);
        ++count;
    }
    uint16_t take(uint8_t *out,uint32_t now) {
        prune(now);
        if (!pending(now) || expired(now) || attempts>=limit) return 0;
        const uint16_t n=queue[head].size;
        memcpy(out,queue[head].data,n);
        pop();
        ++attempts;  // even an uncertain radio failure consumes a permit
        previous=now;
        return n;
    }
    bool complete(bool success) {
        if (success) ++sent; else drop();
        return !success || attempts>=limit;
    }
    template<class Canvas> void overlay(Canvas& canvas,uint32_t now) const {
        const uint32_t elapsed=(now-opened)/1000U;
        const unsigned t=elapsed<duration?duration-elapsed:0;
        // The sender and relay share the ID header and button hint.
        canvas.setCursor(2,17); canvas.print("RNS RELAY");
        canvas.setCursor(2,26); canvas.printf("%02u:%02u left",t/60,t%60);
        canvas.setCursor(2,35); canvas.printf("TX %u/%u",unsigned(sent),unsigned(limit));
        canvas.setCursor(2,44); canvas.printf("Drop %u",unsigned(dropped));
    }
};
