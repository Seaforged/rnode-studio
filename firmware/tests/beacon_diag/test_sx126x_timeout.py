# SPDX-License-Identifier: GPL-3.0-or-later
"""Host-only test of the actual SX126x TX polling method with synthetic time and IRQs."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

DRIVER = Path(__file__).resolve().parents[2] / "RNode_Firmware"


class TxTimeout(unittest.TestCase):
    def test_rollover(self):
        src = (DRIVER / "sx126x.cpp").read_text(encoding="utf-8")
        header = (DRIVER / "sx126x.h").read_text(encoding="utf-8")
        names = ("LORA_MODEM_TIMEOUT_MS", "OP_TX_6X", "OP_GET_IRQ_STATUS_6X",
                 "OP_CLEAR_IRQ_STATUS_6X", "IRQ_TX_DONE_MASK_6X")
        constants = [re.search(rf"^#define {name}\s+.+$", header + "\n" + src, re.M)[0] for name in names]
        start = src.index("int sx126x::endPacket()")
        method = src[start:src.index("\n}", start) + 2]
        checks = r"""
#include <cstdint>
#include <cstdio>
#include <cassert>
#include <initializer_list>
static uint32_t ticks, base, done, clears, starts;
static uint32_t millis() { return ticks; }
static void yield() { ++ticks; assert(uint32_t(ticks-base) <= 20000U); }
struct sx126x {
    int _preambleLength=0, _implicitHeaderMode=0, _payloadLength=0, _crcMode=0;
    void setPacketParams(int,int,int,int) {}
    void executeOpcode(int op, uint8_t *p, int n) {
        if (op==OP_TX_6X) { assert(n==3); ++starts; }
        else { assert(op==OP_CLEAR_IRQ_STATUS_6X && n==2 && p[1]==IRQ_TX_DONE_MASK_6X); ++clears; }
    }
    void executeOpcodeRead(int op, uint8_t *p, int n) {
        assert(op==OP_GET_IRQ_STATUS_6X && n==2);
        p[1]=uint32_t(ticks-base)>=done ? IRQ_TX_DONE_MASK_6X : 0;
    }
    int endPacket();
};
int main() {
    static_assert(LORA_MODEM_TIMEOUT_MS==20000U, "preserve the 20 s timeout");
    int errors=0;
    for (uint32_t t : {0U, 0xffffe000U, 0xffffffffU}) {
        for (uint32_t delay : {0U, 12000U, 19999U, 20000U, 0xffffffffU}) {
            base=ticks=t; done=delay; starts=clears=0;
            const int rc=sx126x().endPacket();
            const uint32_t waited=uint32_t(ticks-base);
            if (rc != int(delay<20000U) || starts!=1 || clears!=1 ||
                waited!=(delay<20000U ? delay : 20000U)) {
                std::printf("failed start=%u delay=%u waited=%u result=%d\n",
                            unsigned(t),unsigned(delay),unsigned(waited),rc);
                ++errors;
            }
        }
    }
    std::printf("15 TX wait cases, %d failures\n",errors);
    return errors!=0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            cpp, exe = Path(tmp) / "tx.cpp", Path(tmp) / "tx.exe"
            cpp.write_text("\n".join([*constants, checks, method]), encoding="utf-8")
            subprocess.run(["g++", "-std=c++11", "-O2", "-Wall", "-Werror", cpp, "-o", exe],
                           check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
