"""Host-only button test. Run python -IB tests/field_button_test.py."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "RNode_Firmware.ino").read_text(encoding="utf-8")
signature = "void button_event(uint8_t event, unsigned long duration) {"
if source.count(signature) != 1:
    raise RuntimeError("Expected one button_event definition")
start = source.index(signature)
end = source.index("\n}", start) + 2
handler = source[start:end]
# Exercise the actual handler and FIELD state machine. Reuse the GNSS fake
# clock, USB, and UART fixtures. Substitute only the platform side effects.
preamble = r"""
#define main gps_suite
#include "gps_test.cpp"
#undef main
#define MCU_VARIANT 1
#define MCU_ESP32 1
#define MCU_NRF52 2
#define STUDIO_GNSS_HELTEC_V4_R2 1
#define HAS_BLE true
#define HAS_BLUETOOTH false
#define HAS_CONSOLE true
#define HAS_SLEEP true
static StudioGPSPort studioGPS;
static bool display_blanked=false;
static bool slept=false;
static const uint8_t BT_STATE_OFF=0, BT_STATE_ON=1;
static int written=-1;
static unsigned writes=0;
static void bt_start(){bt_state=BT_STATE_ON;}
static void bt_stop(){bt_state=BT_STATE_OFF;}
static void bt_enable_pairing(){bt_state=BT_STATE_PAIRING;}
static void bt_conf_save(bool enabled){written=int(enabled); ++writes;}
static void console_start(){}
static void display_unblank(){display_blanked=false;}
static void sleep_now(){studioGPS.stop(); slept=true;}
"""
tests = r"""
static void prepare(uint8_t mode, uint32_t start=1000) {
    studioGPS.stop();
    clockMs=start;
    bt_state=mode;
    slept=false;
    written=-1;
    writes=0;
    display_blanked=console_active=false;
    arm(studioGPS);
    check((decode<16>()[4]&1)!=0, "FIELD armed");
    Serial1.queue=gga();
    studioGPS.service();
}
int main() {
    for (uint8_t state: {BT_STATE_OFF,BT_STATE_ON}) {
        for (unsigned duration: {0,1,699,700}) {
            prepare(state);
            clockMs+=duration;
            button_event(1,duration);
            check(bt_state==state && writes==0 && !slept,"FIELD suppresses Bluetooth change and save");
            Field f=field(studioGPS);
            check((f[4]&1) && f[15]==1,"FIELD remains active with retained fix count");
        }
        prepare(state);
        display_blanked=true;
        button_event(1,700);
        check(!display_blanked && bt_state==state && !writes,"blank screen wakes first");
        field(studioGPS,5);
        clockMs+=50;
        button_event(1,100);
        check(!writes,"press spanning manual stop is suppressed");
        clockMs+=300;
        button_event(1,100);
        check(writes==1 && written==int(state==BT_STATE_OFF),"post-stop press toggles normally");
    }
    for (uint32_t start: {1000U, UINT32_MAX-900010U}) {
        prepare(BT_STATE_ON,start);
        clockMs+=900000;
        studioGPS.service();
        clockMs+=40;
        button_event(1,700);
        check(writes==0 && bt_state==BT_STATE_ON && (field(studioGPS)[4]&8),
              "expiry during press suppresses toggle across clock wrap");
        clockMs+=710;
        studioGPS.service();
        button_event(1,700);
        check(writes==1 && written==0,"ordinary toggle after expiry");
    }
    for (unsigned duration: {701,5000}) {
        prepare(BT_STATE_ON);
        button_event(1,duration);
        check(slept && !writes && field(studioGPS)==expectedField(),"sleep remains deliberate and clears RAM");
    }
    for (unsigned duration: {5001,10000}) {
        prepare(BT_STATE_ON);
        button_event(1,duration);
        check(!slept && !writes && bt_state==BT_STATE_PAIRING,"pairing unchanged");
    }
    prepare(BT_STATE_ON);
    button_event(1,10001);
    check(console_active && !slept && !writes,"console unchanged");
    studioGPS.stop();
    console_active=false;
    bt_state=BT_STATE_CONNECTED;
    button_event(1,700);
    check(bt_state==BT_STATE_CONNECTED && !writes,"connected session preserved");
    std::printf("FIELD button tests: %u checks, %u failures\n",checks,failures);
    return failures ? 1 : 0;
}
"""
with tempfile.TemporaryDirectory(dir=root / "tests") as tmp:
    exe = Path(tmp) / "field-button.exe"
    subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                    "-Wno-unused-parameter", "-O2", "-I", str(root / "tests"),
                    "-x", "c++", "-", "-o", str(exe)],
                   input=(preamble + handler + tests).encode(), check=True)
    subprocess.run([str(exe)], check=True)
