# Packet regression tests

These tests exercise the production queues, receive callback, KISS payload escaping path and transmit loop in `PacketIO.h`. The modem and host serial port are test doubles. The harness uses the production KISS constants from `Framing.h` and the Heltec V4 PA buffer limits. A failure aborts the process. Keep assertions enabled.

From the repository root, run these commands with a host C++11 compiler. The three values select the ESP32, nRF52 and AVR code paths. They do not cross-compile for those chips.

```sh
for mcu in 1 2 3; do
  g++ -std=c++11 -Wall -Wextra -Werror -O2 -DMCU_VARIANT="$mcu" tests/packet_test.cpp -o "/tmp/rnode-packet-$mcu" &&
  "/tmp/rnode-packet-$mcu" || exit 1
done
```

For an instrumented build, replace `-O2` with `-O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined -fno-sanitize-recover=all` on a host with GCC sanitizer runtimes.

## Contract

- `CMD_STAT_RX` and `CMD_STAT_TX` return unsigned big-endian payload byte totals since boot, wrapping modulo 2^32. RX counts a complete packet handed to the host output function. TX counts only after the modem accepts all bytes and reports completion for every fragment. These totals do not prove host receipt, radiated power or remote delivery. Normal mode excludes framing and the one-byte modem header. Raw mode counts the entire raw payload.
- Each TX reservation ends with one complete descriptor or a complete rejection. A drain cannot reclaim the unfinished part of another message. Frames longer than 508 bytes in normal mode or 255 in raw mode are rejected whole. Committed data waiting at a radio stop or mode change is discarded to avoid transmitting under unintended settings.
- On ESP32 and nRF52 the receive callback owns one slot until a complete message is ready. It then publishes the slot to the loop using a release store. A full ring drops the newest complete message. The consumer issues `ERROR_QUEUE_FULL` when the full-drop count advances, coalescing a burst. A generation change invalidates pending partial packets and unread slots. Only one interrupt producer and one consuming loop may use this queue. AVR retains synchronous delivery and snapshots its RX counter with interrupts masked.
- The first fragment must have a full 254-byte payload. A second fragment must have a matching sequence and nonzero payload. The timeout is the driver's transmit timeout plus one second where defined, or five minutes for slow legacy profiles. Subtraction handles a millisecond counter rollover within a normal assembly interval. The transmitter avoids immediate reuse of the previous split sequence. Stock 1.86 has a four-bit ID with no sender or explicit fragment offset. Same-ID collisions between other transmitters within one assembly window can still be ambiguous. End-to-end integrity requires verification at the higher protocol layer.

## Hardware checks still required

Compare byte-for-byte at both serial endpoints, including escaped bytes and simultaneous send and receive, 255- and 508-byte payloads, raw to normal transitions, packet drops and reconnect. Confirm counters with independent captures. Measure ISR duration, stack low water marks, available memory and sustained throughput on each supported target. A synchronous preemption fixture tests slot lifetime but cannot establish interrupt latency or modem behavior.
