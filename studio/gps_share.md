# RNode Studio GPS sharing

`gps_share.py` delivers validated Studio GPS v1 fixes to a pinned Reticulum peer. By default it transfers one fix in memory and exits. An optional receiver can publish recent fixes from several approved senders to Studio’s local map. Terminal output contains status only. No sender beacon starts automatically.

Use Python 3.11 and Reticulum 1.6.2 for the tested setup. The browser app runs independently of this optional helper.

```sh
python -I -m pip install rns==1.6.2
python -I gps_share.py --help
```

## Read a connected RNode on Windows

**Match the board before disconnecting a cable.** In Advanced → Overview, choose **Identify firmware & board**. With the matching 3c2ec00 application and target, Studio reads the four-character RNode name on USB and checks the serial in the same reply. Compare that name with the OLED. Studio also shows the full USB serial in the result and browser tab. The short name can repeat across devices. Use **Blink** to confirm the physical board when in doubt or if the name is unavailable. Use the eight-digit USB serial for the reader. No Bluetooth session or location read is required.

Keep `gps_read.py` and `gps_share.py` in the same folder. Install pySerial in the Python environment that runs them. Note the COM port in Chrome's device chooser or Windows Device Manager. Studio cannot read its Windows port name. Connect and check the eight hexadecimal digits of the serial in the browser tab title or the USB badge tooltip. The four-character Bluetooth name is a separate identifier. Disconnect Studio and close other clients holding that port. Leave the cable connected. Replace the example port and serial with the actual pair, omitting the colons from the serial.

```powershell
python -I -m pip install pyserial==3.5
python -I gps_read.py --port COM11 --serial 00000004 --wait-seconds 120
```

This reads one fix and exits. The status command needs no Reticulum installation. It opens only the selected USB COM port at 115200 baud. It requires Windows to report the USB vendor ID, product ID and adapter serial. The adapter serial identifies the USB connection. The separate `--serial` value must match the RNode serial in EEPROM. Before requesting GPS the reader checks detection, platform `80`, board ID `3F`, firmware version `1.86`, a locked 200-byte EEPROM, product/model `C3/C8`, a valid revision and the legacy header checksum. The `serial_verified` field describes this match. An EEPROM clone can pass it. The checksum cannot authenticate hardware or prove R2 wiring. The board must run a build with the Studio GPS v1 extension enabled. The firmware version alone cannot establish support. This tool issues only queries. Opening a serial port can still reset some boards.

The optional `--wait-seconds` accepts whole seconds from 0 to 300. Omit it or use zero for one immediate request. Some boards need time to receive satellite data after switching USB clients. The example keeps the same connection open and polls about once a second for up to two minutes from the first GPS request. It retries only while GPS is enabled and is awaiting valid NMEA data or a fix. Before each retry it checks the USB connection and reads the RNode serial again. A reset, pairing event, changed identity, malformed reply, stale reported position or communication failure ends the run. Only the final reading's age counts toward the five-second freshness limit.

To also verify local encrypted delivery, install Reticulum as described above and run the following command. It takes a new reading, closes USB and sends the 32 bytes to `gps_share.py loopback` through a binary subprocess pipe. This command cannot select a radio or a remote peer.

```powershell
python -I gps_read.py --port COM11 --serial 00000004 --wait-seconds 120 --loopback
```

Check for exit code zero and `ok` equal to true. The JSON includes the fix quality, satellite count when available, device age and elapsed time in milliseconds. The reader never prints the GPS payload, coordinates, EEPROM content, USB identifier or serial. Only loopback success sets both `authenticated` and `ack_verified` to true. Status mode performs no delivery.

A failure returns a nonzero exit code and a short error code. For `identity`, `usb_port`, `usb_id` or `usb_changed`, verify the USB cable, board and port selection. For `reset` or `pairing`, let the board finish booting or pairing. For `timeout`, check that the device supports GPS and is responding. For `no_fix` or `stale`, wait for a fresh satellite fix and retry. The reader also rejects malformed frames, replies out of sequence and a total age of five seconds or more, including time through the end of loopback verification.

## Local test

Run `python -I gps_share.py loopback` with exactly 32 binary bytes on standard input and then close the input stream. Supply only the decoded reply payload. Exclude the KISS command, delimiters, escaping and trailing newline. On Windows use a binary pipe from Python to avoid shell text conversion. This complete example uses synthetic test data.

```python
import json
import subprocess
import sys

sample = bytes.fromhex(
    "475053 01 7f 09 01 00 00000019 0a0dc0db bfc01234 fffffc18 0064 6553f100 000a"
)
run = subprocess.run(
    [sys.executable, "-I", "gps_share.py", "loopback"],
    input=sample, capture_output=True, timeout=30,
)
print(json.loads(run.stdout))
run.check_returncode()
```

