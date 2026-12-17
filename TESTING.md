# Alpha 1 test record and acceptance plan

This prerelease is intended for controlled hardware validation. It is not production qualified.

## Completed software checks

| Area | Evidence | Boundary |
| --- | --- | --- |
| Shared client | Seven local regression tests. Four consecutive Windows loopback runs after fixing link cleanup. Two independent identities exchanged direct LXMF messages and receipts, transferred a long Unicode message, and reloaded identity and history. | Repeatable short runs use reduced destination stamp work in the test process only. |
| Linux | Both archives rebuilt byte for byte. Each passed file, permissions and dependency checks. Two separate Tk clients using each extracted package sent and received text and protocol receipts under Ubuntu 24.04 in WSL. | The UI runs used private loopback profiles with reduced stamp work. No installation on native Debian or RHEL yet. |
| Android | Build, lint, APK signature and alignment checks. Simulated BLE callbacks. A Python integration run exchanged direct messages across two simulated KISS endpoints, including short reads, eight seconds of Wi-Fi idle, power readback and a standby response. | No Android runtime or physical Bluetooth, Wi-Fi or RF result for this client yet. |
| Studio | All 48 files other than the two updated guides match the previously tested preview. The rebuilt ZIP passed 15 targeted tests including the R2 checker and layout. | Prior Windows USB display checks on four boards and a native Chrome operator check cover the same browser runtime. No blanket guarantee across all boards, browsers or settings. |
| Firmware | Byte-preserved review archive, included application, source tree and target hashes. Historical USB and display checks on Heltec V4 PA R2. | No fresh installation or radio operation for this release. No R8 qualification or general recovery guarantee. |

The messaging engine uses RNS 1.6.2 and LXMF 0.9.4. LXMF's periodic cleanup could tear down a pending link whose first request was still being prepared. The shared router now defers that cleanup for at most 20 seconds per window, without changing the protocol stamp or timeout settings. The production clients retain the library stamp defaults. First contact may take minutes.

## Repeat the isolated checks

Use a clean Python 3.11 environment with RNS 1.6.2, LXMF 0.9.4 and their dependencies. Run from the repository root without Python optimization. These scripts use individual temporary profiles. Do not substitute real identity files.

```sh
python -IB tests/test_messenger.py
python -IB tests/local_delivery.py --fast-test
python -IB tests/local_delivery.py
python -IB tests/radio_delivery.py
```

Omitting `--fast-test` uses standard stamp work on the TCP pair. The radio simulator always uses reduced test work. The simulator checks the interface and protocol across real local Reticulum processes. It cannot establish a device's RF power, Android GATT behavior, propagation or coverage. The companion guides describe [APK checks](android/README.md), [DEB and RPM checks](linux/README.md) and [R2 source verification](firmware/README.md).

## Next hardware checks

Use temporary contacts and non-sensitive text. Record the build, OS, connection mode, action and observed result. Omit identity material, GPS coordinates, SSIDs, addresses, private messages and raw board backups from public reports.

1. Verify checksums and install on an isolated supported Android device, Debian desktop and RHEL desktop. Confirm launch, large-text navigation, rotated layout and clean exit. Use two different client identities on a controlled Reticulum network before enabling any radio.
2. Announce both ways and verify exact addresses. Exchange multiline Unicode, test missing paths, compare received text independently of receipts, interrupt a connection, and check restart and retained history. Repeat against an independent LXMF implementation.
3. With authorized frequencies and suitable antennas, exercise paired BLE and direct Wi-Fi separately. Verify readback, idle behavior, an interrupted session, normal Stop and actual standby. Confirm each radio is released before opening Studio. Check actual transmitted power separately from firmware readback.
4. Compare the connected device's label, firmware digest and both Studio previews with the OLED. Test loss of USB and stale display indication. Test GPS acquisition, lost fix and expiration using a private receiver and opted-in test senders only.
5. Test a configured relay with the direct path physically isolated. Repeat with forwarding disabled. A same-room duplicate cannot independently establish that the relay was necessary. Expand active peer trials as equipment becomes available. A roster containing 64 keys is not a 64-sender delivery test.

**Release decision** — Keep this build in prerelease until native installations, hardware messaging, disconnect handling and compatibility checks have independent results.
