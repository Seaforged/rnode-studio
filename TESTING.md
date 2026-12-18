# RNode Studio and Messenger test record

This prerelease is intended for controlled hardware validation. It is not production qualified.

## Alpha 6 verification

**Studio.** The packaged 1.0.0-rc.16-dev.5 page passed 62 distance and map UI cases in Chrome. Temporary labels follow the complete peer identity across roster reordering, even with identical shortened names. Labels clear on receiver change, feed failure or map closure. Render checks used synthetic positions at desktop, portrait and landscape sizes. The previous physical phone run used alpha 5. The new label controls still need a physical phone check.

**USB.** On 18 December 2026 the final ZIP matched all 8,192 pixels of a Heltec V4 PA R2 running 3c2ec00 in each of three samples in Basic and three in Advanced. The two views sampled different idle pages. The check used an adapter to the physical USB port. It checks the logical display buffer. Optical brightness and the native browser chooser are outside this check.

**Linux.** The alpha 6 DEB and RPM each rebuilt byte for byte. Each passed installation, two-way LXMF text with reduced destination stamp work, a 2,048-byte reply, profile restart and removal in disposable Debian 12 and AlmaLinux 9.9 filesystems under WSL. The final RPM also passed a default-cost run. Cold stamp preparation took about 127 and 282 seconds in that run. Each recipient displayed the exact signed text on the first attempt, and the senders separately saw acknowledgements. The Debian default-cost run passed before a caption change. A later reduced-cost Debian run took 52 seconds to observe the reply under load. The cause is unresolved. These tests used isolated TCP loopback and a virtual display. Physical radio links, native RHEL desktops and dependency downloads remain unverified for Linux.

## Studio GPS distance and device screen

On 18 December 2026 two Heltec V4 PA senders running the 1105919 pilot sent reports over a direct 915 MHz link to a third board running 3c2ec00. The boards stayed on USB. A passive Windows receiver passed the received frames to Reticulum and checked the signed positions against the roster and canvas in Chrome. The test kept coordinates in memory. The two senders each recorded 908 transmitted payload bytes in each run.

| Input | Sender 1 mapped | Sender 2 mapped | Times both were current |
| --- | ---: | ---: | ---: |
| Encrypted synthetic reports generated on the PC | 3/4 | 4/4 | 3 |
| Fresh encrypted reports generated on the boards | 4/4 | 4/4 | 3 |

Every report accepted by the receiver reached the map and expired. One synthetic report was missing at the receiver. The byte counters cannot identify where it was lost. Two nearby fixes sometimes shared one marker. The distance was visible while fixes overlapped and cleared after expiry. Both senders stopped on their timers. All three radios returned to standby.

The radio run used the distance integration before the grid label adjustment. On the revised Studio 1.0.0-rc.16-dev.4 page, Chrome on a Galaxy S20 displayed 1.11 km for two synthetic positions about 1,112 m apart in portrait and landscape. The controls cleared the result after updates stopped. The test used touch to open and close the map and automation to choose the endpoints. A first capture lost the result during capture. A repeat kept refreshing the synthetic positions until capture finished, then checked expiry separately.

The revised page matched all 8,192 pixels in each of three logical display samples per view on one 3c2ec00 board. The browser used a serial adapter connected to physical USB. This checks both preview renderers against the returned framebuffer. It does not measure panel brightness, optical output or the native USB chooser.

These short tests do not establish ranging accuracy, sustained delivery, a required relay hop or 64 simultaneous physical senders.

## Physical Android result

