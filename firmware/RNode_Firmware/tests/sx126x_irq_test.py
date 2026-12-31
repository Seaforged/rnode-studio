"""Exercise the production SX126x RX interrupt handler on a host with fake SPI.

Run python -IB tests/sx126x_irq_test.py. No radio or Arduino SDK is required.

The fake radio holds one 16-bit IRQ register. GetIrqStatus returns it and ClearIrqStatus clears only the bits
written as 1, the selective acknowledgement that endPacket() (TX_DONE) and dcd() (PREAMBLE) already rely on.
Every status word is checked: dispatch needs RX_DONE without a payload CRC error, TX_DONE stays set for the
endPacket() poll, and every other sampled flag is still acknowledged.
"""
from pathlib import Path
import subprocess
import tempfile


def source():
    code = (Path(__file__).resolve().parents[1] / "sx126x.cpp").read_text(encoding="utf8")
    signature = "void ISR_VECT sx126x::handleDio0Rise() {"
    if code.count(signature) != 1:
        raise RuntimeError("Expected one SX126x DIO handler")
    start = code.index(signature)
    handler = code[start:code.index("\n}", start) + 2]
    names = ("OP_GET_IRQ_STATUS_6X", "OP_CLEAR_IRQ_STATUS_6X", "OP_RX_BUFFER_STATUS_6X",
             "IRQ_TX_DONE_MASK_6X", "IRQ_RX_DONE_MASK_6X", "IRQ_PAYLOAD_CRC_ERROR_MASK_6X")
    defines = []
    for name in names:
        line, = (line for line in code.splitlines() if line.split()[:2] == ["#define", name])
        defines.append(line)
    return "\n".join([*defines, fixture, handler, cases])


fixture = r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#define ISR_VECT
static int callbacks, received;
static void record(int size) { ++callbacks; received = size; }

struct sx126x {
    int _packetIndex = 37;
    void (*_onReceive)(int) = record;
    void handleDio0Rise();
    uint16_t irq;  // the radio's IRQ register
    int step = 0;

    void executeOpcodeRead(uint8_t op, uint8_t *data, uint8_t size) {
        assert(size == 2);
        if (op == OP_GET_IRQ_STATUS_6X) {
            assert(step == 0);
            data[0] = irq >> 8;
            data[1] = uint8_t(irq);
        } else {
            assert(op == OP_RX_BUFFER_STATUS_6X && step == 2);
            data[0] = 19; // Even a stale RX buffer can report a plausible length.
            data[1] = 71;
        }
        ++step;
    }
    void executeOpcode(uint8_t op, uint8_t *data, uint8_t size) {
        assert(op == OP_CLEAR_IRQ_STATUS_6X && size == 2 && step == 1);
        irq &= uint16_t(~((data[0] << 8) | data[1]));  // a 1 bit clears that flag, a 0 bit leaves it
        ++step;
    }
};
"""

cases = r"""
int main() {
    unsigned failures = 0, kept = 0;
    for (unsigned word = 0; word <= 0xffff; ++word) {
        sx126x radio;
        radio.irq = uint16_t(word);
        callbacks = received = 0;
        radio.handleDio0Rise();
        const bool good = (word & IRQ_RX_DONE_MASK_6X) && !(word & IRQ_PAYLOAD_CRC_ERROR_MASK_6X);
        const unsigned left = word & IRQ_TX_DONE_MASK_6X;
        kept += left && radio.irq == left;
        if (radio.step != (good ? 3 : 2) || radio._packetIndex != (good ? 0 : 37) ||
            callbacks != int(good) || received != (good ? 19 : 0) || radio.irq != left) {
            if (++failures <= 3)
                printf("irq=0x%04X expected=%d callbacks=%d index=%d steps=%d left=0x%04X\n",
                       word, int(good), callbacks, radio._packetIndex, radio.step, unsigned(radio.irq));
        }
    }
    sx126x detached;
    detached.irq = IRQ_RX_DONE_MASK_6X;
    detached._onReceive = nullptr;
    callbacks = 0;
    detached.handleDio0Rise();
    assert(callbacks == 0 && detached.irq == 0);
    printf("IRQ status combinations checked=65536 TX_DONE kept=%u failures=%u\n", kept, failures);
    return failures ? 1 : 0;
}
"""


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "sx126x_irq.exe"
        subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror", "-O2",
                        "-x", "c++", "-", "-o", str(exe)], input=source(), text=True, check=True)
        raise SystemExit(subprocess.run([str(exe)]).returncode)
