# BGD1 sender diagnostics (private prototype)

This private prototype adds sender diagnostics to the R2 source and corrects SX126x transmit timing. It has no hardware or RF qualification. The released `3c2ec00` image, lock and Studio's pinned checker stay unchanged. That checker rejects any other application. `tools/verify_r2_source.py` lists the source files changed since `3c2ec00`.

## Why

A silent GPS sender may have lost its fix, stopped before modem handoff, rebooted or transmitted without reaching the receiver. BGD1 keeps a summary of the latest accepted sender session in RAM. Its counters describe local activity. A receiver log is still required to confirm delivery.

## Request

Native USB KISS command `77` hex carries `BGD1`, operation `1`, four fresh random request bytes and the four EEPROM serial bytes: 13 bytes, nothing else. The board checks the serial exactly as for BGS1 and replies once with a single frame. A wrong serial, a short frame, an interrupted or stalled frame, or an overlong frame gets no reply, as with BGS1. A complete request with another operation or length gets result `1` and an all-zero body.

An image without BGD1 discards the unknown magic without replying and without changing state. A host must treat a timeout as "unsupported or unavailable", never as an empty session.

## Reply (49 bytes, integers big-endian)

| Offset | Size | Field |
|---|---|---|
| 0 | 13 | request header echo |
| 13 | 1 | result: 0 ok, 1 refused (body zero) |
| 14 | 1 | state: 0 no sender session since boot, 1 prepared, 2 running, 3 ended |
| 15 | 1 | end reason (state 3 only, see below) |
| 16 | 4 | session tag: the request bytes of the accepted BGS1 prepare |
| 20 | 4 | uptime in ms, modulo 2^32 |
| 24 | 1 | flags: 1 started, 2 fix at last pass, 4 report waiting for the modem, 8 report discarded at the end |
| 25 | 2 | sender seconds: running time, frozen at the end |
| 27 | 2 | first fresh fix, sender second (FFFF none) |
| 29 | 2 | last fresh fix, sender second (FFFF none) |
| 31 | 2 | fresh fix epochs (saturates at 65535) |
| 33 | 2 | longest gap between fresh epochs, s |
| 35 | 2 | reports encoded |
| 37 | 2 | reports handed to the modem |
| 39 | 2 | reports aged out (2 s) before handoff |
| 41 | 2 | reports withdrawn because the fix dropped before handoff |
| 43 | 2 | longest encode-to-handoff wait, ms (below 2000) |
| 45 | 2 | transmissions the modem completed |
| 47 | 2 | transmissions that failed |

| End reason | Meaning |
|---|---|
| 1 | Lease expired |
| 2 | Preparation expired before start |
| 3 | BGS1 stop |
| 4 | Button |
| 5 | Radio offline |
| 6 | Control conflict, such as an authenticated Bluetooth host, a TCP connection, radio error, display loss or firmware update |
| 7 | Host KISS data, radio settings, radio stop, host disconnect or sleep |
| 8 | Report encoder failure |
| 9 | A replacement request retired the previous unstarted preparation, then failed key setup. The tag identifies the previous preparation. |
| Other | Unknown |

Accounting holds in every reply: encoded = handed + aged + withdrawn + waiting (flag 4) + discarded at end (flag 8) + 1 if the reason is 8, and handed = completed + failed.

"Completed" means the sketch saw the modem accept every byte, the same test it uses for `CMD_STAT_TX`. It does not prove radiated power or reception.

## Reading a silent sender

| Reply | Meaning |
|---|---|
| no reply | image without BGD1, wrong serial, or the board is not answering |
| state 0 | No accepted preparation since boot. If this same board previously confirmed your prepare, its record was lost. The reset cause is unknown. |
| different tag in states 1 to 3 | A different session occupies the record. This alone cannot establish whether the board restarted. |
| epochs 0 with the started flag set | The sender observed no fresh epoch while running. |
| large gap, or last fix well before the end | Fresh epochs were intermittent or stopped. |
| withdrawn rising | fix lost between encode and handoff |
| aged rising, handed flat | the modem never took the report: airtime lock or a busy channel (not distinguished) |
| failed above 0 | the modem did not complete |
| completed above 0, receiver silent | the loss is after the local modem: RF, receiver or relay path |