Success returns exit code zero and one JSON line with `ok`, `authenticated` and `ack_verified` all true, `bytes` equal to 32, `mode` equal to `loopback`, and `elapsed_ms`. Only an exact acknowledgment passes. A rejected sample or failed transfer returns a nonzero exit code. Treat missing or malformed output as a failure.

Loopback uses two processes, fresh identities, separate temporary configuration directories and one IPv4 TCP connection to 127.0.0.1 on an OS-assigned port. It does not load the normal Reticulum configuration, join the system instance, attach a radio or announce a location. It proves authenticated local delivery. It cannot establish LoRa range or remote reception.

## Send to a specific peer

Use this mode only when the recipient has agreed to receive this location. Both hosts must use the same protocol and have synchronized clocks. Run a receiver before the sender. The default mode assumes direct reachability and makes no explicit route request. These commands select a single enabled `RNodeInterface`, `TCPClientInterface` or `TCPServerInterface` by its exact section name under `[interfaces]` in an existing Reticulum config. A Studio-generated interface block goes under that heading. Use paired, compatible settings on the two hosts.

Each invocation starts its own standalone RNS instance. It copies only the selected interface into a temporary config, forces full mode, disables interface discovery and sharing, and skips the system instance. The temporary config can contain IFAC credentials. Use a trusted config and a private temporary directory. Close Studio and any other program holding the serial port before using an RNode. Selecting a physical RNode lets Reticulum configure and operate its radio. The source of the 32-byte sample must be independent of any port currently held by Reticulum.

1. Choose a dedicated Reticulum private identity file on each machine. Keep those files private. The expected format is the 64-byte binary private identity produced by RNS. Inspect the public values locally using the following command.

   ```sh
   python -I gps_share.py public --identity local.key
   ```

2. Verify the public values over a trusted channel. Pin the **sender's** 32-hex-digit `identity_hash` on the receiver. Pin the **receiver's** 128-hex-digit `public` key on the sender. The separate `destination` field identifies the derived `rnodestudio.gps.v1` destination. Do not use it in place of either pin.
3. Start the receiver on its own host, substituting the actual file paths, interface name and sender fingerprint.

   ```sh
   python -I gps_share.py receive --allow-network --config config --interface "RNode LoRa Interface" --identity receiver.key --sender SENDER_IDENTITY_HASH
   ```

   Wait for `ready: true` in the receiver's JSON. It allows one identified sender and accepts one valid fix. After the link closes, `accepted_count` reports local acceptance. The receiver always reports `ack_verified: false`. Only the sender can verify receipt of the exact acknowledgment.

4. Start the sender with the recipient's public key. Choose **one** of the following input methods.

### Acquire a fresh fix directly from USB

On Windows, install pySerial and keep both Python files together as described above. In this example, COM11 is the GPS source and the selected Reticulum interface uses a **different** device, for example COM8. A selected TCP interface also works. Verify the receiver's public key before starting. This command can send one real location.

```powershell
python -I gps_share.py send --allow-network --config config --interface "RNode LoRa Interface" --identity sender.key --recipient RECEIVER_PUBLIC_KEY --gps-port COM11 --gps-serial 00000004 --gps-wait-seconds 30
```

Supply both `--gps-port` and `--gps-serial`. The sender rejects a matching transport COM port before starting Reticulum. It opens the GPS source only after the authenticated receiver answers the challenge. On a successful USB read the sender closes that port and sends the validated 32 bytes. It does not read stdin or print the coordinates. Require a zero exit code and `ack_verified` equal to true.

`--gps-wait-seconds` accepts 0–300 whole seconds and defaults to one immediate reading at zero. The link deadline applies to the USB handshake and each later query. A blocking operating system call such as device enumeration can take longer. The sender checks the budget again before continuing and rejects a late result. Allow time for setup, device verification, acquisition and acknowledgment when choosing both peers' `--timeout` values. The five-second age limit starts with the device's reported age and includes the final USB query and transit. If the board needs a cold start, allow it to acquire a fix with the private status command before starting the receiver.

### Supply a fresh fix through a binary pipe

Use `--wait-for-fix` without any USB source options when another program acquires the sample on demand.

```sh
python -I gps_share.py send --allow-network --config config --interface "RNode LoRa Interface" --identity sender.key --recipient RECEIVER_PUBLIC_KEY --wait-for-fix
```

With `--wait-for-fix`, wait for the sender's first JSON line indicating `ready` and `authenticated`. Only then acquire a new sample, write the 32 bytes to the subprocess's stdin and close it. Do not pre-buffer an older fix. The second line must confirm `ack_verified`. Without that option, supply one new fix immediately. Time spent establishing the link then counts against freshness.

