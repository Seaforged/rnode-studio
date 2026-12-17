// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "StudioGPS.h"

#if BOARD_MODEL != BOARD_HELTEC32_V4 || !defined(CONFIG_IDF_TARGET_ESP32S3) || !ARDUINO_USB_CDC_ON_BOOT
#error Studio GNSS requires an ESP32-S3 Heltec V4 R2 with native USB CDC.
#endif

// R2 only. Heltec WiFi_LoRa_32_V4_FactoryTest uses active-low power on
// 34, reset release on 42, and UART1 RX39/TX38. Not valid for the R8.
class StudioGPSPort {
    StudioGPS gps;
    // emptyAt: last time Serial1 was seen with no pending bytes. Every byte read
    // since then arrived no earlier, so it is a conservative receive time.
    uint32_t requestedAt=0, emptyAt=0, commandAt=0;
    bool on=false;
    uint8_t step=0;
    static constexpr uint32_t walkLimit=900000U;
    struct Walk {
        StudioGPSObservations obs;
        uint32_t start=0, endedAt=0;
        uint16_t elapsed=0;
        bool started=false, active=false, timedOut=false, conflict=false, recentEnd=false;
    } walk;
    static bool idleMode() {
        return hw_ready && device_init_done && device_firmware_ok() && !console_active &&
            !firmware_update_mode && !radio_online && !radio_error && op_mode==MODE_HOST;
    }
    static bool displayFree() {
        // ESP32 BLE generates a passkey during startup even in standby.
        // Only the pairing state or a live pairing window reserves the screen.
        return disp_ready && !disp_ext_fb && !recondition_display &&
            bt_state!=BT_STATE_PAIRING && !bt_allow_pairing;
    }
    void discardPending(uint32_t now) {
        // Drain only bytes present on entry, not bytes arriving indefinitely.
        // Anything left arrived after this check, so after now.
        int pending=Serial1.available();
        while (pending-->0) Serial1.read();
        emptyAt=now;
    }
    void finishWalk(uint32_t now, bool timeout=false, bool conflict=false) {
        if (!walk.active) return;
        walk.elapsed=timeout ? 900 : uint16_t((now-walk.start)/1000U);
        walk.active=false;
        walk.endedAt=now;
        walk.recentEnd=true;
        walk.timedOut=timeout;
        walk.conflict=conflict;
        powerOff();
    }
    void checkWalk(uint32_t now) {
        if (walk.recentEnd && now-walk.endedAt>700U) walk.recentEnd=false;
        if (walk.obs.fixes && now-walk.obs.last>=65534000U) walk.obs.saturatedAge=true;
        if (!walk.active) return;
        if (now-walk.start>=walkLimit) finishWalk(now,true);
        else if (!idleMode()) finishWalk(now,false,true);
    }
    static void put16(uint8_t *p, uint16_t n) { p[0]=uint8_t(n>>8); p[1]=uint8_t(n); }
    uint16_t elapsed(uint32_t now) const {
        return walk.active ? uint16_t((now-walk.start)/1000U) : walk.elapsed;
    }
    // FLD 01, flags, current used, peak C/N0, max used on valid GGA,
    // elapsed s, first valid GGA s, age of last valid GGA s, valid GGA count.
    // All four trailing integers are BE16. FFFF denotes missing time.
    void walkStatus(uint8_t *data, uint32_t now, bool refused) {
        gps.tick(now);
        const StudioGPSObservations &o=walk.obs;
        const uint8_t used=walk.active ? gps.usedSatellites() : 255;
        memcpy(data,"FLD\1",4);
        data[4]=(walk.active ? 1 : 0) | (walk.active && gps.currentFix() ? 2 : 0) |
            (o.fixes ? 4 : 0) | (walk.timedOut ? 8 : 0) | (walk.started ? 16 : 0) |
            (walk.active && gps.recentNmea() ? 32 : 0) |
            (refused || walk.conflict ? 64 : 0) | (used!=255 ? 128 : 0);
        data[5]=used==255 ? 0 : used;
        data[6]=o.peak;
        data[7]=o.mostUsed;
        put16(data+8,elapsed(now));
        put16(data+10,o.fixes ? uint16_t((o.first-walk.start)/1000U) : UINT16_MAX);
        put16(data+12,!o.fixes ? UINT16_MAX :
              (o.saturatedAge ? 65534U : uint16_t((now-o.last)/1000U)));
        put16(data+14,o.fixes);
    }
    static constexpr int rail=34, resetPin=42;
    void start(uint32_t now) {
        requestedAt=now;
        if (on) return;
        digitalWrite(rail,LOW);
        pinMode(rail,OUTPUT);
        digitalWrite(rail,LOW);
        digitalWrite(resetPin,HIGH);
        pinMode(resetPin,OUTPUT);
        digitalWrite(resetPin,HIGH);
        Serial1.setRxBufferSize(1024);
        Serial1.begin(9600,SERIAL_8N1,39,38);
        on=bool(Serial1);
        emptyAt=now;
        if (!on) powerOff();
    }
    void reply(uint8_t query) {
        uint8_t frame[67]={FEND,CMD_GPS}, data[32];
        uint32_t now=millis();
        const bool wasActive=walk.active;
        checkWalk(now);
        size_t bytes=16;
        if (query==6) {
            // USB-only label lookup. Bind the displayed suffix to the same
            // EEPROM serial as the Studio session. Never start BT or GNSS.
            data[0]='R'; data[1]='I'; data[2]='D'; data[3]=1;
            for (uint8_t i=0;i<4;i++) {
                data[4+i]=EEPROM.read(eeprom_addr(ADDR_SERIAL+i));
                data[8+i]=bt_ready ? uint8_t(bt_devname[6+i]) : '-';
            }
            bytes=12;
        } else if (query<=2) {
            start(now);
            if (query==1) { gps.snapshot(data,now,on); bytes=32; }
            else { gps.sky(data,now,on); bytes=12; }
        } else {
            bool refused=false;
            if (query==3 && !wasActive) {
                if (!idleMode() || !displayFree() || wifi_host_is_connected() ||
                    bt_state==BT_STATE_CONNECTED) refused=true;
                else {
                    start(now);
                    if (!on) refused=true;
                    else {
                        discardPending(now);
                        gps=StudioGPS(); // a new walk starts a new observation session
                        walk=Walk();
                        walk.start=now;
                        walk.started=walk.active=true;
                    }
                }
            }
            if (query==5) finishWalk(now);
            walkStatus(data,now,refused);
        }
        size_t len=2;
        for (size_t i=0; i<bytes; ++i) {
            uint8_t b=data[i];
            if (b==FEND || b==FESC) {
                frame[len++]=FESC;
                b=(b==FEND) ? TFEND : TFESC;
            }
            frame[len++]=b;
        }
        frame[len++]=FEND;
        // Never pass a location to serial_write(), which also routes to remote clients.
        // A short CDC write can leave a truncated KISS reply. Make one bounded
        // attempt at the remaining bytes, never replay an accepted prefix.
        const size_t sent=Serial.write(frame,len);
        if (sent<len) Serial.write(frame+sent,len-sent);
    }
    void powerOff() {
        if (on) Serial1.end();
        pinMode(resetPin,INPUT);
        digitalWrite(rail,HIGH);
        pinMode(rail,OUTPUT);
        digitalWrite(rail,HIGH);
        on=false;
        step=0;
        gps=StudioGPS();
    }
public:
    #ifdef STUDIO_BATTERY_GPS
    bool fieldActive() const { return walk.active; }
    bool beginBeacon() {
        if (walk.active) return false;
        start(millis());
        if (!on) return false;
        discardPending(millis());
        gps=StudioGPS();
        return true;
    }
    void beaconSample(uint8_t data[32],uint32_t now) {
        requestedAt=now;
        gps.snapshot(data,now,on);
    }
    #endif
    // A click is reported on release. Include a press that began during
    // FIELD and ended after an automatic timeout or explicit USB stop.
    bool protectsBluetoothToggle(uint32_t heldMs) const {
        return walk.active || (walk.recentEnd && uint32_t(millis()-walk.endedAt)<heldMs);
    }
    void stop() { powerOff(); walk=Walk(); } // sleep or system initialization
    void service() {
        uint32_t now=millis();
        if (step && now-commandAt>500) step=0;
        checkWalk(now);
        if (!on) return;
        if (!walk.active && now-requestedAt>=120000U) { powerOff(); return; }
        // Never stamp a backlog as newly acquired data. A loop stall or a backlog
        // not seen empty for a second is discarded, the rest is stamped emptyAt.
        if (now-emptyAt>=1000U || Serial1.available()>=960) {
            discardPending(now);
            gps.discardBacklog();
        }
        gps.tick(now);
        for (unsigned i=0; i<128; ++i) {
            if (Serial1.available()<=0) { emptyAt=now; break; }
            int b=Serial1.read();
            if (b<0) break;
            gps.feed(char(b),emptyAt,walk.active ? &walk.obs : nullptr);
        }
    }
    // Only feed bytes actually taken from USB, before the shared transport FIFO.
    // 01 position, 02 sky, 03 + ASCII FIELD arm, 04 field status, 05 stop,
    // 06 RNode label. Step 13 is distinct from the FIELD token states 8..12.
    // No generic 03 request, prefixes, suffixes, or cross-transport fragments.
    void usb(uint8_t b) {
        if (step && millis()-commandAt>500) step=0;
        if (b==FEND) {
            if (((step>=3 && step<=7) || step==13) && hw_ready && !console_active && device_firmware_ok())
                reply(step==13 ? 6 : step-2);
            commandAt=millis();
            step=1;
        } else if (step==1 && b==CMD_GPS) step=2;
        else if (step==2 && b==3) step=8;
        else if (step==2 && b==6) step=13;
        else if (step==2 && (b==1 || b==2 || b==4 || b==5)) step=b+2;
        else if (step>=8 && step<=12 && b==uint8_t("FIELD"[step-8]))
            step=(step==12) ? 5 : step+1;
        else step=0;
    }
    void interruptRequest() { step=0; }

