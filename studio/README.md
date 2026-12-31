# RNode Studio 1.0.0-rc.16-dev.5

Engineering preview for testing. Configure an RNode over USB, read live radio settings, inspect KISS frames, save an EEPROM backup, generate a Reticulum configuration, or practice with a virtual device.

## Start Studio

1. Extract the ZIP. Keep `index.html`, `serve.py` and `THIRD_PARTY_NOTICES.md` together.
2. In the extracted directory, run `python -I serve.py` with Python 3.11. The server uses the standard library and binds only to IPv4 loopback.
3. Open [Studio](http://127.0.0.1:8765/) in desktop Chrome. Use the same browser profile, address and port each time if you provision devices. Close the server with Ctrl+C.
4. Try **Virtual RNode** first. To use a board, turn off the simulator, close other programs using the port, select **Connect USB** and choose the device. Check the live serial, model and firmware. Use **Advanced → Overview → Poll Device** to refresh them.

The reference bench used Windows, Chrome, three Heltec LoRa32 V4 PA boards with SX1262 and RNode firmware 1.86. Other profiles are available. They have different capabilities and have not received the same hardware testing. The Studio version in the title is independent of the connected device’s firmware.

## Identify a Heltec firmware build

On a verified Heltec LoRa32 V4 PA reporting firmware 1.86 or later in the 1.x series, choose **Advanced → Overview → Identify firmware & board**. Studio reads the running application digest and the target stored on the device. It labels known GPS builds, two private R2 images and the tested stock 1.86 image. A label identifies the running bytes. It does not approve or install a build. An unrecognized build can still support GPS. If the target differs, check the installation before changing anything. The comparison is read-only and cannot distinguish R2 from R8 hardware.

When the running and target digests are the same and belong to `3c2ec00`, the private recovery image or the private candidate with application file `a3aa32db`, Studio also requests the four-character Bluetooth name over USB. Compare it with the board's OLED before moving a cable. Use **Blink** if a name is missing or duplicated. The eight-digit USB serial remains in the browser tab title and badge tooltip after the badge switches to the short name.

In a review archive, read `REVISION.txt` for the exact Studio commit. In **Advanced → Overview**, compare **Studio HTML** with the first 12 digits of the `index.html` SHA-256 in `SHA256SUMS.txt`. Studio gets this fingerprint from the local server. A file opened directly may show it as unavailable. Battery, signal and radio age labels measure time since the browser received each report. Buffered data can arrive late. GPS fixes have a separate expiry check.

## Watch a device screen

Connect over USB and select **View screen** from Quick Setup or Overview. The viewer is also in **Basic → Wireless & Screen** and **Advanced → Display & LED**. To watch several boards, use a separate visible Chrome window per board and check each serial. Each port can be opened by one client at a time.

On supported firmware (1.79 or later), Studio requests the two 64 × 64 display buffers about once a second while the section and tab are active. It uses the saved orientation on the tested Heltec V4 PA. Pause clears the image and stays in effect in that tab until Resume. Leaving the section, hiding the tab or disconnecting clears the image. A failed read clears the canvas. Studio discards an outstanding late reply before accepting a new read of the same kind. If the frame never arrives, disconnect and reconnect USB. The image refreshes only in the active screen view.

The image represents the device’s screen memory. The physical OLED can be dim, asleep or wired differently. A memory read cannot measure light output, resolve subsecond animation or diagnose panel damage. Virtual RNode cannot show a physical screen. Studio hides the screen during detected pairing, but other content can be private. Pause before sharing the window. Screen bytes are excluded from the console and diagnostic logs.

## GPS pilot

**Installation boundary.** The local `3c2ec00` firmware ZIP contains an application for engineering review. Studio's stock installer cannot load it. A 200-byte EEPROM export cannot restore the previous application or the full flash contents. Keep the board's verified full backup and rollback application separate from the review files.

**Advanced → Flash → R2** can check the exact local review ZIP before service. The [Windows USB service helper](docs/r2-service.md) covers the R2 sender upgrade from `1105919` to `3c2ec00` and a return to the verified original application. It requires a private full backup and a responsive board. A partial write that prevents startup requires separate manual recovery.

The [offline recovery file check](docs/r2-recovery.md) covers the documented 5653 transition only. It cannot install firmware or recover an interrupted write.

A private build from the candidate builder is neither of these. Neither helper accepts it. Read [Qualify a private firmware candidate](docs/candidate-firmware.md) for its receipt, approval, checks and rollback limits.

The private Studio GNSS firmware branch for Heltec V4 PA **R2** and an attached L76K adds a USB-only position request. The build retains the upstream 1.86 version number. Stock 1.86 does not answer this request. Never load the R2 build on the R8. The USB board profile alone cannot distinguish those variants. A stock GitHub firmware installation replaces the GPS extension.

Connect over USB, verify the intended serial, then open **Advanced → GPS → Start reading**. Allow time under open sky for the first fix. A growing NMEA count confirms data from the receiver. A valid position requires a separate fix indicator. Coordinates stay hidden until **Show position**. Stop reading, switch views or hide the tab to clear the display. The receiver normally powers down about two minutes after the last USB request. An active battery sharing session keeps it awake. Local software with USB access can request coordinates. No position is sent over radio by reading this panel.

On firmware with reception diagnostics, **Satellites used** comes from the navigation solution. **In view** covers the last reporting satellite system. The peak C/N₀ in dB-Hz covers all accepted satellite reports in the previous five seconds. A positive signal can precede a fix. A missing report leaves visibility unknown. Older GPS builds can still report a position without reception details. A position timeout clears the display. Reading stops if the first request times out or two consecutive requests time out. After a successful read, Studio waits up to three seconds for a delayed reply, discards it and tries once more. If the old answer never arrives, reconnect USB. Expired coordinates cannot be revealed.

For an isolated encrypted Reticulum test, first get a fix and disconnect Studio. Run the optional [GPS sharing helpers](gps_share.md) with the port and eight-digit serial of your board. The local proof uses two temporary identities and loopback TCP. It does not contact an external recipient. Other Reticulum interfaces require explicit opt-in and a pinned peer. These helpers use a private Studio message format. They do not publish Sideband location telemetry.

## Network map

For a field run, follow the [field checklist](gps_share.md#field-checklist).

Open **Advanced → GPS → View network map**. To plot the connected board, also choose **Start reading** and **Show position** after a fix. Hiding the position removes its marker. The map can run without a USB board. Use **Fit all**, the zoom controls or the arrow keys. Select a source to follow its current position. Pan manually to stop following or choose **Fit all** to return to the group. Circles group nearby pins. Values shown are geographic coordinates, not surveyed accuracy or range measurements.

For remote markers, run the [Reticulum receiver](gps_share.md) with explicitly pinned sender identities. Start this server with the same private directory.

~~~powershell
New-Item -ItemType Directory -Force -Path "$env:LOCALAPPDATA\RNodeStudio" | Out-Null
python -I serve.py --map-dir "$env:LOCALAPPDATA\RNodeStudio\map"
~~~

The receiver and server should run as the same user. Use an empty local directory protected by your OS account. A process able to write that folder can supply false markers. The local server trusts the receiver files. Only opt in on a trusted computer. Stop the receiver normally to clear its files. After a forced stop, see [recovery of an abandoned RC8 session](gps_share.md#after-a-forced-stop). Older session folders require manual review.

**Between reports.** By default, current fixes disappear after five seconds. To see where a trusted peer was last heard, select **Keep last-known peer markers** while the map and receiver are open. An amber ring marks an earlier position. It cannot be followed and never counts as current. The tab retains at most one position per peer in memory until the fix reaches 90 seconds of age. No USB location is retained this way. Turning this option off, losing the feed, or restarting the receiver clears these markers. Older receivers without session identifiers support current fixes only.

If the receiver process stops abruptly, the local server may still have its roster. An earlier marker can remain until the 90-second limit. It does not show that the receiver is still running or that a peer is still there.

**Board labels.** When the receiver provides a session identifier, open **Label boards on this map**. Select a trusted peer, check the map identity against your enrollment record, then enter the four hexadecimal characters on that board and choose **Apply**. The label is your own note. Matching characters alone cannot verify ownership. The roster and distance selectors show it alongside the shortened identity. Individual current markers show it where space permits. Each label stays in this tab for the current receiver session and follows the full peer identity across list changes. Use **Clear** to remove one. Hiding the map, losing the feed or restarting the receiver removes all labels. Removing one peer clears its label.

The browser does not write locations to storage or request external tiles. Hidden tabs, leaving GPS, disconnecting USB and hiding the map clear displayed data. A visible map aims for one snapshot per second, including while the virtual radio is active. Slow or failed requests can delay the next poll. A virtual radio has no local fix.

With focus on a reporting peer, use **Home** or **End** to reach the first or last available source and **↑** or **↓** to move between sources. **Enter** follows the focused source. During a brief gap, Studio removes its coordinates immediately and can resume following on the next snapshot if the previous fix would still be fresh. Use **Fit all** to cancel following.

**GPS distance.** Choose a **Reference** and a different **Target** below the map. You can select trusted peers while waiting for their first reports or include a USB board after revealing its location. Both fixes must be less than five seconds old at the same time. Battery senders on different schedules may never overlap. A last-known marker cannot supply a distance.

Studio uses a great-circle calculation on a sphere of mean Earth radius. The result estimates horizontal separation, ignores altitude and GPS error, and says nothing about radio range. Each fix has its own age. The distance clears when either fix expires or disappears and returns when both are current. Choices follow peer identities or the USB serial through roster changes. A removed peer clears its selection. Disconnecting or replacing the USB board closes the map. Hiding the map clears the choices. Studio does not store, log or send the distance.

The roster accepts 64 approved identities. Chrome displayed 64 synthetic positions from prepared signed reports in an offline software test. Simultaneous delivery from 64 active radios remains theoretical and unverified. Peer names identify sharing hosts or temporary board sessions. They do not prove a unique physical board. Studio does not discover other nodes' locations or read Sideband telemetry. The optional `--request-path` host sender option asks Reticulum for a path to the pinned recipient. Multi-hop delivery requires a separate relay. Use separate USB interfaces for concurrent browser GPS and a Reticulum host.

### Automatic GPS reports on battery power · pilot

This requires the separate **Heltec V4 PA R2 battery sharing firmware**, a powered GNSS receiver and a dedicated receiving host. The earlier GPS pilot and stock firmware cannot send these reports. See the [setup for multiple battery senders](gps_share.md#battery-powered-senders).

1. Each standalone sender and fixed relay emits packets without Reticulum interface access codes (IFAC). Use a compatible dedicated interface at each receiving hop, including the final receiver. Preserve your existing private network settings. Configure a matching radio profile and bring the sending radio Online in normal mode. Use a nominal rate of at least 2,500 bit/s. In **Advanced → GPS → Battery sharing** check its status and prepare a timed session for the receiver's public key.
2. Copy the receiver option from each board into the same receiver command. Start the receiver and map server. Confirm the destination before starting each sender. Keep battery power uninterrupted when removing USB.
3. On **Network map** match each marker to the map identity from preparation. A current marker proves reception. A send counter alone cannot. Fixes expire within five seconds, so the default 30-second reporting interval leaves gaps.
4. Press and release the board's user button or select **Stop sharing** to end reports early. Closing Studio leaves detached senders running until stopped or timed out. A reset erases the session. Return the radio to standby separately if needed.

**Last sharing session** reads a snapshot on demand from a private sender diagnostics build. Reading never starts, stops or changes sharing. Studio never polls for diagnostics. Read again to refresh the snapshot. Preparing, starting, stopping or clearing a sender session clears the displayed snapshot even if the board fails to answer.

**This preparation** means the session tag matched the last preparation Studio confirmed on this board in this page. That reference stays in page memory through a reconnect to the same verified board. **Earlier or unknown session** means Studio could not match the tag. A failed replacement can leave an earlier record on the board. **None since boot** means the board holds no accepted preparation, and Studio cannot tell why. **Unreadable** means the matching reply contained inconsistent values. Released firmware does not answer, so **Unanswered** leaves the other tools available.

Counts cover fresh GPS epochs, encoded reports, modem waits, drops before handoff, handoffs and local modem completions and failures. They do not show reception, range or reset causes. Studio clears the result on disconnect or a board change and keeps it out of the console, logs and storage.

When a peer is waiting for a fix, press Tab from the map to focus the list. Use Home and End to scroll through waiting peers. Tab to a peer with a current fix and press Enter to follow it.

Bundled Natural Earth outlines give world context. At high zoom a latitude and longitude grid replaces the coarse land boundaries. Use **Map layers and connection help** to load a local GeoJSON FeatureCollection of LineString or MultiLineString features for detailed street and trail context. Use longitude then latitude, up to 5 MiB and 100,000 vertices. The latest file selection takes precedence. If it fails, the previous loaded layer remains visible.

**Fit all** frames the visible positions. When there are none, it frames your local layer. You can pan and zoom the layer while waiting for GPS. The first marker brings the view back to positions. Once all markers disappear, the view returns to the layer. Hiding the map clears the layer. The viewer is for testing only.

## Before making changes

- Use **Advanced → EEPROM & Console → Read**, then **Backup .bin**. Protect that file, save its displayed SHA-256 separately and record which board it belongs to. Enter that digest in the USB restore form to check the whole file before writing. A hardware backup contains 200 bytes. It excludes the separate WiFi configuration, firmware image, stored firmware hash and Bluetooth bonds on the tested ESP32-S3.
- New simulator files begin with `RNDEMO1` and a newline. Studio rejects them on USB. Old raw simulator files may be indistinguishable from hardware files. Never move a simulated identity to a board.
- Restore requires a wiped identity and a compatible backup. Studio checks the identity header checksum, writes changed bytes, reads them back before locking, and checks again after restart. This does **not** authenticate a signature or validate every saved setting. Use the original board’s own trusted backup. Keep USB power connected through any restart.
- Use **Radio** to apply live settings. Inspect readback before saving startup settings. Use the correct antenna and only transmit within the conditions permitted for your equipment and location. A successful settings readback does not establish actual radiated power or communication range.
- **Wireless** configures Bluetooth and WiFi through USB. Test association and traffic with a separate client. **Off** retains credentials. **Forget WiFi network** first checks mode Off, then clears and verifies the network name, password, static address and mask. It preserves the AP channel. Basic network join uses DHCP. Set a static address in Advanced.
- Bluetooth **ON** and **OFF** show the saved startup setting. A PIN means the board requested pairing. Verify the connection on the client. Reconnect after the first pairing disconnect on firmware 1.86. Studio estimates the pairing window from the request and PIN events it sees. Wait for that window to end before removing bonds.
- The Reticulum configuration needs the actual serial port or network endpoint. Disconnect Studio before starting another client on the same port. For desktop Reticulum 1.6.2 BLE, pair first, then enter the displayed name (`RNode XXXX`, four hexadecimal digits) or Bluetooth MAC address in six colon-separated pairs. Use the MAC if two names match. Phone clients may require different settings. Studio cannot check host bonds.

Check the full serial in the browser tab title or USB badge tooltip and compare it with the confirmation dialog before acting. Studio displays it once the board, lock and header checksum checks pass. That serial comes from the device identity and can be duplicated by restoring the same backup on another board. If two serials match, connect one board at a time.

Radio fields can contain unsent edits. Check the reported values after applying them and check the startup setting separately. Reticulum previews hide the IFAC passphrase. **Copy** and **Download** include it in plain text. Check the target and export options again after switching devices.

### Export a radio profile for Messenger or the mailbox operator

**Reticulum Config** in Basic and **RNS Config** in Advanced export a single interface block by default. Linux Messenger's Direct build and the private mailbox operator need a complete, restricted file instead:

1. Set **Export for** to **Messenger Direct USB (complete file)**.
2. Choose **USB (Linux/Mac)** or **USB (Windows)** as the host connection and type this RNode's port on the computer that will use the file: a path such as `/dev/serial/by-id/usb-…` on Linux, or `COM5` on Windows. Linux Messenger needs a Linux path. The operator accepts a `COM` port on Windows.
3. Correct what the preview lists. Copy and Download stay off until nothing is left. Studio's default of 17 dBm is refused: set **TX power** to 13 or 14 dBm in Advanced → **Radio & TNC**. Studio never lowers the power or drops an IFAC setting for you.
4. **Download** `radio.config`. For the operator, replace the `radio.config` in the profile that `create` made. For Linux Messenger, save it as `reticulum/config` in its profile.

A complete file looks like this. Studio adds comment lines, and the airtime limits when it knows them:

```ini
[reticulum]
share_instance = no
enable_transport = no

[interfaces]
[[RNode LoRa Interface]]
  type = RNodeInterface
  enabled = yes
  port = COM5
  frequency = 915000000
  bandwidth = 125000
  txpower = 14
  spreadingfactor = 8
  codingrate = 5
```

`frequency`, `bandwidth`, `spreadingfactor` and `codingrate` must be the same on every radio that should hear this one. `port` and `txpower` belong to this radio. The band and power that are legal where you are remain your responsibility.

The file holds radio settings only. The operator's `recipients` list and identity stay in its own profile. Exporting does not change the connected board. The Android app does not import this file: enter the same four values there. Disconnect Studio before another program opens the port.

The separate Transport host has its own optional, reviewed export in Advanced → **RNS Config** → **Transport host export**. It writes `interface.config` with Transport on. The profile above is unchanged by it. See [Export a Transport host radio configuration](docs/transport-host-export.md).

The same tab has **Imported Transport snapshot**. It shows one status record that you copy from a Transport host, read-only and as an imported snapshot whose live freshness is unverified. It sends nothing to a board. See [View an imported Transport host status record](docs/transport-status.md).

To set up that host with a phone and two radios from an extracted snapshot and the separate Transport network kit, follow the [Network kit quick start](docs/network-kit-quickstart.md). It starts at the two ZIP files and covers the kit's Python setup, this export, one text each way, the status record and the stop. In a source checkout that page is `docs/network-kit-quickstart.md` at the repository root, not under `studio/`. Its one-page version, for the person who receives a handoff folder with both kits and the wheel files, is the [handoff card](docs/network-kit-handoff.md): `docs/network-kit-handoff.md` in a source checkout, and at the same path in the archive.

For the demonstrated operating limits and the next physical qualification steps, see the [Network kit field guide](docs/network-kit-field.md). In a source checkout it is `docs/network-kit-field.md` at the repository root; the archive carries it at that same path.

In Advanced, use the arrow keys to move between tabs, then press Enter or Space to open one. On narrow screens the tab names are shortened. Selecting another section returns you to its start.

### Troubleshooting Bluetooth

If short replies work but longer ones are incomplete, check the client's negotiated Bluetooth ATT MTU. On our Android 13 test phone, the default connection delivered only 18 of 200 EEPROM bytes on each of three boards running firmware 1.86. With MTU 512, the test client received all 200 bytes twice per board, with the same SHA-256 as USB. Studio itself talks to the board over USB. It cannot negotiate the Bluetooth MTU for another app.

## Firmware and identity

Opening the firmware panel requests release metadata from [RNode Firmware](https://github.com/markqvist/RNode_Firmware/releases). The local server proxies selected release ZIPs. Studio compares checksums from GitHub or its built-in 1.86 list. Missing checksums require an explicit exception. Leave the exception off for normal use. ZIPs have a 16 MiB input limit. The five required files must have the expected names at the root. A matching digest alone cannot identify the physical radio or oscillator.

Check the model, radio, variant, frequency band and board revision before updating. Read the downgrade warning. The tested upgrade path was a reinstall of 1.86 on one Heltec V4. A serial reconnect retry was needed during bench testing. nRF52840 serial DFU entry is a request only. The app does not upload nRF52840 or AVR firmware to physical boards.

Provisioning is for a blank identity. Use a unique serial. Studio keeps a non-exportable private signing key in IndexedDB for this browser profile and origin. Clearing site data, using private browsing, or changing the profile, host or port may make it unavailable. **Copy rnodeconf trust command** reveals the public key and enables the DER download after reload. Compare the key with your saved record before deciding to trust it. A public DER file cannot restore a lost private key.

## Privacy and diagnostics

USB logging is off by default. To opt in, use `python -I serve.py --log-dir ./logs` and reload Studio. Diagnostic JSONL can include serial numbers, radio parameters, timings and events. Treat logs and exported backups as private. The live console redacts WiFi network fields and pairing PINs. Packet bytes, EEPROM and signature frames may still appear in the live console. The server suppresses those payloads in new persistent logs. Old logs are unchanged.

Group records by `session` to follow each USB connection, including frames received before the serial number was known. One tab can open several sessions. A normal disconnect records an end event. Closing Chrome abruptly or losing the server can leave gaps. USB logging cannot capture traffic exchanged exclusively between the device and a Bluetooth or TCP client. Collect the client log separately for those tests.

## Reproduce the tests

Use Python 3.11 and installed desktop Google Chrome. The tests launch isolated browser contexts and do not open a physical port.

```sh
python -I -m pip install pytest playwright cryptography pyserial rns==1.6.2
python -I -m pytest tests -q -rs
```

Use `-m "not network"` to omit the live GitHub download. From a repository checkout, `python -IB studio/tests/test_studio_distance.py` checks the GPS distance calculation and control with synthetic fixes in isolated Chrome. For complete coverage, point `STUDIO_ZIP_186` at the [Heltec V4 PA 1.86 release ZIP](https://github.com/markqvist/RNode_Firmware/releases/download/1.86/rnode_firmware_heltec32v4pa.zip). Its SHA-256 is `75ed47d6a4259e9d073cda680b7323eda420659e117ca4ce42c119b2c9513805`. The default path is `~/.config/rnodeconf/update/1.86/rnode_firmware_heltec32v4pa.zip`. Tests using that fixture skip when it is absent. Firmware images and hardware records are excluded from the package.

For a separate two-hop software check, run the following from this directory. It uses temporary Reticulum identities, a loopback TCP relay, synthetic locations and an isolated Chrome session. Allow several minutes for a cold start. Physical radio forwarding requires a separate field test.

~~~sh
python -IB tests/mesh_lab/independent_probe/probe.py gps_share.py --browser --out cold.json
~~~

To include offline receiver preparation, add `--prepare-stamp-seconds 300` to the probe command. The result records receiver startup and preparation separately from sender delivery. Keep the ordinary run for comparison. The [receiver notes](gps_share.md) describe CPU cost, timeouts and the Reticulum version requirement.

See [third-party notices](THIRD_PARTY_NOTICES.md) for the embedded libraries, fonts and loader stubs. Original Studio code is available under the MIT license in LICENSE at the repository or archive root. The separately distributed RNode firmware retains its GPL terms. The messaging clients have their own dependency notices.

## Package a development snapshot

From the root of a source repository checkout, one command puts the Studio files of one commit in a private review archive. Use Python 3.11 with git available.

```sh
python -IB tools/package_studio.py --development HEAD OUTPUT_DIR
```

Name the commit to package: `HEAD` or a commit ID. The recipe reads that commit's files from git and nothing from the folder, so uncommitted edits, profiles, logs and backups are never included. It writes `RNode-Studio-development-COMMIT-private.zip`, where `COMMIT` is the first 12 digits of the commit ID, and a `.sha256` receipt beside it, then prints the SHA-256. One commit always gives the same bytes. An existing archive or receipt is never replaced. Nothing is downloaded, installed or signed.

The archive holds the Studio files listed in the recipe and `LICENSE`, exactly as committed and with no newline conversion. Those are this page, the guides it links, `serve.py`, the helper programs, the tests and the notices. It also holds three shared Network kit guides from outside `studio/`, at their repository paths: `docs/network-kit-quickstart.md`, `docs/network-kit-handoff.md` and `docs/network-kit-field.md`. They are shared with the Transport network kit, so the recipe refuses any of them if it links to a local file. `REVISION.txt`, `PROVENANCE.txt` and `SHA256SUMS.txt` are generated. The recipe refuses a commit that holds a Studio file missing from its list, lacks a listed file, or holds another copy of the recipe. Add a new Studio file to the list in the commit that adds the file. Two links in the Transport guides, to the Transport relay and mailbox operator guides, lead out of the archive to the source repository. Tests that read the Linux client or the Transport relay from a checkout are skipped in the archive.

This is a current-development snapshot. It is not the Alpha 6 bundle or the `06ed8e1` private candidate, which the same program builds only from their own pinned sources, and it carries none of their test results. The Studio version shown in the page does not change, so identify a snapshot by `REVISION.txt` and the **Studio HTML** digest. Building one is not a hardware test, a firmware release or a public release.

## Limits and diagnostics in RC12

In **GPS**, an expired reception check means satellite visibility is unknown. A late USB reply is discarded before a new position request. Position and reception details expire independently.

The RC12 host sender handles a fast reply that reaches Reticulum 1.6.2 before it registers the request. It waits within the existing request deadline and never repeats the fix automatically.

For host-to-host GPS sharing, a missing acknowledgment can leave one fix unconfirmed even when a receiver displayed it. Check `verified_count` and `delivery_unconfirmed` in the [sender error result](gps_share.md) before retrying. The battery pilot sends one-way reports and has no acknowledgment counter.

An unexpected identity change locks writes pending a full device poll. A failed Apply tries to keep the verified radio in standby and reports uncertain state when readback fails. Check settings and startup state before bringing the radio online. Firmware variants without working byte counters may return zero. Treat all-zero counts as unknown.

With diagnostic logging enabled the page queues up to 2,048 events in memory. A batch is bounded to 48 KiB. Failed uploads are retried twice while the tab stays open. The server recognizes the last 4,096 batch identifiers during its lifetime. A persistent status line identifies pending retries and dropped counts. Closing the tab or restarting the server can still cause gaps or duplicates. Keep independent logs for critical tests. Server limits are 32 concurrent connections, 64 MiB per day and 256 MiB total for Studio JSONL logs. Archive logs locally before the limit is reached. No automatic deletion occurs.