All network commands require the full `--allow-network` flag. The optional `--timeout` accepts 1–180 seconds for one fix and defaults to 60. It controls the link exchange or receiver wait. It does not increase the fix lifetime or bound a stalled stdin producer. Apply a separate subprocess timeout.

## Show consenting peers on the local map

Each sender needs an approved Reticulum identity and a fresh GPS fix. A host can send fixes over a Link. A board with the Studio battery sharing firmware can instead send signed reports for a session prepared over USB. Radio reachability alone does not reveal locations. The receiver uses one isolated interface with local forwarding disabled. A separate Reticulum transport node can provide a route. This map uses the Studio protocol and does not ingest Sideband telemetry.

On the receiving PC, choose a **private, empty directory** outside cloud sync and network shares. Use an account-only directory on Windows. Replace the placeholder hashes with the verified sender identity hashes. Start these commands in separate PowerShell windows from the Studio folder.

```powershell
New-Item -ItemType Directory -Force -Path "$env:LOCALAPPDATA\RNodeStudio" | Out-Null
python -I serve.py --map-dir "$env:LOCALAPPDATA\RNodeStudio\map"
```

```powershell
python -I gps_share.py receive --allow-network --config config --interface "RNode LoRa Interface" --identity receiver.key --sender FIRST_SENDER_HASH --sender SECOND_SENDER_HASH --map-dir "$env:LOCALAPPDATA\RNodeStudio\map" --timeout 600
```

Wait for the receiver's ready event. Configure up to 64 distinct sender identities in total across `--sender` and `--beacon-key`. Studio has plotted 64 synthetic positions together in a local test. The number of radios that can keep their positions fresh over the air remains unverified. Open Studio's map in the same local browser session. A shared computer's other users or local programs may be able to access this directory or local server. Keep both private. Avoid screen sharing while positions are visible.

### Battery-powered senders

At a one-minute interval, current markers disappear for most of each minute. To keep a visual reference, enable **Keep last-known peer markers** on the open map. Each amber ring indicates an earlier peer fix or a group containing one. The last-known count is separate from the current count. The five-second acceptance and freshness limits are unchanged. The tab drops earlier positions at 90 seconds from sampling, on lost feed, on a receiver change, or when you close the map. This option never extends the lifetime of receiver files or USB coordinates.

Use one RNode on the receiving PC as the selected Reticulum interface. The receiver and the Studio server must stay running on that PC. The sender requires compatible battery sharing firmware, power, a GPS antenna and radio settings matching the receiving path. The sender can run independently of a phone or PC once armed.

Every interface receiving directly from a **standalone sender or fixed relay** must accept packets without an Interface Access Code (IFAC). This includes the final receiver when a fixed relay delivers to it. A configured network name or passphrase can enable IFAC. Keep existing private network settings intact. Use a separate compatible interface or use the host Link sender on your existing network. A ready receiver alone cannot establish compatibility. The position report remains encrypted to the designated receiver.

1. On the receiving PC, run `python -I gps_share.py public --identity receiver.key` using the dedicated receiver identity. Keep the private file on that PC. Verify the public key through a trusted channel.
2. In Studio, connect the sending board over USB and open **Advanced → GPS → Battery sharing → Check status**. Paste the receiver's 128-digit `public` value into **Receiver public key**, or use [Review receiver record](#review-a-receiver-record). Leave **Next hop** empty for direct delivery. Choose an interval and duration, then select **Prepare session**. Compare the displayed destination with the receiver's `destination` value.
3. Use **Copy receiver option** for each prepared board. Include the complete `--beacon-key` option once per board in one receiver command. The example below has two battery senders. Run the `serve.py` command above with the same private folder. Keep the receiver radio disconnected from Studio while Reticulum owns its port.

   ```powershell
   python -I gps_share.py receive --allow-network --config config --interface "RNode LoRa Interface" --identity receiver.key --beacon-key FIRST_PUBLIC_KEY --beacon-key SECOND_PUBLIC_KEY --map-dir "$env:LOCALAPPDATA\RNodeStudio\map" --timeout 900
   ```

4. Wait for the receiver to report ready. On the sending board use **Advanced → Radio & TNC → Push Live Radio Config** to set the matching profile Online in normal host mode. Use at least 2,500 nominal bit/s. This session does not require saving a TNC profile to EEPROM. Return to **Advanced → GPS → Battery sharing** on the sender. Select **Start sharing**. Verify the board, destination, interval and duration in the confirmation dialog before approving. On the receiving PC, open **Network map** to observe incoming reports. Keep the battery connected when removing USB. Check that the session stays active on the board. A reset clears the session. Preparing a new one changes the public key and requires updating the receiver's pinned key.

   An unstarted session expires ten minutes after **Prepare session**. Studio then turns **Start sharing** off, and checking status does not restart that time. Clear the session and prepare again. While sharing runs, the time left between checks is an estimate. When it runs out, sharing is not confirmed off until a check says so. After the page was in the background, the computer slept or the radio settings changed, check status again before starting. The same applies one minute after a check if Studio did not see the session being prepared.
