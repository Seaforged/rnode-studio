// SPDX-License-Identifier: GPL-3.0-or-later
// Offline only. Build like beacon_wire.cpp with this file as the sole fixture.
// Input lines: usb KISSFRAMEHEX or fix EPOCHSECONDS ELAPSEDMS [TRACKPOINT]. A reply is
// either a hex KISS response, an unframed RNS packet, or '-' for no output.
// No physical devices. Use disposable synthetic UI credentials only.
#ifdef ARDUINO
#error Host test fixture only
#endif
#include <ctime>
#include <iostream>
#include <sstream>
#define STUDIO_BATTERY_GPS 1
#define main gps_regression_main
#include "gps_test.cpp"
#undef main
#define main wire_fixture_main
#include "beacon_wire.cpp"
#undef main

static bool implicit=false, promisc=false;
static uint32_t lora_bitrate=3125;
static const uint8_t CMD_BEACON=0x77, ADDR_SERIAL=3;
static uint8_t eeprom_addr(uint8_t addr) { return addr; }
static struct {
    uint8_t read(uint8_t i) const { return i==ADDR_SERIAL+3 ? 4 : 0; }
} EEPROM;
#ifdef STUDIO_RELAY
// This fixture drives the USB recognizer without a modem or RX queue.
static bool studioRelayIdle() { return true; }
static void studioRelayResetRX() {}
static void studioRelayRetireRX() {}
#endif
#include "../StudioBeacon.h"

int main() {
    radio_online=true;
    StudioGPSPort gps;
    StudioBeacon<StudioBeaconWire> session;
    string line;
    while (std::getline(std::cin,line)) {
        std::istringstream in(line);
        string op, arg, extra;
        in>>op;
        if (op=="usb") {
            uint8_t buf[270];
            if (!(in>>arg) || (in>>extra) || arg.size()<6 || arg.size()>sizeof(buf)*2 ||
                !parse(arg.c_str(),buf,arg.size()/2) || buf[0]!=FEND || buf[arg.size()/2-1]!=FEND)
                return 2;
            Serial.reply.clear();
            for (size_t i=0; i<arg.size()/2; ++i) {
                if (!session.usb(buf[i],gps)) gps.usb(buf[i]);
            }
            clean(buf,sizeof(buf));
            if (!Serial.reply.empty())
                hex(reinterpret_cast<const uint8_t*>(Serial.reply.data()),Serial.reply.size());
            else std::putchar('-');
        } else if (op=="fix") {
            uint32_t epoch, elapsed, point=0;
            if (!(in>>epoch>>elapsed) || epoch<946684800U ||
                epoch>=4102444800U || elapsed>3600001U) return 2;
            in>>std::ws;
            if (!in.eof() && (!(in>>point) || point>15 || (in>>extra))) return 2;
            const std::time_t utc=epoch;
            const std::tm* t=std::gmtime(&utc);
            char date[7],tod[7];
            if (!t || !std::strftime(date,sizeof(date),"%d%m%y",t) ||
                !std::strftime(tod,sizeof(tod),"%H%M%S",t)) return 3;
            // Service an empty UART regularly between simulated observations.
            while (elapsed) {
                const uint32_t step=elapsed>500U ? 500U : elapsed;
                clockMs+=step;
                elapsed-=step;
                gps.service();
                session.service(gps);
            }
            if (Serial1.running) {
                // Every 0.060 minutes moves exactly 0.001 degree north.
                const string coords=string("4807.")+std::to_string(1038+point*60).substr(1)+",N,01131.000,E";
                Serial1.queue=sentence(string("GPRMC,")+tod+",A,"+coords+",0.00,0.00,"+date+",,,A")+gga(coords,"1",tod);
                while (Serial1.available()) gps.service();
            }
            session.service(gps);
            uint8_t packet[243];
            const size_t n=session.take(packet);
            if (n) {
                hex(packet,n);
                session.completed(true);
            } else std::putchar('-');
        } else return 2;
        std::putchar('\n');
        std::fflush(stdout);
        if (failures) return 1;
    }
    return 0;
}
