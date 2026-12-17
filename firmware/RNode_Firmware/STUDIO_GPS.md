# Studio GNSS for Heltec WiFi LoRa 32 V4 PA R2

This is a local derivative of RNode Firmware 1.86, revision `9b39b6ce5962007fafefc22034082f354eff3374`. The upstream two-byte protocol version remains 1.86. Identify the extension by its application hash and a validated GPS v1 reply.

## Target

Use only the Heltec V4 PA ESP32-S3 R2 board with the manufacturer's L76K accessory. Verify the exact board, USB ID and embedded 2 MB PSRAM before loading it. Flash capacity is a different measurement. The build flag identifies the wiring at compile time. **Do not load this image on the R8.** Heltec's [standard V4 test](https://github.com/HelTecAutomation/Heltec_ESP32/blob/6ab5cf916e01b0930eaa2245323c728f849705c4/examples/Factory_Test/WiFi_LoRa_32_V4_FactoryTest/WiFi_LoRa_32_V4_FactoryTest.ino#L411-L424) and [R8 test](https://github.com/HelTecAutomation/Heltec_ESP32/blob/6ab5cf916e01b0930eaa2245323c728f849705c4/examples/Factory_Test/WiFi_LoRa_32_V4_R8_FactoryTest/WiFi_LoRa_32_V4_R8_FactoryTest.ino#L412-L423) differ. On R2 the active-low control is GPIO34 and GPIO42 releases reset. UART1 uses 9600 8N1 with MCU RX39 and TX38. The code never sends commands to the receiver.

## Build

Use the ESP32 core 2.0.17 and dependencies from this tree's Makefile. The pilot uses the ESP32-S3 GCC 8.4.0 esp-2021r2-patch5 toolchain and esptool 4.5.1. Use a dedicated build directory. The project folder must be named RNode_Firmware.

```sh
arduino-cli compile --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc --build-path ../out --build-property build.partitions=no_ota --build-property upload.maximum_size=2097152 --build-property "compiler.cpp.extra_flags=-DBOARD_MODEL=0x3F -DSTUDIO_GNSS_HELTEC_V4_R2=1" .
g++ -std=c++11 -Wall -Wextra -Werror -O2 tests/gps_test.cpp -o /tmp/gnss-test
/tmp/gnss-test
```

This is an application build. Preserve the original partition layout, settings and bootloader. The pilot verifies an existing 2 MiB app partition at 0x10000 and compares the compiled partition table against the original. The running app digest must match its embedded SHA-256 before a stored target digest can be updated. Read the firmware and target hashes again after reset. The full device snapshot is private, tied to one physical board and excluded from distributable artifacts.

## USB protocol

The complete request is `C0 76 01 C0`. This is a private extension. The reply is KISS operation 0x76 with the usual C0 and DB escapes. After unescaping, the 32-byte payload uses network byte order. Do not log these payloads. Stock 1.86 has no reply. Only USB bytes enter the recognizer. Only native USB receives the reply, regardless of any switch between host transports. Reading GPS sends no LoRa packets.

| Bytes | Type | Value |
| --- | --- | --- |
| 0–3 | bytes | ASCII GPS followed by 01 |
| 4 | bits | 0 enabled, 1 recent NMEA, 2 position, 3 altitude, 4 HDOP, 5 UTC, 6 satellites. Bit 7 reserved. |
| 5–7 | u8 each | Satellites used, GGA quality, reserved zero |
| 8–11 | u32 | Age in ms from the receiver queue time bound. FFFFFFFF when unavailable. |
| 12–15, 16–19 | i32 each | Latitude and longitude in 10⁻⁷ degrees |
| 20–23 | i32 | Altitude above mean sea level in centimetres |
| 24–25 | u16 | HDOP in hundredths |
| 26–29 | u32 | Unix seconds from valid time-matched RMC, years 2000–2099 |
| 30–31 | u16 | Wrapping count of checksum-valid G-prefixed NMEA sentences |

The first request powers the receiver. After 120 seconds without another request the loop releases the UART and disables the rail. Position requires GGA quality 1–5, a valid time of day and coordinates in range. Missing optional fields are zero with their flag clear. Zero latitude or longitude is valid with the position flag. A no-fix GGA, void RMC or expiration invalidates the fix. The RC7 candidate uses the last observed empty UART queue or the time of a bounded discard as a conservative time for the sentence terminator. This bounds queue delay. It cannot determine time spent inside the GNSS receiver. The installed pilot used parser time. Both versions use the same 32-byte message. The receiving host must verify which build is installed. A fix expires at 5,000 ms in the RC7 candidate. No coordinates are retained in flash.

The service handles up to 128 bytes per pass. A partial sentence expires after 500 ms. A queue not seen empty for at least one second or a backlog of at least 960 bytes clears the observations, partial sentence and bytes pending at the start of that pass. The last GGA time and the most recent timed void RMC still block a matching GGA after that discard. Powering down the receiver or arming a new FIELD session clears both checks.

Matching uses UTC milliseconds of day. GGA has no date. To prevent a void RMC from suppressing a fix at the same time every day, the parser retires its veto on a valid GGA with a different time after at least 12 hours of receiver operation since that RMC. A frozen time alone cannot release the veto. The parser accepts a new epoch across midnight. It does not prove GNSS time authenticity or order arbitrary out-of-sequence observations. A matching active RMC with a valid date supplies calendar time.

### Ownership of the command stream

Connect one controlling host. For ordinary KISS commands, connected Bluetooth takes precedence, followed by a connected TCP client and then USB. A change of owner or tracked stream generation discards pending input, decoder state and the transmit queue. While Bluetooth owns the decoder the loop drains competing USB and existing TCP input in bounded portions. Stop other writers and wait for an idle boundary before reconnecting. The first bytes offered during handoff may be discarded. During idle TCP the dedicated local USB GPS recognizer can still answer. An incoming remote byte interrupts a partial GPS request. A failed TCP read contributes no byte to the decoder. An idle TCP connection retains the existing inactivity timeout.

The BLE receive ring accepts complete writes or discards the pending stream on overflow. A disconnect invalidates the receive stream and pending notifications. The notification payload starts at 20 bytes and is limited by the negotiated MTU minus three bytes, capped at 512. Desktop checks exercise deterministic event order only. Check actual Bluetooth connection transitions, interrupt load, TCP timeouts and delivery on a board before deployment. Run `python -IB tests/transport_test.py` for the routing checks and see [packet tests](tests/PACKETS.md) for counters and queue semantics.

## Checking reception

The optional USB request `C0 76 02 C0` uses the same KISS command with a separate, position-free 12-byte reply. This request also starts or renews the two-minute receiver session. See the [L76K protocol specification, section 2.2.3](https://uelectronics.com/wp-content/uploads/2026/01/Quectel_L76K_GNSS_Protocol_Specification_V1.1.pdf#page=15).

| Bytes | Value |
| --- | --- |
| 0–3 | ASCII SKY followed by 01 |
| 4 | Bits 0 enabled, 1 recent validated GSV, 2 recent positive carrier-to-noise density ratio |
| 5 | Second character of the last GSV talker, P for GP (GPS and QZSS), L for GL (GLONASS), D for BD (BeiDou) |
| 6 | In-view count reported by that talker only |
| 7 | Highest positive C/N₀ across all accepted GSV pages in the last five seconds, in dB-Hz |
| 8–9 | Big-endian age of the latest valid GSV in milliseconds, FFFF when absent |
| 10–11 | Big-endian wrapping count of accepted GSV sentences |

No talker, count in view or signal is inferred when the corresponding flag is clear. A recent positive signal may come from another talker. Neither the count nor the peak establishes a position. This diagnostic accepts full pages and partial final pages with an optional signal ID, including a zero-view report. Invalid numeric fields invalidate a page. The USB sender makes one additional write of any unsent suffix after a short write. Hosts must still handle timeouts.

The battery pilot also accepts empty elevation or azimuth fields during acquisition. Numeric fields that are present must pass the same bounds. The diagnostic never substitutes a value for a missing field.

## Identifying a board

The four uppercase hexadecimal characters on the built-in OLED match the suffix of the Bluetooth name, such as **3B16** in **RNode 3B16**. This short label is separate from the EEPROM serial and the Reticulum identity. Use it to match a physical board to the radio you selected. Multiple radios can share a suffix. If the display shows **----**, the name is unavailable. Use the USB blink control to confirm a board in either case.

The label appears in standby, online, on the diagnostics and IP pages, beside the field timer, and above GPS SHARE or RNS RELAY. An external framebuffer controls its own content. Pairing and errors retain their alerts.

On builds supporting the label query, `C0 76 06 C0` reads it over native USB without enabling Bluetooth or starting GNSS. The 12-byte response on operation 0x76 consists of ASCII `RID`, version byte 1, the four EEPROM serial bytes in stored order and the four ASCII label characters. Reserved KISS bytes use the usual escaping. Check the version and serial and treat `----` as unavailable. Older images can ignore this request. The label conveys no authorization.

## Battery field check

An explicit USB-only `C0 76 03 46 49 45 4C 44 C0` (03 followed by ASCII FIELD) starts a single timed check in host standby. The receiver can remain active for up to 900 seconds from the first arm. The firmware checks the deadline on each service pass. A blocked loop can delay shutoff. This overrides the usual two-minute GPS idle timer during the check. A duplicate arm does not restart the timer. Use `C0 76 04 C0` to check state, or `C0 76 05 C0` to end the walk. Read the summary before a reset or another arm. Pairing and display overrides retain priority. Battery power must be uninterrupted.

The OLED indicates elapsed time, WAIT before NMEA, SCAN while searching, FIX with a current position and LOST after a previous fix. Used is the satellite count from GGA. Max CN is the highest positive GSV carrier-to-noise density ratio seen during the walk. TTFF measures seconds from arm to the first accepted GGA position. The walk activates no radio, sends no packets, writes no persistent settings and stores no location history. Normal USB position queries remain possible. The summary lives only in RAM. Photograph the screen before reconnecting if the USB host may reset the board.

During FIELD a short user-button press (up to 700 ms) may wake a blank screen but cannot toggle or save Bluetooth. This includes a press started during the check and released just after it ends. New short presses after the check regain their usual behavior. With the screen awake, a press lasting 701–5,000 ms still requests sleep and clears the in-memory summary. The longer pairing and console actions are unchanged. Read the summary before sleeping or resetting. Run the host boundary test with `python -IB tests/field_button_test.py`.

Each of these requests returns 16 bytes under KISS 76. Bytes 0–3 are ASCII FLD and 01. Byte 4 contains bits 0 active, 1 current fix, 2 at least one accepted position, 3 expired, 4 session started, 5 recent navigation data, 6 refused or conflict and 7 current count known. Bytes 5–7 show satellites used now, highest C/N₀, and maximum satellites used in a valid position. Four big-endian u16 values follow. These are elapsed seconds, first fix in seconds, age of the last accepted GGA position in seconds and valid position count. Missing times use FFFF. The age saturates at FFFE.

This R2 build also stages the entire firmware target hash in the ESP32 EEPROM buffer before one commit. If that commit fails, it resets to reload the persistent value. Verify stored and running hashes after reset. This change does not guarantee recovery from every power interruption.

## Optional battery location sharing

For this pilot add `-DSTUDIO_BATTERY_GPS=1` to the C++ flags above. Both Studio defines must be present. Normal GPS builds omit the sender. The battery image increases the loop task stack to 12 KiB. Measure remaining stack, GNSS acquisition, send latency and battery life on the intended board before deployment.

Start with a fresh session in Studio RC9 under **Advanced → GPS → Battery sharing**. Use the dedicated receiver's public key. Leave Next hop blank for direct delivery or enter a known Reticulum transport ID with a route. Prepare creates a volatile identity with fresh randomness from the browser. Pin its public key in the receiving Studio helper using `--beacon-key`. Repeat for each sender. Verify the intended destination before confirming Start. Preparation expires after ten minutes.

Use a matching Online radio profile in normal host mode with a nominal bitrate of at least 2,500 bit/s. A lower rate is refused. The sender never changes the profile. GPS SHARE indicates the active timer. During the session a fresh GPS fix with matching UTC can trigger one signed and encrypted Reticulum DATA packet every 3–300 seconds. A queued fix reaching two seconds of age is dropped. The interval starts at radio handoff, including a handoff that fails. If a new GPS sentence invalidates a queued report before handoff, the next matched UTC epoch can replace it. The encoder waits at least 250 ms between attempts. A busy channel, an airtime limit, loss of UTC or a late arrival may leave gaps. The TX counter measures local sends. Check the receiving map for delivery. There is no reply, path discovery or forwarding by the sender.

Unplug USB only with uninterrupted battery power. To stop, press and release the user button during sharing or use Stop sharing in Studio. Host data, switching to standby, a connected Bluetooth or TCP client, expiry after 1–60 minutes and reset also end the session. Allow an in-progress transmission to finish. Stopping sharing leaves the configured radio state alone. Stopping the receiver or closing the browser cannot stop a detached sender. A reset requires new preparation, receiver registration and consent.

### USB protocol

Native USB KISS command `77` hex carries `BGS1`, operation byte, four random request bytes and the four EEPROM serial bytes. Status (1) and stop (4) take just this header. Prepare (2) appends a fresh 32-byte secret from a trusted host, 64-byte receiver public key, 16-byte next hop (zero for direct), interval and duration in unsigned big-endian seconds (two bytes each). Never log, save or reuse the seed. Start (3) appends the 64-byte prepared public key and 16-byte destination. The 117-byte response contains the original 13-byte header, result, flags (prepared, running, fix, pending), interval, seconds remaining, send count (three big-endian u16s), public key, destination and next hop. Only zero denotes success. See Studio's gps_share.md for the on-air format and limits.

## Data handling

A program with local USB access can request a position and, on the battery image, start a session. Use one trusted serial owner at a time. USB does not authenticate the host. Positions are private to the configured receiver and anyone with access to its map data. Radio observers can still see the destination and timing. Direct USB reads and FIELD do not start sharing. The separate host Link helper supports acknowledgments. Battery reporting is one-way. Neither mode converts Sideband telemetry.