5. Use **Stop sharing**, the board's stop control or the session timer to end transmission. Closing the map, disconnecting USB or stopping the receiver alone does not stop a running sender. Choose a receiver timeout covering setup and the expected reporting period.

Each report is encrypted to the receiver's SINGLE destination and signed by the board's temporary identity. A one-way report gets no application acknowledgment. The board can count transmissions but cannot establish delivery. A mapped report is evidence of reception. The receiver's final `accepted_count` includes both types of sender. You may mix battery keys and Link sender hashes. The two allowlists are separate and the same identity cannot appear twice.

**Timing.** Keep the receiver PC within 250 ms of UTC. A report needs a matched UTC date and position. The receiver uses the greater of the board's reported age and the time since the GPS fix's whole UTC second plus 250 ms. The time estimate can expire early by up to a further second due to truncation. The five-second limit still applies. At the default 30-second interval markers will disappear between reports. A missing marker does not establish that a radio went offline.

**If USB shows a position but the network map stays empty**, first check that the sender also shows a current UTC time. The GPS panel uses the clock on the device running Studio. A remote receiver may have a different clock. Check time synchronization on the computer actually receiving the reports.

On Windows, open **Settings → Time & language → Date & time** and select **Sync now**. If that PC uses Microsoft's time service, you can measure the remaining offset in PowerShell with `w32tm /stripchart /computer:time.windows.com /samples:3 /dataonly`. This contacts the time server. Use your own trusted time source on a private network. Repeated offset magnitudes above 0.25 seconds warrant another check before sharing. A missed time query leaves the offset unknown. Verify the sender key and route as well. Changing a computer's time zone does not correct its UTC clock.

**Fixed relay pilot (99115dc, 419e1f5 and 3c2ec00).** A separately prepared Heltec V4 PA R2 can forward encrypted reports for one destination without a PC at that hop. Set the same radio profile on every leg. Each sender needs its own session and receiver allowlist entry. Put the relay's 32-digit transport ID into **Next hop** on each sender. Verify the receiver's destination hash independently. The pilot forwards a configured route only. It does not discover paths, relay Links or expose a list of nearby nodes. The relay does not decrypt or authenticate the sender. Verify receipt at the destination.