    // The normal display path owns all drawing. Do not touch display settings,
    // the status half, or the other half if it has a user framebuffer or PIN.
    template <typename Canvas>
    bool overlay(Canvas &canvas, bool draw, const char *id) {
        if (!walk.active || !idleMode() || !displayFree()) return false;
        const uint32_t now=millis();
        if (now-walk.start>=walkLimit) return false;
        if (!draw) return true;
        gps.tick(now);
        const uint16_t seconds=elapsed(now);
        const uint8_t used=gps.usedSatellites();
        const char *state=gps.currentFix() ? "FIX" : walk.obs.fixes ? "LOST" :
                          gps.recentNmea() ? "SCAN" : "WAIT";
        canvas.fillScreen(0);
        canvas.setFont(nullptr); // 6x8 built-in font, maximum ten columns
        canvas.setTextWrap(false);
        canvas.setTextColor(1);
        canvas.setTextSize(1);
        canvas.setCursor(2,1);
        canvas.printf("%.4s %02u:%02u",id,unsigned(seconds/60),unsigned(seconds%60));
        canvas.setTextSize(2);
        canvas.setCursor(strlen(state)==3 ? 14 : 8,12);
        canvas.print(state);
        canvas.setTextSize(1);
        canvas.setCursor(5,33);
        if (used!=255) canvas.printf("Used   %02u",unsigned(used));
        else canvas.print("Used   --");
        canvas.setCursor(5,44);
        if (walk.obs.peak) canvas.printf("Max CN %02u",unsigned(walk.obs.peak));
        else canvas.print("Max CN --");
        canvas.setCursor(2,55);
        if (walk.obs.fixes) {
            unsigned t=(walk.obs.first-walk.start)/1000U;
            canvas.printf("TTFF %02u:%02u",t/60,t%60);
        } else canvas.print("No fix yet");
        return true;
    }
};
