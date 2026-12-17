"""Host test of the actual R2 name formatting and OLED draw calls, without a device."""
from pathlib import Path
import hashlib
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
display = (root / "Display.h").read_text(encoding="utf-8")
draw = display[display.index("#define START_PAGE"):display.index("void update_disp_area()")]
bluetooth = (root / "Bluetooth.h").read_text(encoding="utf-8")
begin = bluetooth.index("static bool bt_set_ble_name(")
formatter = bluetooth[begin:bluetooth.index("    bool bt_setup_hw()", begin)]
assert "if (!bt_set_ble_name(esp_bt_dev_get_address())) return false;" in bluetooth
vectors = []
for seed in range(32):
    src = bytes([seed, 0, 0x80, 0xFF, 255-seed, 2*seed])
    digest = hashlib.md5(src, usedforsecurity=False).digest()
    vectors.append(f'check_name({{{",".join(map(str, src))}}}, '
                   f'{{{",".join(map(str, digest))}}}, "RNode {digest[-2:].hex().upper()}");')

# The timed overlays use tests/gps_test.cpp and tests/beacon_state.cpp. Here
# exercise the ordinary pages, external ownership and higher-priority alerts.
fixture = r"""
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include "MD5.h"
#define STUDIO_GNSS_HELTEC_V4_R2 1
#define HAS_WIFI 1
#define BT_DEV_ADDR_LEN 6
#define BT_DEV_HASH_LEN 16
using IPAddress = std::array<uint8_t,4>;
IPAddress wr_device_ip{{10,0,0,1}};
char bt_devname[11], bt_dh[16];
bool bt_ready=true, disp_ext_fb=false, modem_installed=true, radio_online=false;
bool console_active=false, firmware_update_mode=false, display_diagnostics=false;
bool device_init_done=true, hw_ready=true, radio_error=false, community_fw=true;
bool trusted=true, wifi=false;
bool device_firmware_ok(){return trusted;}
bool device_signatures_ok(){return true;}
bool wifi_is_connected(){return wifi;}
bool studioFieldOverlay(bool){return false;}
unsigned millis(){return 0;}
unsigned last_page_flip=0, page_interval=2000, one_counts[256]={};
int disp_mode=0, bt_state=0, bt_ssp_pin=123456;
double airtime=0, longterm_airtime=0, total_channel_util=0, longterm_channel_util=0;
enum { SSD1306_BLACK=0, SSD1306_WHITE=1, BT_STATE_PAIRING=2, DISP_MODE_LANDSCAPE=3,
       DISP_PIN_SIZE=6, MAJ_VERS=1, MIN_VERS=86, lora_bitrate=3125 };
enum { fb=1, bm_boot, bm_fw_update, bm_hg_low, bm_hg_high, bm_def, bm_def_lc,
       bm_fw_corrupt, bm_no_radio, bm_conf_missing, bm_pairing, bm_online,
       bm_checks, bm_nfr, bm_hwok, bm_console_active, bm_version, bm_n_uh };
const int font=1;
#define SMALL_FONT (&font)

struct Area {
    int x=0,y=0,size=1,idX=0,idY=0,idW=0,idH=0,digits=0;
    bool small=false,ip=false,external=false,pairing=false,error=false,update=false;
    std::string id;
    int width(){return 64;}
    int height(){return 64;}
    void setFont(const int *p){small=p!=nullptr;}
    void setTextSize(int s){size=s;}
    void setTextColor(int){}
    void setTextWrap(bool){}
    void setCursor(int left,int top){x=left;y=top;}
    void clearOfId(int left,int top,int w,int h){
        assert(id.empty() || left+w<=idX || left>=idX+idW || top+h<=idY || top>=idY+idH);
    }
    void fillRect(int left,int top,int w,int h,int){clearOfId(left,top,w,h);}
    void drawLine(int x1,int y1,int x2,int y2,int){clearOfId(x1,y1,x2-x1+1,y2-y1+1);}
    void drawBitmap(int left,int top,int img,int w,int h,int,int){
        clearOfId(left,top,w,h);
        external |= img==fb;
        pairing |= img==bm_pairing;
        error |= img==bm_fw_corrupt || img==bm_no_radio || img==bm_conf_missing;
        update |= img==bm_fw_update;
        if (img>=bm_n_uh && pairing) ++digits;
    }
    void print(const IPAddress&){ip=true;clearOfId(0,y-4,64,5);}
    void print(const char *s){
        // 6x8 built-in font. Org_01 hex digits use at most 6x5 at y-4.
        int top=small ? y-4 : y, w=int(strlen(s))*6*size, h=(small?5:8)*size;
        clearOfId(x,top,w,h);
        if (strlen(s)!=4 || strspn(s,"0123456789ABCDEF-")!=4) return;
        assert(id.empty() && x>=0 && x+w<=64 && top>=0 && top+h<=64);
        id=s;idX=x;idY=top;idW=w;idH=h;
    }
    template<typename... Args> void printf(const char *fmt,Args... args){
        char s[40];std::snprintf(s,sizeof s,fmt,args...);print(s);
    }
} disp_area;
"""
tests = r"""
static Area draw(){
    disp_area=Area{};
    draw_disp_area();
    return disp_area;
}
static void check_name(std::array<uint8_t,6> address, std::array<uint8_t,16> digest, const char *name){
    assert(bt_set_ble_name(address.data()));
    assert(!memcmp(bt_dh,digest.data(),digest.size()));
    assert(!strcmp(bt_devname,name) && draw().id==name+6);
}
int main(){
    assert(!bt_set_ble_name(nullptr));
    CHECK_NAMES
    for (unsigned value : {0x0000,0x001A,0x1111,0x4EAE,0x3B16,0x5653,0x9062,0xFFFF}) {
        std::snprintf(bt_devname,sizeof bt_devname,"RNode %04X",value);
        char expected[5];std::snprintf(expected,sizeof expected,"%04X",value);
        assert(std::string(bt_devname)==std::string("RNode ")+expected);
        for (bool online : {false,true}) {
            radio_online=online;
            for (disp_page=0;disp_page<3;++disp_page) {
                wifi=false;
                Area a=draw(); assert(a.id==expected && a.idW==48 && a.idH==16);
                wifi=true;
                Area b=draw(); assert(b.id==expected && b.ip==(disp_page==1));
            }
        }
        display_diagnostics=true;
        Area d=draw(); assert(d.id==expected && d.idY==0 && d.idH==8);
        display_diagnostics=radio_online=wifi=false;
    }
    bt_ready=false;
    assert(draw().id=="----");
    bt_ready=true;
    disp_ext_fb=true;
    Area a=draw(); assert(a.external && a.id.empty()); // standing BLE passkey
    bt_state=BT_STATE_PAIRING;
    Area pin=draw(); assert(!pin.external && pin.pairing && pin.digits==6);
    disp_ext_fb=false;bt_state=0;trusted=false;
    assert(draw().error);
    trusted=true;radio_error=true;
    assert(draw().error);
    radio_error=false;firmware_update_mode=true;
    Area update=draw(); assert(update.update && update.id.empty());
    std::puts("OLED name and priority checks passed (host canvas)");
}
"""
with tempfile.TemporaryDirectory(dir=root / "tests") as tmp:
    exe = Path(tmp) / "display-id.exe"
    (Path(tmp) / "Arduino.h").write_text("#include <stdlib.h>\n", encoding="ascii")
    program = fixture + formatter + draw + tests.replace("CHECK_NAMES", "\n".join(vectors))
    subprocess.run(["g++", "-std=c++11", "-fsigned-char", "-I", tmp, "-I", str(root),
                    str(root / "MD5.cpp"), "-x", "c++", "-", "-o", str(exe)],
                   input=program.encode(), check=True)
    subprocess.run([str(exe)], check=True)
