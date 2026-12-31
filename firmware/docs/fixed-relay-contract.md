# Fixed relay contract

This page states what the fixed relay in `StudioRelay.h` does, as reviewed line by line against the code that calls it. The [relay and receive contract](relay-contract.md) has the byte tables, the test commands and the SX1262 receive interrupt rule. This review found no firmware defect. The relay source is unchanged.

**Status:** implemented in source and covered by host tests that use test doubles. No current-image fixed-relay RF measurement or physically necessary forwarding hop is established. The unchanged firmware does have BLE/Wi-Fi messaging and recovery evidence; that does not qualify fixed-relay forwarding. Do not describe the relay as a mesh.

Paths are relative to `firmware/RNode_Firmware` unless shown otherwise. Line numbers refer to the source committed with this page. A listed host test exercises the behavior in its row, not necessarily every clause.

## What it is

One board forwards Reticulum data packets for one destination along one configured route, in one direction, for one timed session started over USB. It is built only into the V4 PA R2 battery sharing target (`RNode_Firmware.ino:22-24`). The route lives in RAM, so a reset erases it. Prepare and Start come only over native USB. The relay never announces itself, so Reticulum nodes never learn a path through it. Each sender must be given the relay's transport ID as **Next hop**. Studio changes that ID with every new preparation.

| Service | What it forwards | How routes are found | Direction |
| --- | --- | --- | --- |
| Fixed relay (this page) | Data packets without context for one configured destination | Typed into Studio. No discovery | Sender to receiver only. Proofs and replies cannot come back through it |
| Host running Reticulum Transport | Announces, path requests, links, proofs and data for any destination it has a path to | Announces and path requests | Both |
| LXMF propagation node | Stored LXMF messages that the recipient collects later | The node's own announce | Store and forward |
| Autonomous mesh | Not implemented and not claimed | None | None |

