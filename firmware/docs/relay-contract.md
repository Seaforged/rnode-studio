# Fixed relay and receive contract

This page describes the configured relay in `StudioRelay.h` and the SX126x receive interrupt rule it relies on, as they stand in this checkout. It has no RF or hardware qualification. Two radios cannot demonstrate autonomous multi-hop forwarding.

## Control

Native USB KISS command `77` hex carries `BRL1`, an operation byte at offset 4 and the four EEPROM serial bytes at offsets 9 to 12, as for BGS1. A complete request gets one 71-byte reply with the result at offset 13 and the state bits at offset 14 (1 prepared, 2 running, 4 queued).

| Operation | Body | Effect |
| --- | --- | --- |
| 1 | none | Status |
| 2 | 52 bytes | Prepare. Valid for 600 s |
| 3 | the same 52 bytes | Start |
| 4 | none | Stop a prepared or running relay |

| Body offset | Bytes | Field |
| --- | --- | --- |
| 0 | 16 | Transport ID this relay answers to |
| 16 | 16 | Destination hash |
| 32 | 16 | Next transport ID, or all zero for the final hop |
| 48 | 2 | Session length, 60 to 3600 s, big-endian |
| 50 | 2 | Transmit budget, 1 to 120, big-endian |

Prepare requires the first two IDs to be non-zero and all three to differ. Start must repeat the prepared body exactly. Results: 0 accepted, 1 invalid operation, size or field, 2 busy, 3 radio offline, 4 nothing prepared or a different body, 6 radio below 2,500 bit/s. Busy covers a running relay, a prepared GPS sender or active field mode, queued host traffic, and any condition outside the sender's `permitted()` host mode, such as an authenticated Bluetooth host or pairing, a Wi-Fi host, promiscuous or implicit-header mode. Start discards received packets still queued for the host.

## Accepted frames

While the relay runs, every received frame goes to the relay instead of the USB host. A frame is queued only when all of these hold:

- It is 36 to 254 bytes.
- Byte 0 is `0x50`: Reticulum header type 2, transport, single destination, data.
- Bytes 2 to 17 equal the configured transport ID and bytes 18 to 33 the destination.
- Byte 34, the context, is 0.
- The hop count in byte 1 is below 7.
- It is not a duplicate. Fewer than 4 frames are queued, and the queue plus transmissions so far are below the budget.

A frame for another route or format is ignored. A matching frame that fails a bound is counted as dropped.

The final hop sends header byte 0, the hop count plus one, then bytes 18 onward: 16 bytes shorter. An onward hop keeps header `0x50`, adds one hop, replaces bytes 2 to 17 with the next transport ID and keeps the rest.

## Bounds

| Bound | Rule |
| --- | --- |
| Queue | 4 frames. A frame older than 2.5 s is dropped unsent. |
| Spacing | At least 1 s between relay transmissions after the first. |
| Budget | 1 to 120 transmissions per session. Reaching it stops the relay. |
| Session | 60 to 3600 s after Start. An unstarted preparation lapses after 600 s. |
| Duplicates | The Reticulum hashable part (flags masked to 0, then bytes 18 onward) is hashed with SHA-256 and the first 16 bytes kept for the whole session, at most 120 entries. A repeat is dropped, even with another hop count or after the first copy left the queue. |
| Hops | Hop counts 0 to 6 are accepted, so the relay never emits a hop count above 7. |
| Failure | One failed modem transmission stops the session. |
| Stop | USB stop, button, timer, budget, failure, radio offline, rate below 2,500 bit/s, queued host traffic or a lost host-mode condition. Stopping a running relay clears its queue and duplicate table and retires the receive epoch. |

A relay never addresses its output to itself, because the next ID must differ from its own. Configuration does not prevent a cycle through several relays. Each relay forwards a given frame at most once per session and adds one hop, so a cycle ends after one pass through each relay, and at hop 7 at the latest. One relay transmits at most its budget per session.

## Receive interrupt

`handleDio0Rise()` runs on the SX1262 interrupt line, which `onReceive()` maps to RX_DONE alone. It reads the IRQ status once, then:

- It dispatches a packet only when RX_DONE is set and the payload CRC error flag is clear.
- It acknowledges every sampled flag except TX_DONE. `endPacket()` polls TX_DONE and clears it after each transmission. A transmit timeout restarts the board (`PacketIO.h`), so a TX_DONE left set cannot reach a later transmission. TX_DONE is not routed to the interrupt line, so leaving it set cannot hold the line high.
- Header and preamble flags are still acknowledged with each interrupt, as `dcd()` expects.

Previously the handler also acknowledged TX_DONE and dispatched any status without a CRC error, including an empty status, TX_DONE alone or a preamble. An interrupt during a transmit wait could hide the completion. `endPacket()` would then wait 20 s, report a modem timeout and restart the board. A stray edge could deliver the previous receive buffer again. Within a relay session the duplicate table drops such a repeat. Neither case has been observed on hardware.

ClearIrqStatus (opcode `0x02`) takes a 16-bit mask, high byte first, and clears the flags written as 1. This driver already relies on that for selective clears: `endPacket()` clears only TX_DONE and `dcd()` only the preamble flag.

## Tests

From `firmware/RNode_Firmware`, with a host `g++` and `<crypto>` set to the Crypto 0.4.0 `src` directory:

```sh
python -IB tests/sx126x_irq_test.py
g++ -std=c++11 -Wall -Wextra -Werror -O2 -DSTUDIO_RELAY=1 -I<crypto> tests/beacon_state.cpp <crypto>/SHA256.cpp <crypto>/Hash.cpp <crypto>/Crypto.cpp -o relay_state && ./relay_state
```

From `firmware`, run `python -IB tests/beacon_diag/test_sx126x_timeout.py` and `python -IB tests/beacon_diag/run.py --crypto <crypto>`.

The interrupt test compiles the production handler against a fake IRQ register and checks all 65,536 status words for dispatch, buffer reads, packet index and the flags left set. The cases in `tests/relay_cases.h` cover every refusal, size, address, hop, duplicate, queue, stale-frame, spacing across a clock wrap, budget, expiry, button, Bluetooth, radio-offline and modem-failure path, and a full 120-entry session. The timeout test covers 15 completion and timeout orderings of the actual `endPacket()` loop.

## Not established

- No RF, timing or hardware result for this source. The host tests use test doubles.
- Necessary-hop forwarding needs a third radio placed so that the endpoints cannot hear each other. Two radios are not evidence of autonomous mesh operation.
- No route discovery, path learning, mesh behavior or 64-peer capacity. A relay serves one configured transport ID and destination per USB session.
- The relay cannot authenticate the encrypted sender. Only the destination can.
- Interrupt latency, SPI contention between the handler and the loop, and the rate of stray edges are unmeasured.
- The interrupt change applies to every SX1262 board using this driver. Only the V4 PA R2 configuration was compiled.
