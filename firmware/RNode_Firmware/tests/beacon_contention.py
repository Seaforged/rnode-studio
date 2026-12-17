# SPDX-License-Identifier: GPL-3.0-or-later
"""Run python -IB tests/beacon_contention.py. Host only, no radio or serial port."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

FAKES = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define STUDIO_BATTERY_GPS 1

// Match the 32-bit ESP32 unsigned long timer even on a 64-bit host.
static uint32_t clockMs, difs_wait_start, cw_wait_start, cw_wait_target, cw_wait_passed;
static const uint32_t difs_ms = 8;
static const int csma_slot_ms = 5;
static int csma_cw;
static const uint8_t cw_min = 0, cw_max = 15;
static bool airtime_lock, lora_limit_rate, lora_guard_rate, free_channel;
static unsigned draws, sends, checks;
static bool flushed;
static struct { bool waiting; bool ready() const { return waiting; } } tx_packets;
static struct { bool waiting; bool pending() const { return waiting; } } studioBeacon;

static void check(bool value, const char* label) {
    ++checks;
    if (!value) {
        fprintf(stderr, "FAIL at %lu ms: %s\n", (unsigned long)clockMs, label);
        exit(1);
    }
}
static uint32_t millis() { return clockMs; }
static bool medium_free() { return free_channel; }
static int random(int low, int high) {
    check(low <= 3 && high > 3, "fake draw must be in range");
    ++draws;
    return 3; // one deterministic 15 ms contention window
}
static void drain_queue(bool all) {
    check((studioBeacon.pending() || tx_packets.ready()) && !airtime_lock && free_channel,
          "drain requires work, available airtime and free medium");
    ++sends;
    flushed = all;
    studioBeacon.waiting = tx_packets.waiting = false;
}
"""

CASES = r"""
static void init() {
    clockMs = draws = sends = 0;
    difs_wait_start = cw_wait_start = cw_wait_target = UINT32_MAX;
    cw_wait_passed = 0;
    csma_cw = -1;
    free_channel = true;
    airtime_lock = lora_limit_rate = lora_guard_rate = flushed = false;
    tx_packets.waiting = studioBeacon.waiting = false;
}
static void step(uint32_t ms, unsigned expected) {
    clockMs = ms;
    tx_queue_handler();
    check(sends == expected, "unexpected send count");
}
static void fresh(uint32_t start) {
    const unsigned sent = sends, before = draws;
    step(start, sent);
    step(start+7, sent);
    step(start+8, sent);
    step(start+9, sent);
    step(start+22, sent);
    step(start+23, sent+1);
    check(draws == before+1, "one fresh window");
    check(flushed == !(lora_limit_rate || lora_guard_rate), "existing flush policy");
}
int main() {
    // No empty-queue call between periods. A stale cw_wait_start would
    // charge the second window for the previous 30 s of idle time.
    init();
    studioBeacon.waiting = true;
    fresh(100);
    studioBeacon.waiting = true;
    fresh(30100);

    // A cancelled or expired pending packet can vanish during either wait.
    // A following ordinary host datagram must contend from scratch too.
    for (int phase=0; phase<2; ++phase) {
        init();
        studioBeacon.waiting = true;
        step(500, 0);
        if (phase) { step(508, 0); step(518, 0); }
        studioBeacon.waiting = false;
        step(530, 0);
        if (phase) tx_packets.waiting = true;
        else studioBeacon.waiting = true;
        lora_guard_rate = true;
        fresh(40000);
    }

    // Airtime lock while pending cannot give credit to the next attempt.
    init();
    studioBeacon.waiting = true;
    step(0, 0); step(8, 0); step(20, 0);
    airtime_lock = true;
    step(21, 0); step(600, 0);
    airtime_lock = false;
    fresh(620);

    // A busy medium interrupts DIFS. During backoff it freezes completed
    // slots, then requires a new DIFS before the remaining wait resumes.
    init();
    studioBeacon.waiting = true;
    free_channel = false;
    step(0, 0);
    free_channel = true;
    step(100, 0);
    free_channel = false;
    step(107, 0);
    free_channel = true;
    step(120, 0); step(127, 0); step(128, 0); step(133, 0);
    free_channel = false;
    step(134, 0); step(340, 0);
    free_channel = true;
    step(341, 0); step(348, 0); step(349, 0);
    step(358, 0); step(359, 1);
    check(draws == 1, "busy medium does not redraw an existing window");

    // Cross rollover within DIFS and within CW, using the real handler.
    init();
    studioBeacon.waiting = true;
    fresh(UINT32_MAX-4);
    init();
    studioBeacon.waiting = true;
    fresh(UINT32_MAX-14);

    // Regular host transmission remains available with the extension idle.
    init();
    tx_packets.waiting = true;
    lora_limit_rate = true;
    fresh(1000);
    printf("Beacon contention: %u checks, 0 failures\n", checks);
    return 0;
}
"""


def run(sketch):
    start = sketch.index("void tx_queue_handler() {")
    end = sketch.index("\n}", start) + 2
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "contention.cpp"
        binary = Path(tmp) / "contention.exe"
        source.write_text(FAKES + sketch[start:end] + "\n" + CASES, encoding="utf-8")
        subprocess.run(["g++", "-std=c++11", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-Wno-sign-compare", str(source), "-o", str(binary)],
                       cwd=tmp, check=True, timeout=60)
        subprocess.run([str(binary)], cwd=tmp, check=True, timeout=10)


if __name__ == "__main__":
    run((ROOT / "RNode_Firmware.ino").read_text(encoding="utf-8"))