[Request a path through a separate relay](../../studio/gps_share.md#request-a-path-through-a-separate-relay) describes the Transport host. [Direct recovery](../../docs/direct-recovery.md) describes the LXMF mailbox. A result for one service is not evidence for another.

## Contract

### Control over native USB

| Behavior | Source | Host test |
| --- | --- | --- |
| A request is a KISS frame with command `77` hex, read only from native USB. Apart from the FEND delimiters, its bytes never reach the ordinary KISS parser. A partial request is discarded once 1.5 s has elapsed since its framing delimiter, on a bad escape, or when it exceeds 129 bytes. | `StudioBeacon.h:231-263`, `RNode_Firmware.ino:1695`, `Framing.h:61` | `tests/beacon_state.cpp:94-100` |
| The tag `BRL1` names the protocol and its version. A different tag, fewer than 13 bytes, or EEPROM serial bytes 9 to 12 that do not match this board get no reply. | `StudioBeacon.h:115-124` | `tests/relay_cases.h:32` |
| Status and Stop are exactly 13 bytes. Prepare and Start are exactly 65: the header and a 52-byte body. Another length or operation returns result 1. | `StudioRelay.h:60-61`, `StudioBeacon.h:131-135` | Code review only |
| Every reply is 71 bytes. It echoes the 13 request bytes, then gives the result, the state bits (1 prepared, 2 running, 4 queued), and big-endian time left, sent, dropped and budget. The 48 route bytes follow. A prepared relay reports its full session length. Its 600 s preparation limit is not reported. | `StudioBeacon.h:126-138`, `StudioRelay.h:84-93` | `tests/beacon_state.cpp:64`, `tests/relay_cases.h:77,85` |
| A request first applies any timer or stop condition that is due. | `StudioBeacon.h:126` | Code review only |

Studio accepts only a 71-byte reply that echoes its header (`studio/index.html:7624`) and decodes it in `decode()` (`studio/index.html:7590`).

### Route and session ownership

| Behavior | Source | Host test |
| --- | --- | --- |
| Prepare stores one route: the relay's transport ID, the destination, a next transport ID (all zero for the final hop), a session of 60 to 3,600 s and a budget of 1 to 120. The first two IDs must be non-zero and all three distinct, so the relay never addresses its output to itself. Preparing again replaces the route and clears the counters. | `StudioRelay.h:63-73` | `tests/relay_cases.h:33-39` |
| Start must repeat the prepared 52 bytes exactly. It needs the radio online at a nominal 2,500 bit/s or more, and restarts the clock. | `StudioRelay.h:75-81` | `tests/relay_cases.h:41-46` |
| Prepare and Start are refused as busy in any of these cases: a relay is running, a GPS sender is prepared, field mode is active, or host data waits to transmit. They are also refused outside the standalone host conditions: firmware not ready, console or update mode, not host mode, radio error, promiscuous or implicit header, a Bluetooth host, pairing or an open pairing window, a Wi-Fi host, or a display that is not free. | `StudioRelay.h:62`, `StudioBeacon.h:42-47,134-135`, `RNode_Firmware.ino:58` | `tests/relay_cases.h:37,40,47`, `../tests/beacon_diag/diag_test.cpp:285-291` |
| The GPS sender and the relay exclude each other. Battery sharing Stop cannot end a relay, and relay Stop cannot end a sender. | `StudioBeacon.h:71,131-132` | `tests/relay_cases.h:48,66` |

### Accepted frames and output

| Behavior | Source | Host test |
| --- | --- | --- |
| While the relay runs, every received frame goes to it and none goes to the USB host. | `PacketIO.h:205-208`, `StudioBeacon.h:189-195` | `tests/relay_cases.h:67-69` |
| A frame is considered only if it is 36 to 254 bytes, byte 0 is exactly `50` hex, bytes 2 to 33 equal the transport ID and destination, and byte 34, the context, is 0. Anything else is ignored and not counted. | `StudioRelay.h:95-96` | `tests/relay_cases.h:67-73` |
| In Reticulum 1.6.2's flag byte, `50` hex means: no interface access code, header type 2, no context flag, transport, single destination, data. | `Packet.get_packed_flags()` and `Packet.unpack()` in Reticulum 1.6.2 | Source comparison |
| A considered frame is dropped and counted if any of these hold: its hop count is 7 or more, 4 frames are queued, queued plus attempted frames have reached the budget, 120 distinct frames were already queued this session, or it repeats a queued frame. | `StudioRelay.h:98-110` | `tests/relay_cases.h:74-80,92-93,106-111` |
| A final hop sends header byte 0, the hop count plus one, then bytes 18 onward: 16 bytes shorter. An onward hop sends `50` hex, the hop count plus one, the next transport ID, then bytes 18 onward. Bytes 18 onward, including the encrypted payload, are copied unchanged. Reticulum 1.6.2 Transport rewrites a last hop and a further hop the same way (`Transport.py` 2404-2415), after raising the hop count on receipt (2114). | `StudioRelay.h:112-119` | `tests/relay_cases.h:78,88-90` |
| Each output fits one LoRa frame. Inputs above 254 bytes, which arrive in two parts, are ignored. | `RNode_Firmware.ino:61`, `PacketIO.h:311` | `tests/relay_cases.h:70-73` |

### Duplicates, hops and cycles

| Behavior | Source | Host test |
| --- | --- | --- |
| The duplicate key is SHA-256 over a zero flag byte and bytes 18 onward, cut to 16 bytes. For an accepted frame this is the start of Reticulum's packet hash: the hashable part is the low four flag bits, then bytes 18 onward for header type 2 (`Packet.get_hashable_part()`). The key leaves out the hop count and transport ID, so a copy with another hop count is a duplicate. The output has the same hashable part, so the destination sees the same packet hash. | `StudioRelay.h:101-111` | `tests/relay_cases.h:76-80` |
| Keys last the whole session, including keys of frames that expired unsent. The table never evicts. Once it holds 120 keys every later frame is dropped, so overflowing it cannot get a repeat forwarded. | `StudioRelay.h:98,102,111` | Code review only. `tests/relay_cases.h:103-111` fills the table in a 120-attempt session |
| Hop counts 0 to 6 are accepted, so no output exceeds 7. Several relays can still be configured in a cycle. Each forwards a given frame once per session and adds a hop, so the frame stops at hop 7 at the latest. | `StudioRelay.h:66-67,98,116` | `tests/relay_cases.h:74,88-90` |

### Queue, pacing and budget

| Behavior | Source | Host test |
| --- | --- | --- |
| At most 4 frames wait. A frame still queued 2.5 s after it arrived is dropped unsent. | `StudioRelay.h:13,38-40,98` | `tests/relay_cases.h:92-94` |
| Handoffs to the modem start at least 1,000 ms apart, counted from the previous handoff, not from the end of its transmission. A handoff also waits for the same carrier sense, contention window and airtime lock as host traffic. | `StudioRelay.h:47-49,128`, `RNode_Firmware.ino:411-421,1358-1369` | `tests/relay_cases.h:81-83`, `tests/beacon_contention.py` |
| The budget counts attempts, not confirmed transmissions. A frame is refused when queued plus attempted frames would exceed it. The session stops when the last permitted attempt completes. | `StudioRelay.h:98,123,127,131-134` | `tests/relay_cases.h:85-86,106-111` |
| Sent never exceeds the budget. Dropped stops at 65,535. Both stay readable after a stop until the next Prepare or a reset. | `StudioRelay.h:32,50-58,73` | `tests/relay_cases.h:85` |

### Transmission accounting

| Behavior | Source | Host test |
| --- | --- | --- |
| An attempt is counted before the radio is used. It counts as sent only when the modem reports TX_DONE for every byte handed over. That does not show that anyone received it. | `StudioRelay.h:127`, `RNode_Firmware.ino:414-420`, `PacketIO.h:335-345`, `sx126x.cpp:460-488` | `tests/relay_cases.h:78-79` |
| A refused or failed send counts as dropped and ends the session. | `StudioRelay.h:131-134`, `StudioBeacon.h:307-312` | `tests/relay_cases.h:91` |
| Without TX_DONE within 20 s the board restarts. The session is lost with the rest of RAM, and the radio outcome of that attempt is unknown. Check the board, then prepare again. | `PacketIO.h:335-341`, `sx126x.h:17` | `../tests/beacon_diag/test_sx126x_timeout.py` |

### Timers and stopping

| Behavior | Source | Host test |
| --- | --- | --- |
| An unstarted preparation lapses 600 s after Prepare. A running session ends its configured length after Start. Timers are checked on every loop pass, request, received frame and handoff. | `StudioRelay.h:44-46,81`, `StudioBeacon.h:52-57,126,192,293`, `RNode_Firmware.ino:1412` | `tests/relay_cases.h:45-46,52-55,97-98` |
| A prepared or running relay ends when the board leaves the standalone host conditions. A running relay also ends when the radio goes offline, the nominal rate falls below 2,500 bit/s, or host data waits to transmit. | `StudioBeacon.h:55-56` | `tests/relay_cases.h:99-101` (Bluetooth host, radio offline) |
| USB Stop ends a prepared or running relay. The button ends a running relay. A prepared relay ignores the button and lapses on its timer. | `StudioBeacon.h:131-132,200-203`, `RNode_Firmware.ino:1535-1540` | `tests/relay_cases.h:50-51,96`, `../tests/beacon_diag/diag_test.cpp:292` |
| These also end a running relay: host KISS data; a change of frequency, bandwidth, TX power, spreading factor or coding rate; and stopping the radio. | `RNode_Firmware.ino:396,526,550,576,588,616,631` | Code review only |

### Receive epochs

| Behavior | Source | Host test |
| --- | --- | --- |
| Start discards received frames still queued for the host and begins a new receive generation. Frames heard before Start are neither forwarded nor delivered later. | `StudioRelay.h:78`, `RNode_Firmware.ino:59`, `PacketIO.h:153-168` | `tests/relay_cases.h:22` |
| Stopping a running relay advances the receive generation. Frames queued during the session, and a two-part frame still being assembled, are skipped instead of reaching the host. Frames received after the stop reach the host normally. | `StudioRelay.h:51`, `RNode_Firmware.ino:60`, `PacketIO.h:176-179,194` | `tests/packet_test.cpp:240-246`, `tests/relay_cases.h:50-55,86` |

## Limits

**The relay cannot authenticate.** It never decrypts or checks a signature. The transport ID and destination appear in clear text in every routed frame. Any transmitter in range that copies them can therefore spend the budget, fill the queue or the duplicate table, or replay a frame from an earlier session. Only the destination can verify the sender and reject stale reports. The relay also cannot tell whether anyone received its transmission, or whether the sender uses the same radio profile.

**The relay forwards only one kind of frame.** It does not forward:

- announces, link requests or proofs, so a receiver can never answer through it;
- frames with header type 1, including a sender's direct broadcast with no Next hop;
- group, plain or link destinations, frames with the context flag or an interface access code, or any context other than 0 (resources, link traffic, keepalives, path responses);
- frames for another transport ID or destination, or larger than 254 bytes;
- frames heard before Start or after Stop.

The relay does not read the payload. It would forward any context-free data packet addressed through it to its destination. Only Studio's battery position reports have been exercised, and the host tests use synthetic bytes.

**The relay does not discover or repair routes.** There is no discovery, path learning, alternate route, route repair or rebroadcast. A route serves one transport ID and one destination per USB session. Two sources need their own sender sessions, and two hops need a second relay prepared first.

## Evidence

### Host

The existing suites pass at this commit, built with Crypto 0.4.0 for SHA-256:

- `tests/beacon_state.cpp` built with `-DSTUDIO_RELAY=1` reports 8,337 checks and 0 failures;
- the relay configuration of `../tests/beacon_diag/run.py` reports 641 diagnostic checks;
- `tests/packet_test.cpp` passes for MCU variants 1 to 3.

The commands are in the [relay and receive contract](relay-contract.md#tests). These checks run on a host with test doubles and are not RF evidence.

Only code review covers these paths:

- a running relay stopping on a rate drop or on waiting host data (the tests cover only the refusals at Prepare and Start);
- the sketch's stop calls for host data and radio settings;
- whether Reticulum accepts the relay's actual output. The byte layout is tested and was compared with the Reticulum 1.6.2 source, but no test passes a relay-produced frame to Reticulum.

### Hardware

- A product checkpoint of 28 December 2026, kept on the project's private bench, records forwarded reports on earlier builds while the originals could also be received directly. That shows forwarding took place, not that the hop was needed. It does not qualify this source.
- [TESTING.md](../../TESTING.md) mentions a read-only USB relay status query. A status reply is not forwarding evidence.
- The retained `a3aa32db` application / `9ee98534` running target was built from the same firmware source tree and has BLE/Wi-Fi messaging and recovery evidence in a private bench record. Those checks do not qualify fixed-relay forwarding or a necessary hop. `StudioBeacon.h`, `PacketIO.h`, `sx126x.cpp` and the sketch have changed since the 3c2ec00 release (`../tools/verify_r2_source.py`); results from that older image do not qualify the changed relay.

## Next physical observation

This observation shows, on air, that one fixed hop is necessary and that the relay provides it. It needs three V4 PA R2 boards running one image built from this source, with the image digest recorded. Follow the *Later, with a third radio* steps in the [battery sharing field checklist](../../studio/gps_share.md#field-checklist) and record these:

1. **Setup.** Record each board's image digest and the radio profile. Use the same profile on all boards, at a nominal 2,500 bit/s or more. The receiver's interface must have no interface access code.
2. **Isolation.** Leave the relay board off and run the sender directly, with Next hop empty. Over several reporting intervals, record that the sender's TX count rises while the receiver accepts nothing. Without this step no later result shows the hop was necessary.
3. **Prepare.** Prepare the relay as the final hop. Prepare the sender again with the relay's transport ID, and restart the receiver with the new key. Record the relay status reply. Keep this preparation for the remaining steps.
4. **Off.** Run the sender with the relay prepared but not started. The sender's TX count rises. The receiver accepts nothing. The relay status shows prepared, with nothing sent.
5. **On.** Start the relay within 600 s of Prepare. The receiver accepts reports and the relay's sent count rises. Reports accepted in this phase cannot exceed that increase.
6. **Off.** Use USB Stop and confirm with Status that the relay is off and its route cleared. The sender's TX count keeps rising. The receiver accepts nothing new.

For each phase, record the start and end times, sender TX counts, relay status replies and the receiver's `accepted_count`. A host test, a simulation or a two-radio run in one room does not count as this observation.

A pass establishes one necessary fixed hop for one sender, destination, image, place and profile. It does not establish delivery rate, range, timing, chained relays (one more radio), two sources through one relay (four radios), any reply path, discovery, route repair, a mesh or 64 active peers.
