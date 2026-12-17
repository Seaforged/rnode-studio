// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#ifdef STUDIO_RELAY
#include "StudioRelay.h"
#endif

// Native USB and the main loop are the only owners. One separate pending
// datagram lets the modem recheck freshness after CSMA without ever putting
// coordinates or sender state in the host packet queues.
template<class Wire> class StudioBeacon {
    Wire wire;
#ifdef STUDIO_RELAY
    StudioRelay relay;
#endif
    uint8_t request[129]={}, via[16]={}, datagram[243]={};
    uint32_t opened=0, lastSend=0, lastEncode=0, sampled=0, lastUtc=0, boundary=0;
    uint32_t stoppedAt=0;
    bool justStopped=false;
    uint16_t interval=0, seconds=0, sent=0, bytes=0, used=0;
    bool prepared=false, running=false, fix=false, routed=false, handedOff=false;
    enum Input { Idle, Command, Payload, Escaped, Ignore } input=Idle;
    static uint16_t be16(const uint8_t* p) { return uint16_t(p[0])<<8 | p[1]; }
    static uint32_t be32(const uint8_t* p) { return uint32_t(be16(p))<<16 | be16(p+2); }
    static void put(uint8_t* p,uint16_t n) { p[0]=uint8_t(n>>8); p[1]=uint8_t(n); }
    static void wipe(uint8_t* p,size_t n) {
        volatile uint8_t* v=p;
        while (n--) *v++=0;
    }
    static bool permitted() {
        return hw_ready && device_init_done && device_firmware_ok() && !console_active &&
            !firmware_update_mode && op_mode==MODE_HOST && !radio_error && !promisc && !implicit &&
            bt_state!=BT_STATE_CONNECTED && bt_state!=BT_STATE_PAIRING && !bt_allow_pairing &&
            !wifi_host_is_connected() && disp_ready && !disp_ext_fb && !recondition_display;
    }
    void discard() {
        if (bytes) wipe(datagram,sizeof(datagram));
        bytes=0;
    }
    void expire(uint32_t now) {
        if (justStopped && now-stoppedAt>60000U) justStopped=false;
#ifdef STUDIO_RELAY
        if (relay.prepared() && (relay.expired(now) || !permitted() ||
            (relay.active() && (!radio_online || lora_bitrate<2500U || !studioRelayIdle())))) stop();
#endif
        if (!prepared) return;
        if (now-opened>=(running?uint32_t(seconds)*1000U:600000U) ||
            !permitted() || (running && !radio_online)) stop();
        else if (bytes && now-sampled>=2000U) discard();
    }
    uint16_t left(uint32_t now) const {
        const uint32_t elapsed=running?(now-opened)/1000U:0;
        return elapsed<seconds?uint16_t(seconds-elapsed):0;
    }
    uint8_t execute(StudioGPSPort& gps,uint8_t op) {
        if (op==1 && used==13) return 0;
#ifdef STUDIO_RELAY
        if (relay.prepared()) return 2;
#endif
        if (op==4 && used==13) { stop(); return 0; }
        if (op==2 && used==129) {
            if (running || !permitted() || gps.fieldActive()) return 2;
            const uint16_t period=be16(request+125), duration=be16(request+127);
            if (period<3 || period>300 || duration<60 || duration>3600) return 1;
            stop();
            if (!wire.begin(request+13,request+45)) return 5;
            memcpy(via,request+109,sizeof(via));
            for (uint8_t b:via) if (b) routed=true;
            interval=period;
            seconds=duration;
            sent=0;
            prepared=true;
            opened=millis();
            return 0;
        }
        if (op==3 && used==93) {
            if (!prepared || memcmp(request+13,wire.publicKey(),64) ||
                    memcmp(request+77,wire.destination(),16)) return 4;
            if (!radio_online) return 3;
            if (running || !permitted() || gps.fieldActive()) return 2;
            // At 2500 nominal bit/s the larger 244-byte frame consumes
            // ~781 ms before PHY overhead. Leave room for age, CSMA,
            // one-second UTC rounding and transit. This is a local floor,
            // not an assurance of delivery over a congested/relayed path.
            if (lora_bitrate<2500U) return 6;
            if (!gps.beginBeacon()) return 2;
            opened=millis();
            running=true;
            return 0;
        }
        return 1;
    }
    void reply(StudioGPSPort& gps) {
        if (used<13 || !hw_ready || !device_init_done || !device_firmware_ok() || console_active) return;
#ifdef STUDIO_RELAY
        const bool route=!memcmp(request,"BRL1",4);
        if (!route && memcmp(request,"BGS1",4)) return;
#else
        if (memcmp(request,"BGS1",4)) return;
#endif
        for (unsigned i=0;i<4;++i)
            if (request[9+i]!=EEPROM.read(eeprom_addr(ADDR_SERIAL+i))) return;
        expire(millis());
        uint8_t status[117]={};
        memcpy(status,request,13);
#ifdef STUDIO_RELAY
        if (route) {
            if (request[4]==4 && used==13) {
                if (relay.prepared()) stop();
            } else {
                status[13]=relay.control(request[4],request+13,used-13,
                                          !prepared && permitted() && !gps.fieldActive());
            }
            relay.status(status,millis());
            respond(status,71);
            return;
        }
#endif
        status[13]=execute(gps,request[4]);
        status[14]=(prepared?1:0)|(running?2:0)|(fix?4:0)|(bytes?8:0);
        put(status+15,interval); put(status+17,left(millis())); put(status+19,sent);
        if (prepared) {
            memcpy(status+21,wire.publicKey(),64);
            memcpy(status+85,wire.destination(),16);
            memcpy(status+101,via,16);
        }
        respond(status,sizeof(status));
    }
    static void respond(const uint8_t *status,size_t length) {
        uint8_t frame[237]={FEND,CMD_BEACON};
        size_t n=2;
        for (size_t i=0;i<length;++i) {
            const uint8_t b=status[i];
            if (b==FEND || b==FESC) { frame[n++]=FESC; frame[n++]=b==FEND?TFEND:TFESC; }
            else frame[n++]=b;
        }
        frame[n++]=FEND;
        const size_t wrote=Serial.write(frame,n);
        if (wrote<n) Serial.write(frame+wrote,n-wrote);
    }
public:
#ifdef STUDIO_RELAY
    bool active() const { return running || relay.active(); }
    bool pending() const { return bytes!=0 || relay.pending(millis()); }
    bool relayReceive(const uint8_t *p,uint16_t n) {
        if (!relay.active()) return false;
        const uint32_t now=millis();
        expire(now);
        relay.receive(p,n,now);
        return true;
    }
#else
    bool active() const { return running; }
    bool pending() const { return bytes!=0; }
#endif
    bool consumeButton(uint32_t heldMs) {
        if (active()) { stop(); return true; }
        return justStopped && uint32_t(millis()-stoppedAt)<heldMs;
    }
    void stop() {
        if (active()) { justStopped=true; stoppedAt=millis(); }
#ifdef STUDIO_RELAY
        if (relay.prepared()) relay.stop();
#endif
        discard();
        wire.clear();
        wipe(via,sizeof(via));
        interval=seconds=0;
        sampled=lastUtc=lastEncode=lastSend=opened=0;
        prepared=running=fix=routed=handedOff=false;
    }
    void interrupt() {
        wipe(request,sizeof(request));
        used=0;
        input=Idle;
    }
    // True consumes the private command and its contents. Delimiters remain
    // visible to the ordinary KISS parser. A transport change discards partial input.
    bool usb(uint8_t b,StudioGPSPort& gps) {
        const uint32_t now=millis();
        if (input!=Idle && now-boundary>1500U) { interrupt(); input=Ignore; }
        if (b==FEND) {
            if (input==Payload) reply(gps);
            interrupt(); boundary=millis(); input=Command;
            return false;
        }
        if (input==Idle) return false;
        if (input==Command) {
            input=b==CMD_BEACON?Payload:Idle;
            return input==Payload;
        }
        if (input==Ignore) return true;
        if (used>=sizeof(request)) { interrupt(); input=Ignore; return true; }
        if (input==Escaped) {
            if (b!=TFEND && b!=TFESC) { interrupt(); input=Ignore; return true; }
            b=b==TFEND?FEND:FESC;
            input=Payload;
        } else if (b==FESC) { input=Escaped; return true; }
        request[used++]=b;
        return true;
    }
    void service(StudioGPSPort& gps) {
        const uint32_t now=millis();
        if ((input==Payload || input==Escaped) && now-boundary>1500U) {
            interrupt(); input=Ignore;
        }
        expire(now);
        if (!running) return;
        uint8_t frame[32];
        gps.beaconSample(frame,now);
        const uint32_t utc=be32(frame+26), age=be32(frame+8);
        fix=(frame[4]&0x27)==0x27 && utc>=946684800UL && utc<4102444800UL;
        if (!fix) discard();
        else if (!bytes && age<1500U && utc>lastUtc &&
                (!lastUtc || now-lastEncode>=250U) &&
                (!handedOff || now-lastSend>=uint32_t(interval)*1000U)) {
            // A new GGA can temporarily invalidate queued data before
            // contention finishes. Bound encoding work, but reserve the
            // reporting interval for frames handed to the radio.
            lastEncode=now;
            lastUtc=utc;
            sampled=now-age;
            bytes=uint16_t(wire.encode(datagram,frame,routed?via:nullptr));
            if (!bytes || bytes>sizeof(datagram)) stop();
            expire(millis());
        }
        wipe(frame,sizeof(frame));
    }
    uint16_t take(uint8_t* out) {
        expire(millis());
#ifdef STUDIO_RELAY
        if (relay.active()) return relay.take(out,millis());
#endif
        if (!running || !fix || !bytes) return 0;
        const uint16_t n=bytes;
        memcpy(out,datagram,n);
        discard();
        handedOff=true;
        lastSend=millis();
        return n;
    }
    void completed(bool success) {
#ifdef STUDIO_RELAY
        if (relay.active()) {
            if (relay.complete(success)) stop();
            return;
        }
#endif
        if (success) ++sent;
    }
    template<class Canvas> bool overlay(Canvas& canvas,bool draw,const char *id) const {
        if (!active() || !permitted()) return false;
        if (!draw) return true;
        canvas.fillScreen(0);
        canvas.setFont(nullptr);
        canvas.setTextWrap(false);
        canvas.setTextColor(1);
        canvas.setTextSize(2);
        canvas.setCursor(8,0); canvas.print(id);
        canvas.setTextSize(1);
#ifdef STUDIO_RELAY
        if (relay.active()) {
            relay.overlay(canvas,millis());
        } else
#endif
        {
            const uint16_t t=left(millis());
            canvas.setCursor(2,17); canvas.print("GPS SHARE");
            canvas.setCursor(2,26); canvas.printf("%02u:%02u left",unsigned(t/60),unsigned(t%60));
            canvas.setCursor(2,35); canvas.print(fix?"UTC FIX":"SEARCH");
            canvas.setCursor(2,44); canvas.printf("TX %u",unsigned(sent));
        }
        canvas.setCursor(2,54); canvas.print("BTN stops");
        return true;
    }
};
