// SPDX-License-Identifier: GPL-3.0-or-later
// Shared host harness for the sender diagnostics tests: the GPS suite's board
// doubles, the real StudioGPSPort, StudioBeaconWire and StudioBeacon, and USB
// helpers that feed bytes the way the sketch's loop does. Host only.
// The fixed seeds and keys are public test vectors. Never use them for RF.
#pragma once
#ifdef ARDUINO
#error Host test fixture only
#endif
#define STUDIO_BATTERY_GPS 1
#define main gps_regression_main
#include "tests/gps_test.cpp"
#undef main
#include <RNG.h>
#include <cstdlib>
#include <vector>

// Arduino Crypto also links key generators. The encoder must never reach one.
RNGClass::RNGClass() {}
RNGClass::~RNGClass() {}
void RNGClass::rand(uint8_t *, size_t) { abort(); }
RNGClass RNG;

static bool promisc=false, implicit=false;
static uint32_t lora_bitrate=3125;
static const uint8_t CMD_BEACON=0x77;
#ifdef STUDIO_RELAY
static bool studioRelayIdle() { return true; }
static void studioRelayResetRX() {}
static void studioRelayRetireRX() {}
#endif
#include "StudioBeaconWire.h"
#include "StudioBeacon.h"

// The production encoder with one injectable failure.
static bool failEncode=false;
struct FlakyWire : StudioBeaconWire {
    size_t encode(uint8_t out[243], const uint8_t gps[32], const uint8_t *via=nullptr) {
        return failEncode ? 0 : StudioBeaconWire::encode(out,gps,via);
    }
};
#ifndef HARNESS_WIRE
#define HARNESS_WIRE StudioBeaconWire
#endif
using Beacon=StudioBeacon<HARNESS_WIRE>;
using Vec=std::vector<uint8_t>;
static StudioGPSPort gpsPort;
static Beacon tx;
static string lastFrame;

static uint8_t sequence=0;
inline Vec head(const char *magic, int op) {
    // The nonce contains both KISS specials so every echo is escaped.
    return Vec{uint8_t(magic[0]),uint8_t(magic[1]),uint8_t(magic[2]),uint8_t(magic[3]),
               uint8_t(op),FEND,FESC,0x5a,++sequence,0,0,0,4};
}
inline Vec receiverKey(bool valid=true) {
    uint8_t secret[32], pub[64]={};
    for (int i=0;i<32;++i) secret[i]=uint8_t(0x40+i);
    if (valid) {
        Curve25519::eval(pub,secret,nullptr);
        Ed25519::derivePublicKey(pub+32,secret);
    }
    return Vec(pub,pub+64);
}
inline Vec prepare(uint8_t seed, int interval=3, int duration=60, bool valid=true) {
    Vec p=head("BGS1",2);
    for (int i=0;i<32;++i) p.push_back(uint8_t(seed+i));
    const Vec key=receiverKey(valid);
    p.insert(p.end(),key.begin(),key.end());
    p.resize(p.size()+16,0);
    for (int n:{interval,duration}) { p.push_back(uint8_t(n>>8)); p.push_back(uint8_t(n)); }
    return p;
}
inline Vec frame(const Vec& input) {
    Vec raw={FEND,CMD_BEACON};
    for (uint8_t b:input) {
        if (b==FEND || b==FESC) { raw.push_back(FESC); raw.push_back(b==FEND?TFEND:TFESC); }
        else raw.push_back(b);
    }
    raw.push_back(FEND);
    return raw;
}
// Mirror the loop: bytes the sender does not consume go to the GPS recognizer.
inline void feed(Beacon& b, const Vec& raw, size_t from=0, size_t to=SIZE_MAX) {
    for (size_t i=from; i<raw.size() && i<to; ++i)
        if (b.usb(raw[i],gpsPort)) gpsPort.interruptRequest(); else gpsPort.usb(raw[i]);
}
inline Vec send(const Vec& p, Beacon& b=tx) {
    Serial.reply.clear();
    feed(b,frame(p));
    lastFrame=Serial.reply;
    if (Serial.reply.empty()) return {};
    const string& r=Serial.reply;
    check(uint8_t(r[0])==FEND && uint8_t(r[1])==CMD_BEACON && uint8_t(r.back())==FEND,"KISS framing");
    Vec reply;
    for (size_t i=2;i+1<r.size();++i) {
        uint8_t b=uint8_t(r[i]);
        if (b==FESC) b=uint8_t(r.at(++i))==TFEND?FEND:FESC;
        reply.push_back(b);
    }
    check(reply.size()>=13 && !memcmp(reply.data(),p.data(),13),"header echoed");
    return reply;
}
inline Vec start(const Vec& prepared, Beacon& b=tx) {
    Vec s=head("BGS1",3);
    s.insert(s.end(),prepared.begin()+21,prepared.begin()+101);
    return send(s,b);
}
inline void step(uint32_t ms=0, Beacon& b=tx) { clockMs+=ms; gpsPort.service(); b.service(gpsPort); }
// The loop services continuously. Long jumps would discard the GPS backlog.
inline void advance(uint32_t ms) { while (ms) { const uint32_t s=ms>500?500:ms; step(s); ms-=s; } }
inline void input(const string& nmea) { Serial1.queue=nmea; while (Serial1.available()) step(); }
inline void report(const char *t) { input(rmc("151226",t)+gga("4807.038,N,01131.000,E","1",t)); }
