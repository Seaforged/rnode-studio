// SPDX-License-Identifier: GPL-3.0-or-later
// Host only. The fixed non-secret test seed below MUST NOT be used for RF.
#ifdef ARDUINO
#error Host test fixture only
#endif
#include "../StudioBeaconWire.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <assert.h>
#include <RNG.h>

// These Arduino Crypto source files also contain random key generators.
// The encoder must never reach one in the host build.
RNGClass::RNGClass() {}
RNGClass::~RNGClass() {}
void RNGClass::rand(uint8_t *, size_t) { abort(); }
RNGClass RNG;

static int nibble(char c) {
    if (c>='0' && c<='9') return c-'0';
    if (c>='A' && c<='F') return c-'A'+10;
    if (c>='a' && c<='f') return c-'a'+10;
    return -1;
}
static bool parse(const char *s, uint8_t *out, size_t n) {
    if (strlen(s)!=n*2) return false;
    for (size_t i=0; i<n; ++i) {
        const int a=nibble(s[i*2]), b=nibble(s[i*2+1]);
        if (a<0 || b<0) return false;
        out[i]=uint8_t(a*16+b);
    }
    return true;
}
static void hex(const uint8_t *p, size_t n) {
    for (size_t i=0; i<n; ++i) printf("%02x", unsigned(p[i]));
}
int main(int argc, char **argv) {
    if (argc!=3 && argc!=4) return 2;
    uint8_t seed[32], receiver[64], via[16], gps[32], buf[245]={};
    for (unsigned i=0; i<32; ++i) seed[i]=uint8_t(i+1);
    if (!parse(argv[1],receiver,64) || (argc==4 && !parse(argv[3],via,16))) return 2;
    StudioBeaconWire wire;
    uint8_t zero[64]={};
    assert(wire.encode(buf+1,zero)==0);
    assert(!wire.begin(zero,receiver));
    if (!wire.begin(seed,receiver)) return 3;
    assert(wire.encode(buf+1,zero,zero)==0);
    bool stream=strcmp(argv[2],"-")==0;
    char line[80];
    while (true) {
        if (stream) {
            if (!fgets(line,sizeof(line),stdin)) break;
            line[strcspn(line,"\r\n")]=0;
        }
        if (!parse(stream?line:argv[2],gps,32)) return 2;
        buf[0]=123; buf[244]=234;
        size_t len=wire.encode(buf+1,gps,argc==4?via:nullptr);
        if (len!=(argc==4?243U:227U)) return 4;
        assert(buf[0]==123 && buf[244]==234);
        printf("{\"sender_public\":\""); hex(wire.publicKey(),64);
        printf("\",\"receiver_public\":\""); hex(receiver,64);
        printf("\",\"destination\":\""); hex(wire.destination(),16);
        printf("\",\"frame\":\""); hex(gps,32);
        printf("\",\"packet\":\""); hex(buf+1,len);
        puts("\"}");
        fflush(stdout);
        if (!stream) break;
    }
    wire.clear();
    assert(memcmp(wire.publicKey(),zero,64)==0 && memcmp(wire.destination(),zero,16)==0);
    assert(wire.encode(buf+1,gps)==0);
    assert(!wire.begin(seed,zero));
    return 0;
}