1. On the receiving PC, run `gps_share.py public --identity FILE`. Copy the 32-digit **destination** value for the relay. Each sender uses the 128-digit **public** key from the same identity.
2. On the relay board, open **Advanced → GPS → Fixed relay → Check status** over USB. Clear an existing Battery sharing session first. Paste the destination, or use [Review receiver record](#review-a-receiver-record). Leave **Onward transport ID** blank for delivery to the receiver. If chaining relays, prepare the last one first and use its transport ID on the preceding relay.
3. Select 60–3,600 seconds and 1–120 transmission attempts, then **Prepare relay**. Copy the new transport ID into **Next hop** on each sender. Repeating preparation changes the ID. Prepare each sender separately and pass its own `--beacon-key` option to the receiver. Allow time for setup. Unstarted preparations expire after ten minutes. Studio counts from **Prepare relay** and then turns **Start relay** off. Checking status does not restart that time. Clear the relay and prepare again, which also changes the transport ID.
4. With the receiver listening, use the same online profile in normal mode on all boards. Select **Start relay** and verify the USB serial, destination, transport IDs, timer and limit before confirming. Then start each sender. The relay forwards eligible packets for that route without verifying their sender. An attempt can consume the budget even if transmission fails.
5. Use **Check status** to refresh the last reported time, TX and drop counts, including after reconnecting. Between checks Studio shows the age of the last reply and an estimate of the time left. When the estimate runs out, the relay is not confirmed off until a check says so. After the page was in the background, the computer slept or the radio settings changed, check again before **Start relay**. The same applies one minute after a check if Studio did not see the relay being prepared. Studio never checks by itself, and **Stop relay** stays available. If a matching USB reply stalls partway through, Studio can issue one read-only Detect request to finish the exchange. It never repeats the session command. A missing or incomplete reply leaves the outcome unknown. Check the board or use **Stop relay**. Confirm that forwarding is off before changing roles.

The relay requires explicit preparation and activation over USB. Identifying its build in Studio does not activate it. The relay's button, timer and local send limit can end forwarding. A detached board stays independent of the browser. Stop the radio separately to return to standby. Stagger reports from different senders to reduce collisions. If the interval exceeds the five-second freshness window, positions disappear between reports. The map may group nearby peers into one marker. Select each peer in the list to distinguish them.

**Routing.** A configured next hop must already have a usable path to the receiver. Where a route must be learned, the receiver operator may add `--announce-beacons` to request **one public destination announcement** at startup. This exposes the receiving destination and public identity on the selected network. It contains no GPS fix. It does not enable forwarding. Have the transport peer listening first. `beacon_announce_requested: true` means Reticulum was asked to announce. It can queue the announcement while generating a stamp. The optional `--prepare-stamp-seconds` step below can do this work before connecting. Neither readiness nor the announcement establishes that any relay has learned the route. Omit the flag for the default behavior.

### Review a receiver record

This optional step fills **Receiver public key** and **Receiver destination hash** from one record. Typing the values by hand still works.

1. On the receiving PC, run `python -I gps_share.py public --identity receiver.key`. Copy the whole line it prints. Never copy the identity file or a Reticulum configuration.
2. In Studio, connect the board over USB and open **Advanced → GPS**. Choose **Check status** under **Battery sharing** or **Fixed relay**. Only a form you checked can be filled, and only while neither has a prepared, active or unconfirmed session.
3. Open **Review receiver record**, paste the line and choose **Review record**. Studio checks the format and that the identity hash and destination belong to the public key.
4. Compare the identity hash and destination with the operator of the intended receiver over a channel you already trust. A matching record is consistent. It does not show who supplied it.
5. Read what each field will change to. A value you typed earlier is shown as **Replaces**. Then choose **Apply to fields** or **Cancel**.

Apply only fills the fields. It sends nothing over USB or radio, and you still prepare and start each session yourself. Studio does not store the record. Changing the record or a field, closing the panel, or changing or resetting the board ends the review.

### Host senders

On each consenting sender, use its own identity and the receiving peer's public key. The command below opts into **up to 30 real location reports**. It waits three seconds after each verified acknowledgment before challenging the same peer again.

```powershell
python -I gps_share.py send --allow-network --config config --interface "RNode LoRa Interface" --identity sender.key --recipient RECEIVER_PUBLIC_KEY --gps-port COM11 --gps-serial 00000004 --gps-wait-seconds 10 --count 30 --interval-seconds 3 --timeout 180
```

On Reticulum 1.6.2 the sender waits for its single outstanding request to finish registering before matching an early response. This wait uses the existing request budget. The helper still checks the exact response and never resends a fix automatically. A timeout can occur even after a successful receiver write. This behavior applies only to the host Link sender. Battery reports are one-way.

Repeated sharing requires dedicated USB input and explicit `--count` (2–86,400) and `--interval-seconds` (1–300). The GPS port stays open. The interface carrying Reticulum must use a separate port. Choose a cadence appropriate to the link's permitted airtime. The helper checks the adapter, identity and advancing NMEA counter and acquires a new sample for each challenge. Failed authentication, stopped input, missed acknowledgment, a repeated sentence counter or a stale fix ends the run. There is no replay of a cached fix. `verified_count` counts fixes with verified acknowledgments, including any verified before a later error. Map sessions and repeated sends support a total `--timeout` of 1–86,400 seconds. The receiver runs for the chosen duration, even if senders stop. Ctrl+C stops either command.

**Keeping markers visible.** Studio expires fixes at five seconds and polls roughly once per second. An update every five seconds can leave a visible gap. In a short four-peer lab on one PC, the separate cadence check with one simulated sender showed gaps up to about a second at five-second spacing, a brief gap at four seconds and no gaps at three seconds. These are controlled arrival intervals. The sender's `--interval-seconds` starts **after** each acknowledgment. GPS acquisition, the next challenge, radio transit and polling add more time. Where airtime allows, start with a short interval and measure the actual arrivals. Expect gaps on slower links. An expired peer stays in the roster without coordinates.

**Fit all** adjusts the view as positions appear and expire. Pan or zoom for a fixed view, or select a row to follow that sender. The map is for locating peers. Its latitude and longitude grid stretches east–west distances away from the equator.

On disk, `roster.json` lists the allowed identities. After validating a fix the receiver atomically replaces `<identity-hash>.json` with the latest coordinates and millisecond timestamps. A fresh random session identifier ties the roster and positions to the receiver's ownership marker. The server excludes it from browser responses and checks the roster again after reading the positions. The server also reads older rosters with untagged positions. Studio rejects positions aged five seconds or more. The receiver removes expired files on its next sweep and removes session files on orderly shutdown. Closing the map view does not stop the sender, receiver or local server.

### After a forced stop

A crash or forced stop can leave private files on disk after their markers disappear from the map. A new receiver refuses a nonempty directory. On a trusted local disk, use this offline command only for a dedicated Studio map directory you intend to clear.

```powershell
python -I gps_share.py recover-map --map-dir "$env:LOCALAPPDATA\RNodeStudio\map"
```

This command opens no interfaces. It requires exclusive access to the receiver's operating system lock, a recognized `.gps-session` marker, and a directory containing only files from that session. It checks all entries before removing the roster, location records, any matching interrupted write and finally the marker. On success it reports `"ok":true`. Start a new receiver separately.

A live receiver, an older empty marker, a missing or invalid manifest, an unrelated file, a link or a different session identifier causes `map_directory`. Leave a running receiver alone. For an unrecognized folder inspect its contents manually or use a different empty private directory. Keep other writers out of this directory. A filesystem error during cleanup can leave a partially cleared directory and report `map_io`. Close readers and retry recovery. The command only handles the selected map folder. It does not search temporary Reticulum storage or erase backups.

### Request a path through a separate relay

For an opted-in sender on a routed network, add `--request-path` to the live USB send command above or use it with `--wait-for-fix`. Sending a preloaded frame in this mode is refused. Path discovery can expose the destination hash and network timing. Studio asks for the pinned destination only. If there is no route yet, the sender may request one up to nine times in one invocation. In Reticulum 1.6.2 requests are at least 21 seconds apart. Route lookup stops at the earlier of 180 seconds and the original command deadline. It stops immediately on a known path or a disconnected interface. Every request uses network airtime. No additional location, link attempt or challenge is sent by this retry logic. It does not enumerate nodes, advertise your location or turn the local RNode into a relay. Authentication and a fresh challenge still precede acquisition. A `no_path` error means no usable path was learned before the deadline. Check that the receiving host is ready and that a separately configured Reticulum transport node can reach it. Discovery may take longer than the default timeout.

The receiver reports `ready_scope` as `local_interface`. This means the selected interface is online and the handler is registered. A remote node can still be waiting for a path. On a fresh receiver Reticulum may take minutes to prepare its first announcement. Waiting alone before the first send cannot guarantee a route. For routed sessions use `--timeout 180` on the single-fix sender and allow enough receiver lifetime for startup, connection and transfer. Slower starts can still time out. The routed sender with `--wait-for-fix` includes `path_requests` and `hops` in its authenticated ready event. These are local request calls and a routing-table estimate. Acknowledgment is a separate check.

The verified software topology uses a separate transport-enabled Reticulum host with a sender-facing interface in `gateway` mode and the receiver-facing interface in `full` mode. A relay with both legs in `full` mode did not find the route in that setup. Keep default announce settings consistent across hosts. The helper copies the selected interface, including any per-interface cost overrides. Global `[stamps]` settings are not copied. A mixed-settings development run failed. The two-interface host topology and the single-channel fixed relay are separate configurations. A successful bench transfer does not establish range.

### Prepare a receiver before routed use

For a new receiver using Reticulum 1.6.2, add `--prepare-stamp-seconds 300` to the `receive` command. This option is available for either a single sender or the multi-sender map. For example, on the receiving PC with the chosen interface and a verified sender hash, run

```powershell
python -I gps_share.py receive --allow-network --config config --interface "RNode LoRa Interface" --identity receiver.key --sender SENDER_IDENTITY_HASH --prepare-stamp-seconds 300 --timeout 180
```

Preparation is optional. Without the flag, the receiver starts normally and Reticulum may need to compute its first destination stamp while a remote path request is pending. With the flag, a separate offline process uses up to one CPU core to prepare the default 25-bit destination stamp. Only public identity bytes enter that process. It opens no interface, requests no routes and emits no announcement. The parent verifies the result before starting its usual network session. The session stores a temporary stamp, and the receiver checks that Reticulum loaded it. Closing the session removes its temporary storage during normal cleanup. Each new invocation starts fresh.

The preparation budget is 1–1,800 whole seconds, separate from the receiver's `--timeout`. A 300-second limit can expire even on a working machine. On a busy PC, try `--prepare-stamp-seconds 900` if you can spare the extra CPU time. The worker exits as soon as it finds a valid stamp. Search time varies with load and chance. A larger limit allows a longer search and cannot guarantee success. A slow process launch or cleanup can extend wall time. `stamp_timeout` means the preparation deadline elapsed. `stamp_prepare` means the build, worker, stamp or temporary storage check failed. No automatic fallback lowers the cost or sends anything on behalf of the worker.

If you supply `--map-dir`, the receiver checks for an available folder before preparation, then checks again when it opens the session. The folder may be new if its parent already exists. A used folder returns `map_directory`. Choose another private, empty folder if the contents belong to a different session.

Press Ctrl+C once to stop preparation or a running receiver. On an orderly interrupt the helper reports `stopped`, exits with code 1 and cleans up its own session files. During preparation, the worker also exits if it loses its parent process. Forcibly terminating a receiver **after** it has opened files can still prevent cleanup.

Wait for the receiver's first JSON line before starting the sender. On success it includes `ready: true`, `ready_scope: "local_interface"`, `stamp_prepared: true` and `preparation_ms`. Preparation time covers the offline computation and initial verification. An outer supervisor must allow that budget plus normal interface startup time. The sender's deadline is unchanged. A prepared stamp establishes local readiness only. Verify route discovery, delivery and marker expiry separately.

### Windows map files

A reader can briefly prevent atomic replacement or deletion. A permission error during a read gets up to four retries with at most 3 ms of planned pauses. Continued denial omits the record. The receiver retries a contested replacement up to 37 times. Short groups of retries yield execution to readers. Planned pauses total at most 60 ms, subject to fix expiry. Scheduling and filesystem delays can increase elapsed time. Before acknowledging a fix the receiver rechecks both clocks and the session deadline. If an existing record stays busy, the receiver withholds acknowledgment for that sample. The sender may time out. A later fresh sample can still succeed. Expiry is retried on the next sweep. A subsequent lock failure after two seconds or a permanent I/O failure can end the session with `map_io`. The server filters expired records independently. If cleanup fails, close readers and inspect the private directory before reuse.

## Field checklist

One battery sender and one receiving PC. The steps above explain each command. Write down what you see, including blanks.

1. **Identify the boards.** Connect one board at a time. In **Overview** choose **Identify firmware & board** and compare the name with its screen. Use **Blink** if in doubt. A [private firmware candidate](docs/candidate-firmware.md) shows as **Unrecognized build** without a name. Note the USB serial of the sender and of the receiving radio. Then disconnect the receiving radio from Studio.
2. **Enroll the peer.** Get the receiver's `public` and `destination` values from the receiving PC. The sender's own key comes from step 4. Only peers named in the receiver command can appear on the map.
3. **Check for a fix.** On the sender open **Advanced → GPS → Start reading**. Go on when it says **Position fix** and shows a UTC time. If it does not, record "no fix". Satellites in view are not a fix. You can still prepare, but no location is sent until the board has a current fix with UTC.
4. **Prepare.** Set the matching radio profile Online. Under **Battery sharing** choose **Check status**, enter the receiver key, interval (3 to 300 seconds) and duration (1 to 60 minutes), then **Prepare session**. Compare the destination. Use **Copy receiver option** and start the receiver and map server with it. Wait for `ready`.
5. **Review and start.** You have ten minutes from **Prepare session**. Checking status does not extend that. If Studio asks for a new check after you left the page, choose **Check status**. If the preparation expired, use **Clear session**, prepare again and restart the receiver with the new key. Read the confirmation, then start.
6. **Watch the map.** Open **Network map** on the receiving PC and match the marker to the map identity from step 4. Fixes stay current for five seconds, so gaps between reports are normal. Turn on **Keep last-known peer markers** to keep an amber ring for up to 90 seconds. A ring is an earlier position. A missing marker does not show that a peer is off or out of range. Restarting the receiver clears the rings and turns the option off, so turn it on again.
7. **Stop and verify.** Choose **Stop sharing**, or press and release the board button. Reconnect USB if needed and choose **Check status**. Only a reply showing **Sharing off** confirms it. A countdown that ran out is an estimate. Then stop the receiver normally and record its `accepted_count`.

**Later, with a third radio: relay off, on, off.** Do this only after the direct run works.

1. Place the sender and receiver so they cannot hear each other. Show it first: with **Next hop** empty and sharing active, no marker appears for several intervals. Without this step the relay may not be needed.
2. Prepare the relay, then prepare the sender again with the relay's transport ID as **Next hop**. Restart the receiver with the new sender key.
3. **Off:** start the sender while the relay is prepared but not started. No marker should appear. **On:** start the relay within ten minutes of preparing it. Markers should appear. **Off:** choose **Stop relay** and confirm **Relay off** with **Check status**. New markers should stop. Keep the same preparation throughout, because preparing again changes the transport ID.

A receiver ignores reports addressed to another hop even when it can hear them. The off, on, off pattern therefore shows forwarding, and only the first step shows that the hop was necessary. Two radios in one room prove neither a relay hop nor a mesh. Running 64 live radios and native Linux use have not been qualified.

## Validation and privacy

All multi-byte numbers are big-endian. The payload layout follows `StudioGPS.h`.

| Bytes | Interpretation |
| --- | --- |
| 0–3 | ASCII GPS followed by protocol byte 1 |
| 4 | Flags 0–2 must indicate enabled, recent valid NMEA and a fresh fix. Bit 7 must be clear |
| 5–7 | Satellites 0–99 if bit 6 is set, GGA quality 1–5, zero reserved byte |
| 8–11 | Unsigned fix age in milliseconds, strictly below 5,000 including elapsed delivery time and receiver skew reserve |
| 12–19 | Signed latitude and longitude in units of 10⁻⁷ degrees, within ±90° and ±180° |
| 20–23 | Signed altitude in centimetres if bit 3 is set, absolute value at most 999,999,999 |
| 24–25 | Unsigned HDOP in hundredths if bit 4 is set |
| 26–29 | Unsigned UTC Unix seconds in 2000–2099 if bit 5 is set |
| 30–31 | Unsigned valid NMEA sentence count, which can wrap to zero |

Absent optional fields must be zero. For a host sender, the helper measures elapsed time from the first stdin byte or the start of the final USB query. It checks freshness before release and at the receiver. Keep the host clocks synchronized within **250 ms of each other**. The receiver adds 250 ms to the apparent transfer delay and rejects negative adjusted delays. The estimate can understate true age if the clocks differ by more than that bound or step during transfer. GPS UTC is optional for the host sender. A stale or replayed input already queued before the process reads it cannot be detected reliably from the relative-age field alone. The producer must acquire a fresh sample.

The host sender establishes an encrypted RNS Link to a SINGLE destination, identifies itself, and requires a fresh random challenge response from the pinned recipient before releasing any fix. The receiver restricts both handlers to the pinned sender and binds the challenge to the same link. It returns the exact 32 bytes with a version marker and that challenge inside the encrypted link. The sender compares the whole response. Authentication establishes the identities of the communicating peers. It cannot establish that the sensor's location is truthful.

A battery sender uses an encrypted Reticulum DATA packet with context NONE to the same SINGLE destination. Its decrypted payload is the 16-byte sender identity hash, the 32-byte GPS v1 frame with UTC, then a 64-byte Ed25519 signature. The signed bytes are the five-byte prefix `52 4E 53 47 01`, the 16-byte destination hash, the 16-byte sender hash and the complete frame. The receiver verifies the signature against the explicitly pinned public identity and accepts strictly increasing UTC seconds per sender within the session. Restarting the receiver clears those high-water marks. A still-fresh duplicate can then be accepted again. No location history is used for replay tracking.

The helper never prints coordinates or raw frame hashes. Only explicit `--map-dir` mode writes coordinates. Public identity inspection prints public key material. Network traffic can still reveal timing and endpoints. Normal shutdown removes temporary RNS state. Interrupted runs can leave temporary metadata. A timeout after transmission means delivery is uncertain. Obtain a new fix before retrying.

### Reading a failed send

The final JSON from this version of `gps_share.py send` reports how far the sender got before an error. A challenge or a `ready` event alone does not count as a location attempt.

| Fields in the error result | Meaning |
|---|---|
| Neither field present | The sender never attempted a `/fix` request. |
| `delivery_unconfirmed: true`, `verified_count: N` | The sender verified N acknowledgments. One further fix may have reached the receiver. |
| `delivery_unconfirmed: false`, `verified_count: N` | The sender verified all N attempts. A later step failed, such as acquiring the next fix or closing the connection. |

An acknowledgment confirms receiver acceptance. It cannot establish whether the map displayed the fix. A receiver may publish a fix before withholding its acknowledgment, or the reply may be lost. Treat delivery as unknown if the process exits without a final JSON result. Older helpers omit these fields even after a location attempt.

## Interpreting battery updates

A 60-second reporting interval gives each fix at most five seconds of visibility, less the time already spent acquiring, forwarding and displaying it. A battery peer can therefore be absent from the plot for most of a minute even when every report arrives. Its trusted identity remains in the roster while the feed lists it. A missing marker alone cannot diagnose a failed radio link. Check the receiver's accepted count and the sender and relay counters after the session. Only explicitly configured peers sharing current positions appear on the plot.

## Reproduce the tests

```sh
python -I -m pytest tests/test_gps_read.py tests/test_gps_share.py tests/test_beacon_receiver.py tests/test_delivery_status.py -q -rs
```

The suite uses simulated USB, synthetic frames and loopback only. It checks USB identity, fragmented and escaped KISS packets, resets, pairing, truncation, bounds, absent optional values, freshness during authentication, network consent, rejection of an unapproved sender, exact acknowledgment and temporary cleanup. Reader CLI checks require pySerial. Transport checks require RNS. Physical LoRa delivery requires a separate test with two consenting endpoints.