**Alpha 4 passed direct two-way messaging on the tested hardware.** The [published APK](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha4) was built from [39df12e](https://github.com/Seaforged/rnode-studio/commit/39df12e2c274c981df15bcd3eadfe74e2741e74d). The installed APK on a Galaxy S20 5G running Android 13 matched SHA-256 `b0b60d06487f69d956a9c07bc9c76d87a9d065c23e2f78491d53b2868b5c7032`. The phone connected to one Heltec V4 RNode at a time. A second physical RNode connected over USB to a Windows test peer. The two radios exchanged Reticulum traffic over LoRa. No firmware changes or GPS reports were involved.

| Check on the published build | Bluetooth LE | Direct Wi-Fi |
| --- | --- | --- |
| Stamp reused after process exit and connection idle for at least 15 seconds | Passed | Passed |
| New phone announcement validated by the PC | 231 bytes | 231 bytes |
| Exact signed short message on the phone and signed reply on the PC | Passed | Passed |
| LXMF acknowledgements for both directions | Passed | Passed |
| Phone TX / independent PC KISS RX at reply acknowledgement | 659 / 659 bytes | 659 / 659 bytes |
| Phone RX / PC KISS TX at reply acknowledgement | 920 / 920 bytes | 920 / 920 bytes |
| Normal Stop and independent standby checks | Passed | Passed |

These are two individual runs with one previously known contact. The application counters describe interface data at the indicated instant. During Bluetooth shutdown the PC observed another 99 bytes after that comparison. The Wi-Fi controller verified cleared storage on its third cleanup attempt. The phone forgot the temporary network, temporary Nearby Devices access was revoked and both radios matched their baseline settings.

The preceding development build [343effe](https://github.com/Seaforged/rnode-studio/commit/343effea4d3e53c4ce1880183176d9d368e4b07f) also exchanged both ways. Its first Bluetooth contact held the unverified sender and content until the sender announced, then displayed the signed message. The first Wi-Fi run required a separate cleanup check. Both runs exposed duplicate RX accounting in the app. The published build counts decoded data separately from Reticulum's accepted-byte counter. A regression test failed before that correction and passed afterward.

Offline preparation uses the standard Reticulum destination settings. The PC took about 15 minutes to prepare and reload its stamp under load. The phone reported a saved stamp within about 65 seconds of starting preparation. These are individual observations. No timing guarantee follows. The earlier alpha 3 failure did not record stamp activity on the phone, so its exact cause remains unresolved.

Open checks include first contact on the final build with a new identity, deliberate interruption and reconnection, TalkBack speech, other phones, physical Linux package interoperability, and extended range. This direct exchange does not demonstrate relay coverage or arbitrary mesh routing.

## Alpha 3 software checks

The [alpha 3 prerelease](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha3) uses commit `6991510`. All eight public downloads matched their local SHA-256 hashes. Studio alpha 2 and the 3c2ec00 firmware review archive are unchanged.

| Area | Verified | Still open |
| --- | --- | --- |
| Messenger | Twenty local unit tests passed. A separate upstream LXMF peer verified delayed first contact, signed direct and opportunistic text, ticketed replies, expiry and restart. Two simulated radio endpoints exchanged text and a 2,048-byte resource and accepted standby requests. | Independent checks on real Android and Linux radios, including disconnection and physical standby. |
| Android | Two host test groups covered BLE callbacks and interface logic. Build, lint, APK signature, development certificate continuity and native library alignment checks passed. A physical phone connected over both BLE and Wi-Fi and returned the modem to standby. | The receiving peer failed to learn a path during both physical tests. See the hardware result below. |
| Linux | Two builds produced identical DEB and RPM files. Installed clients exchanged messages in both directions over loopback using Tk in Debian 12 and AlmaLinux 9.9 user spaces under WSL. Both packages were removed successfully. | Tests used cached dependencies and a shared kernel. Clean dependency installation, native graphical sessions and RHEL remain open. |

## Earlier alpha 3 hardware attempt

On December 17, 2026 the published alpha 3 APK was installed on a Galaxy S20 5G running Android 13. The installed package matched its published SHA-256. A validation message survived rotation in both directions. The phone used an existing Bluetooth bond with the board's Bluetooth enabled, then a separate temporary RNode Wi-Fi network. Each session used a fresh PC peer and a second physical RNode over USB.

| Check | Paired BLE | Direct Wi-Fi |
| --- | --- | --- |
| Radio startup readback, Online and at least 15 seconds idle | Passed | Passed |
| Peer learned a path after the phone requested Announce | No, observed for just over two minutes | No, observed for about 62 seconds |
| Completed TX bytes reported by the phone's board after the run | 0 | 0 |
| Normal Stop and independent USB standby checks | Passed | Passed |
| Signed text and reply over the air | Not reached | Not reached |

Online reports an active interface. Announce requests asynchronous work. Neither confirms a packet left the radio. Alpha 4 adds offline preparation and separate adapter counters to distinguish these stages.

## Simulated first contact

With the Android Python bootstrap on Windows, two fresh profiles returned from Announce before their background stamp workers began. Both simulated interfaces stayed online with zero writes until the four-minute observation ended.

A separate run at the same default settings showed the first adapter write at 139.16 seconds. The other client had learned that path by 140.06 seconds while its own stamp was still pending. Both paths were present at 348.92 seconds. The clients then passed direct text, 2,048-byte resource transfers and receipts in both directions, followed by simulated standby. These are samples from one host under variable load. Only a measurement on the phone can establish how far its request progressed.

## Alpha 2 baseline

| Area | Evidence | Boundary |
| --- | --- | --- |
| Shared client | Twelve local regression tests. A Windows loopback pair exchanged direct LXMF messages and receipts, transferred a long Unicode message and reloaded identity and history. Failed outgoing writes no longer evict a saved row or queue an unsent message. Incoming text and receipts are retried on the next status check after a storage error. | Unsaved data can still be lost if the process terminates during a storage outage. |
| Independent peer | Two runs against a separate upstream LXMF application passed both ways. A ticket-enforcing receiver checked signatures, reply stamps, message IDs, Unicode and a 2,048-byte resource. An unproved transfer stayed queued and became unconfirmed after restart. | Both peers use the same RNS and LXMF versions. See the [interop procedure](tests/interop/README.md). Sideband remains a separate test. |
| Linux | Two isolated distribution environments under WSL used apt on Debian 12 and dnf on AlmaLinux 9.9. Each exercised the installed client, its dependencies, two-way Tk messaging, receipts and package removal. | These are disposable user spaces with a shared kernel. Full graphical logins and a Red Hat Enterprise Linux installation remain unverified. |
| Android | Build, lint, APK signature, native library alignment, simulated BLE callbacks and JVM interface checks. The Python adapters exchanged direct messages across two simulated KISS endpoints, including short reads, eight seconds of Wi-Fi idle, all five radio settings queried after startup and a standby response. | The extracted Python startup test used host native dependencies. An Android runtime, physical Bluetooth, Wi-Fi and RF still need testing. Firmware settings are reported values, not RF measurements. |
| Studio | All 48 files other than the two updated guides match the previously tested preview. The extracted ZIP passed 63 targeted tests including the R2 checker, map I/O, beacon receiver and layout. | Earlier USB display checks on four boards and a native Chrome operator check cover this browser runtime. |
| Firmware | Byte-preserved review archive, included application, source tree and target hashes. Historical USB and display checks on Heltec V4 PA R2. | No fresh installation or radio operation for this release. No R8 qualification or general recovery guarantee. |

### How to read a message receipt

The messaging engine uses RNS 1.6.2 and LXMF 0.9.4. In alpha 1 a ticketed reply could obtain a protocol receipt even though the recipient rejected it. Alpha 2 lets the router apply the receiver's reply ticket before final packing. A separate test confirmed that a protocol proof can still arrive for an unsupported message. The clients therefore label acknowledgements separately from inbox acceptance. Verify the received text at the other endpoint.

Link cleanup now tracks each pending link's 20-second grace window independently. A new link no longer inherits a previous link's deadline. The production clients retain the library stamp defaults. First contact may take minutes. The short TCP, simulated radio, interoperability and desktop tests lower destination stamp work inside their isolated test processes.

One Windows run at the library defaults reached the 720-second test deadline without both paths. A fresh run at the same defaults recorded the first stamp and path after 36.9 seconds and both after 85.8 seconds. It then passed both message directions, receipts, resource transfer, identity and history recovery. The first run did not record individual stamp progress. Its root cause is unresolved. The repeat establishes operation, with no first-contact timing guarantee.

### What the 64-marker check proves

Two local runs displayed 64 distinct synthetic markers in Chrome in 2.03 and 2.22 seconds from the start of delivery. The test prepared signed, encrypted RNS SINGLE packets in advance, waited for the synthetic fix epoch, then dispatched them through the receiver, temporary map files, loopback HTTP server and browser. It also checked rejection of a 65th identity, a duplicate epoch, expiry and cleanup.

An earlier run generated all packets inline on the same busy PC. The receiver held 64 positions after 3.70 seconds, but Chrome did not show all 64 together before expiry. The production five-second freshness rule was unchanged. These results support a software capacity claim only under the tested conditions. The on-air limit remains unknown.

## Alpha 3 first-contact checks

The [desktop test](linux/test_desktop.py) also ran against the exact published DEB and RPM payloads in isolated Debian 12 and AlmaLinux 9.9 user spaces under WSL. It announces only the recipient first. While the sender shows an acknowledgement, the other client must show a verification prompt without listing the sender or the message. A later sender announcement must release exactly one signed multiline message. The test verifies the full 2,048-byte UTF-8 reply independently of the receipt, then restarts the client and compares the address and both stored rows. These hidden Tk windows use temporary profiles, reduced stamp work and loopback only.

To repeat with an installed package in a graphical session, use the current test source and run `python3 -IB linux/test_desktop.py /usr/share/rnode-messenger`. The test also accepts the path to the extracted application directory.

The first-contact regression starts with only the recipient announced. The reference peer sends one direct packet containing a reply ticket and one opportunistic packet. Before the sender announces, the API must reveal only a pending count. After the announcement, both signed texts must appear once. Replies must pass the reference peer's ticket checks. A separate identity tests expiry followed by a late announcement. The test shortens only that hold to three seconds. See the [interoperability procedure](tests/interop/README.md).

On Windows with Python 3.11, a localhost transfer produced delivery receipts while a Reticulum 1.6.2 resource watchdog divided by a zero round-trip time. The isolated test participants now exit on unhandled worker exceptions. When wall-clock precision is coarse on Windows, the test gives the link and resource modules a clock based on elapsed time. This adjustment applies only to the test processes. The upstream issue remains relevant to an unmodified Windows runtime.

## Repeat the isolated checks

Use a clean Python 3.11 environment with RNS 1.6.2, LXMF 0.9.4 and their dependencies. Run from the repository root without Python optimization. These scripts use individual temporary profiles. Do not substitute real identity files.

```sh
python -IB tests/test_messenger.py
python -IB tests/test_delivery_edges.py
python -IB tests/local_delivery.py --fast-test
python -IB tests/local_delivery.py
python -IB tests/radio_delivery.py
python -IB tests/radio_delivery.py --default-stamps
python -IB tests/interop/check.py
python -IB tests/map_burst.py
```

Omitting `--fast-test` uses standard stamp work on the TCP pair. For simulated radios, use `--default-stamps` to exercise the library defaults with a 720-second preparation deadline and a separate 60-second path deadline. The shorter radio test lowers the destination cost and value to 8 inside the test processes. Both radio modes load the Android Python bootstrap under host Python. They check stamp readiness, local writes, accepted bytes and remote path discovery separately. An adapter write alone provides no evidence of physical transmission. The longer check can time out during first contact.

The map test also needs Playwright and Google Chrome. Run these checks one at a time. The companion guides describe [APK checks](android/README.md), [DEB and RPM checks](linux/README.md) and [R2 source verification](firmware/README.md).

## Next hardware checks

Use temporary contacts and non-sensitive text. Record the build, OS, connection mode, action and observed result. Omit identity material, GPS coordinates, SSIDs, addresses, private messages and raw board backups from public reports.

1. Verify checksums and install on an isolated supported Android device, Debian desktop and RHEL desktop. Confirm launch, large-text navigation, rotated layout and clean exit. Use two different client identities on a controlled Reticulum network before enabling any radio. Record time to each first announcement and path separately.
2. Announce both ways and verify exact addresses. Exchange multiline Unicode, test missing paths, compare received text independently of receipts, interrupt a connection, and check restart and retained history. Repeat against an independent LXMF implementation.
3. With authorized frequencies and suitable antennas, exercise paired BLE and direct Wi-Fi separately. Verify readback, idle behavior, an interrupted session, normal Stop and actual standby. Confirm each radio is released before opening Studio. Check actual transmitted power separately from firmware readback.
4. Compare the connected device's label, firmware digest and both Studio previews with the OLED. Test loss of USB and stale display indication. Test GPS acquisition, lost fix and expiration using a private receiver and opted-in test senders only.
5. Test a configured relay with the direct path physically isolated. Repeat with forwarding disabled. A same-room duplicate cannot independently establish that the relay was necessary. Expand active peer trials as equipment becomes available. A roster containing 64 keys is not a 64-sender delivery test.

**Release decision** — Keep this build in prerelease until native installations, hardware messaging, disconnect handling and compatibility checks have independent results.