## Lifetime and limits

- A successful BGS1 prepare replaces the previous record. Refused parameters and relay activity leave it alone. Failed key setup returns BGS1 result 5 without assigning a new tag. An ended summary survives. Before the first successful prepare, state remains 0. If a previous preparation was still waiting for start, BGS1 retires it before attempting replacement and BGD1 records reason 9 under its existing tag.
- A BGD1 read is answered before lease expiry runs and changes nothing. Each BGS1 status still runs expiry exactly as before.
- No coordinates, raw GPS data, UTC values, keys, seed, packet bytes or destinations are reported. The sender clears its last counted UTC second on stop. Session-relative timing and counters remain in RAM.
- A fixed 36-byte member, a 49-byte reply on the stack, no allocation, no flash or EEPROM write, and no extra radio activity.
- Sender timing uses unsigned elapsed milliseconds. Within a 3600 s lease only fresh epochs from a faulty receiver can exceed 65535, and that counter saturates.

## SX126x transmit wait

The IRQ loop compares unsigned elapsed time against 20,000 ms, including when the millisecond counter wraps. It checks TX done before yielding again. The timeout path still clears the IRQ and reports failure. A modem timeout can trigger a device restart before sender completion accounting, so a missing record does not identify the reset cause.

Run `python -IB tests/beacon_diag/test_sx126x_timeout.py` from `firmware`. It compiles the driver's actual `endPacket()` body with a synthetic clock and IRQ provider, covering 15 completion and timeout cases. It does not exercise real SPI, modem or interrupt hardware.

## Resource impact

Host measurements put `sizeof(StudioBeacon<StudioBeaconWire>)` at 692 bytes without the relay and 3728 with `STUDIO_RELAY`, an increase of 36 bytes in each case. The BGD1 response uses 49 bytes plus 24 bytes for fields before the shared 237-byte frame buffer. Check the target ELF and measure actual task stack usage separately.

## Compatibility proof

`tests/beacon_diag/legacy_transcript.cpp` drives a fixed script through every BGS1 and BRL1 path with the production classes: refusals, partial and overlong frames, prepare (direct and routed), every start refusal, fixes and voids, aging, expiry, button, external stop, conflicts, setup failure, millis wrap, and relay flows and role conflicts with `STUDIO_RELAY`. It prints every USB reply, every modem datagram, and every completion, overlay and button result. `run.py --baseline` builds it against the patched and the pristine tree, each with and without a BGD1 read after every step. It requires one output, pinned by SHA-256. Every probe must stay unanswered on the pristine tree and decode with balanced accounting on the patched one.

## Integration (for Codex)

1. Review `StudioBeacon.h`, then run `python -IB tests/beacon_diag/run.py --crypto <Crypto 0.4.0 src> --baseline <pristine RNode_Firmware>` from `firmware`.
2. Build the board image through the normal R2 build and record flash, static RAM and the loop task stack high-water mark against `3c2ec00`.
3. On the bench: prepare, start, stop and expire a sender, then read BGD1. Reset mid-session and read state 0. Confirm that an unmodified image never answers BGD1 and that Studio's BGS1 flows are unchanged.
4. Studio: send BGD1 only after a session, or on operator request, with a fresh nonce. Remember the prepare nonce to classify the record, decode with `tests/beacon_diag/bgd1.py` semantics, and treat a timeout as unsupported. Do not store or upload the reply with location data.
5. Only after that review, document BGD1 in `STUDIO_GPS.md` and decide on a version or manifest change through the normal release path.

## Not covered

- Reason 7 groups the sketch's stop callers, because `RNode_Firmware.ino` was not changed.
- Airtime lock and a busy channel both show as aged reports.
- A reset loses the record. The reset cause (for example `esp_reset_reason()`) would need a sketch change.
- Only the latest sender session is kept.

## License

Part of the modified RNode firmware, GNU GPL v3 or later. See `firmware/README.md` for the notices that apply.
