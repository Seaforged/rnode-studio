# Network quick start

For one operator at a Windows computer and one person with an Android phone, with two RNodes. It takes you from choosing who owns each radio to a Transport host that forwards between a radio and a program on the computer, one checked text each way, one route lookup, a status reading and a verified stop.

**These are private test builds.** Nothing on this page is a public download. Get each file and its SHA-256 from the person who built it. Send harmless test text only. If you have not exchanged a direct message with these builds yet, do the [field quick start](field-quickstart.md) first.

**Bold** is what a screen says. `This type` is what you type or read in a terminal. Buttons inside a question on the phone can appear in capitals, such as CANCEL.

## What the host is, and what it is not

Three services have similar names. This page uses the first one only. Starting one never starts another.

| Service | What it does | Guide |
|---|---|---|
| **Transport host** | A computer runs Reticulum Transport and forwards announcements, paths, links and packets between its one USB RNode and one program on the same computer | this page, and the [relay guide](../transport-relay/README.md) |
| Fixed relay (firmware) | A board forwards one configured route of GPS reports in one direction, without a computer | [GPS guide](../studio/gps_share.md) |
| LXMF mailbox | An operator keeps messages for listed recipients until they fetch them by hand | [field quick start](field-quickstart.md#5-leave-a-message-for-later) |

None of them is an autonomous mesh. With two radios there is one radio link. The clients report two Reticulum hops because the host is one of them. That is not a second radio hop, and nothing here shows that a relay was needed.

## What you need

- **Two RNodes with antennas,** prepared and marked as sections 1 and 2 below describe.
- **The phone:** Android Private 77. The setup screen begins **Private development build.** Direct 68 has the same direct-message screens, but it has not been run with this host and it lacks **Discovered peers** and **Look up a route**. RNode Messenger alpha 78 has the Private controls in one app and begins **RNode Messenger.** It has not been run with this host.
- **The computer:** Windows, Python 3.9 or later, and this source tree. The host and its test participant have run on Windows only.
- **The pinned Python packages, installed beforehand** as [section 1 of the relay guide](../transport-relay/README.md#1-prerequisites) describes. The launchers never download or install anything.
- **Studio** from the private snapshot `RNode-Studio-phase5-discovery-e35a7ba6387c-private`, in desktop Chrome. Earlier Studio copies lack the imported snapshot, and older ones also lack the Transport host export.
- **A host radio the guard admits.** The host accepts a board only when its stored and running firmware digests match and are one of two it knows: `f312de7d…1d12`, the stock image on the bench's host board, or `9ee98534…a966`, the private candidate, which is [not offered](../studio/docs/candidate-firmware.md). Studio's **Identify firmware & board** shows the digests. A board with any other image is refused at the start and is not changed.
- **Permission to transmit** on the frequency and at the power you choose.

## 1. Give each radio one owner

Only one program may use a radio at a time. Decide this before anything is plugged in, and mark each board.

| Role | Owner while the network runs | Connection |
|---|---|---|
| Phone radio | Messenger on the phone | Bluetooth LE or the board's Wi-Fi |
| Host radio | The Transport host on the computer | USB |
| PC participant | No radio. It is a test program on the same computer | TCP to `127.0.0.1` |
| Studio | Nothing while the host runs. It uses the host radio's USB port only to prepare it, in section 3 | USB, then released |

- The phone connects to its own radio in the usual way. It never connects to the host's TCP listener.
- The listener accepts programs on the host computer only. Other computers cannot connect.
- **A mailbox needs a radio of its own.** With two radios, the Transport host and a mailbox operator cannot run at the same time. Finish this page through section 10 and see the host radio in standby. Only then give that radio to the [mailbox operator](../mailbox-operator/README.md). Stop the operator and check standby again before the host uses the radio once more.

## 2. Prepare the radios

Follow [section 2 of the field quick start](field-quickstart.md#2-prepare-each-radio) for both boards: antenna first, identify each board in Studio, and agree on frequency, bandwidth, spreading factor and coding rate. Those four must be the same on both radios. Transmit power is 13 or 14 dBm, each radio its own.

Pair the phone radio or set up its Wi-Fi as the [board quick start](direct-preview/QUICKSTART-BOARD.md#prepare-each-board) describes. Both boards must be in [standby](direct-preview/QUICKSTART-BOARD.md#standby-or-on) before you go on. The host refuses a radio that is already on, and a board with a prepared Battery sharing or Fixed relay session.

## 3. Write the host's file in Studio, then release the port

Studio writes a file here. It sends nothing to the board, changes no setting and transmits nothing. More in the [export guide](../studio/docs/transport-host-export.md).

1. Turn **Virtual RNode** off, connect the host radio and choose **Connect USB**. Wait until Studio shows its serial.
2. Find the port name the computer gives this board, such as `COM5` in Device Manager. A browser cannot read it, so you type it.
3. Open **Advanced → RNS Config** and expand **Transport host export**.
4. Tick **Export for the separate Transport host role** and type the USB port.
5. Tick **Add a local application listener on 127.0.0.1** and type a free port from 1024 to 65535. This page writes it as `PORT`. Without the listener the PC participant cannot connect.
6. Choose **Review host export**. Studio either shows the review or lists what to change first. It corrects nothing for you. Radio values come from the board's report or from what you typed in **Advanced → Radio & TNC**. A typed value is exported as typed and is not applied to the board. If Studio asks for radio values, type them there and review again. Do not choose **Push Live Radio Config**: it switches the radio on, and the host refuses a radio that is already on.
7. Read the review: the board, the port, all five radio values and the listener. Choose **Download interface.config**. **Copy** gives the same text, for you to paste into a plain-text file named exactly `interface.config`. **Cancel** exports nothing.
8. Choose **Disconnect USB**. Leave the cable in. The host cannot open a port that Studio still holds. Also close Sideband, `rnsd`, serial terminals and anything else on that port.

Studio cannot check that the port name you typed belongs to the board you reviewed. Compare it yourself. The host checks the board again when it starts.

## 4. Create, check and start the host

On Windows, the launcher uses the kit's `venv\Scripts\python.exe` when it exists; otherwise it uses `py -3`. The pinned packages must be installed in the interpreter it selects, as the prerequisites describe. A missing dependency is a refusal before an interface opens.

Run these from the folder that holds `transport-relay`. Replace `C:\Users\you\transport-relay` with a new folder path inside your own user folder. Replace `60` with the number of minutes the host may run, from 1 to 1440. Put a path that contains a space in double quotes.

```bat
transport-relay\relay.bat create C:\Users\you\transport-relay
```

`create` refuses a path that exists. It prints the host's Transport identity, which is public. The folder holds the host's private identity file, so keep it private.

Put the file from section 3 into that folder as `interface.config`, replacing the one `create` made. Then:

```bat
transport-relay\relay.bat check C:\Users\you\transport-relay 60
```

`check` prints what a start would run and ends with `Checked. Nothing was opened or started.` Compare the port and the five radio values with what you agreed.

```bat
transport-relay\relay.bat start C:\Users\you\transport-relay 60
```

`start` shows the same review and says what you are agreeing to. **Read it.** After `yes`, the host switches the radio on with those settings. For the whole session it then transmits by itself, without asking again: it repeats the announcements it hears and forwards path requests, links and packets between the radio and the listener. Announcements are public. It cannot read message contents, stores nothing for later and cannot tell whether anything was delivered.

- Only the word `yes` starts it. Any other answer prints `Nothing was started. No interface was opened.`
- A refusal before the question begins `Refused:`. Nothing was opened.
- After `yes`, the host opens the USB port and checks standby and the firmware image before it sends any setting. If one of those checks fails it sends none, and its last line begins `Not started:`. Above that line, `USB cleanup: not_opened.` means that it could not open the port, usually because another program holds it. `USB cleanup: off_unconfirmed.` means that it left the radio as it found it, which may be on. Look at the board.
- When it runs, its window says `Transport relay running until` and the time. Leave that window open.
- If the USB port is lost, the session ends. The host never reopens or reconfigures a radio by itself. Check the board, then start again yourself.

## 5. Connect the PC participant

The [radio client](../transport-relay/radio-client/README.md) is a test program, not Messenger. It uses Messenger's engine with a disposable identity and one TCP connection to the host. Open a second terminal in the folder that holds `transport-relay` and `messenger`:

```bat
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py create C:\Users\you\radio-client-test
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py run C:\Users\you\radio-client-test PORT 60
```

`run` takes the profile, the listener port from section 3 and the minutes. It answers with one line that begins `{"event": "ready"`. `"connected": true` means that it reached the host's listener. With `false`, the host is not running or the port is wrong. The participant tries again every 5 seconds, and `status` shows `connected` again. It then waits for commands, one per line, and answers each with one line. It sends only what a command asks for.

**Linux Messenger instead.** The Linux builds, Direct 67.2 and Private 69.2, have the same list and route controls under **Peers…**. See [Recently heard addresses and one route request](../linux/README.md#recently-heard-addresses-and-one-route-request). Private's unchanged application code also passed the [genuine local two-client workflow](../linux/README.md#the-workflow-as-tested-between-two-clients), including spawned workers, route refresh, a signed exchange and Stop. That was a loopback test under WSL/Xvfb. Neither Linux build has been run with this radio host or installed on a native Linux system; Direct's genuine-peer flow remains untested.

## 6. Listen, announce and check full addresses

Discovery is a list of addresses whose announcements arrived while listening was on. It is off at every start on both sides, and listening sends nothing. A listed address is not a contact, not nearby and not proof that anyone can receive now. Names in the list are whatever their sender chose.

1. **Phone:** start Messenger as in [section 3 of the field quick start](field-quickstart.md#3-start-the-clients-and-check-addresses): **Start radio**, answer the reconnect question, and wait for **Online**.
2. **Participant:** type `discover on`.
3. **Phone:** tap **Announce**, read **Announce this address?** and tap **Announce**. **Cancel** announces nothing.
4. **Participant:** type `peers`. Compare the listed `address` with the phone's own, which **Copy ID** on its inbox screen gives. If nothing is listed yet, wait and type `peers` again. An address leaves the list ten minutes after it was last heard. Announce again on the phone if that happens.
5. **Phone:** tap **New message**, then **Discovered peers**, then **Listening: off. Tap to turn on**.
6. **Participant:** type `announce`. Its first announcement needs a proof of work and can take minutes.
7. **Phone:** when it says that the list has changed, tap **Refresh list**. A row shows the full address and **Unverified name:** or **No name shown**.
8. **Participant:** type `address`. Compare all 32 characters with the row on the phone.

9. **Phone:** if they match, tap the participant's row. This closes the list and only fills **LXMF delivery address**. It sends nothing, and it asks **Change draft recipient?** first when a draft already has another recipient. You can always type the address instead.

If the addresses do not match in full, stop. Do not go by the name or the first few characters.

## 7. Send one text each way

1. **Participant:** type `send`, the phone's address and a short text, for example `send PEER hello from the bench`. `PEER` stands for the 32-character address. The text may be up to 160 bytes.
2. **Phone:** go back with **‹ Inbox**. The text appears there. Read back the sender's address and the exact words.
3. **Participant:** type `messages`. `"state": "confirmed"` means that the phone's Reticulum proved it received the packet.
4. **Phone:** tap **New message**, which reads **Resume draft** if you left text there. Check the whole address shown under the field, write a reply and tap **Send message**.
5. **Participant:** type `messages` again. The reply is listed with `"state": "received"`. Compare its text and sender.

On the phone, **LXMF acknowledged · inbox unconfirmed** means that the other side's protocol layer answered. Only the person there can say that the text is in their inbox.

**If a text shows as unconfirmed, do not write it again.** The other side may already have it. Look at the other screen first. The participant has no retry and refuses to send the same text to the same address while the first copy is unsettled. The phone's reviewed retry is in the [field quick start](field-quickstart.md#4-send-a-direct-message).

## 8. Recover a route that no longer works

A stored route can outlive what it points to. This happens after the host was stopped and started again, or replaced: both sides still hold the old route. It can also happen after the phone app was stopped and opened again. Do the following once, for the one address you chose.

1. For a host-only restart, leave the phone session and participant running. Normally stop the host as in section 10, step 3, then confirm that **only the host radio** is in standby and its port is released. The phone radio can remain on because Messenger still owns it. Start the same host profile again as in section 4. The participant reconnects by itself; type `status` and wait for `"connected": true` before continuing. A phone that still says **Online** is reporting its own radio link, not the stopped host's availability.
2. Announce again on both sides: `announce` at the participant, **Announce** on the phone.
3. **Phone:** open **New message** with the complete address in the field and tap **Look up a route**. Read **Look up a route?**, which shows the address in full.
   - **Forget stored route and look up** removes the stored route for that address only, then asks the network once.
   - **Look up route** asks once and keeps what is stored.
   - **Cancel** requests nothing.
4. The line under the address first says that it is waiting, with the seconds left of 30. If a route arrives in that time it says **A route to this address is stored. That is not delivery. No message was sent.** If none does, it then says **No route was found. Ask the recipient to announce, then look up again.**
5. **Participant, if its own route is stale:** type `refresh PEER`. The answer's `peer_lookup` has a `status` of `waiting`, `known`, `expired`, `offline` or `blocked`.

A lookup never sends, repeats or re-addresses a message, never announces and never runs by itself. Both sides refuse it while a message to that address is still being handled. `known` and a stored route describe one device's route table. They do not show that the other side is online, reachable or has received anything. After the lookup, send a new text only if you decide to.

A discovered row can remain while the host is stopped: it is a recently heard address, not a live presence indicator. After return, use a fresh checked text and reply to confirm delivery separately from the route result.

## 9. Read the host's status

From another terminal:

```bat
transport-relay\relay.bat status C:\Users\you\transport-relay
```

While the host runs, this prints `Relay: running`, the age of its last sample, the interface states at that sample, the session end, the programs connected, bytes, and counts of cached path and link entries. If the sample is more than ten seconds old it says that the current state is unknown. **This command is the only current assessment.** It compares the sample with the host computer's own clock and lock.

### Optional: view a copy of the record in Studio

Studio can show the same record as an **imported snapshot**. It needs no board and no USB port for this, so the host keeps its radio. Studio does not connect to the host, start it, stop it or change it. More in the [status guide](../studio/docs/transport-status.md).

1. In the host's profile folder, copy the one file named `status`. It has no extension. Copy nothing else from that folder: the other files are the host's identity, configuration and stored routes.
2. In Studio open **Advanced → RNS Config** and expand **Imported Transport snapshot**.
3. Choose **Choose status file** and pick your copy.
4. Studio shows it under **Imported snapshot; live freshness unverified**, or says why it was not imported.
5. Choose **Clear snapshot** when you are done. Closing the page also discards it.

Read the view with these limits in mind:

- **Import time is not freshness.** The record holds no time that a browser can check. The time shown is when Studio loaded the file. A file left behind by a host that was closed abruptly still says "running".
- **A cached route is not a working route.** The counts do not show that any peer is online or reachable, or that anything was delivered or read.
- **It is not a map.** The record holds counts only: no addresses, names or positions. Studio draws no topology from it.
- **It is one sample.** Studio reads the file once and does not refresh. Choosing it again gives the same record with a new import time.

## 10. Stop, then check standby yourself

Stop in this order, and read each last line.

1. **Phone:** go to the inbox with **‹ Inbox**, tap **Stop**, read **Stop messaging?** and tap **Stop**. With unsent text the choices are **Keep draft and stop** and **Discard draft and stop**. Leaving with Home does not end the session.
2. **Participant:** type `stop`. Its last line begins `{"event": "stopped"` and lists the IDs of sent messages that are still unconfirmed.
3. **Host:** from another terminal:

   ```bat
   transport-relay\relay.bat stop C:\Users\you\transport-relay
   ```

   Then read the host's own window. `USB cleanup: off_confirmed.` means that the radio answered that it is off. The last line says why the host stopped and that the listener port `is free again`. A host whose minutes ran out has already stopped by itself: read the same two lines.
4. **After a session that ran, any other cleanup word, such as `off_unconfirmed` or `port_lost`, is a failure.** The radio may still be on. Do not start anything else on it.
5. **Look at both boards.** The **LORA** icon is a plain word in [standby](direct-preview/QUICKSTART-BOARD.md#standby-or-on). A program's last line is that program's own report. Your look at the board is the independent check. If a board stays on with no client, power it off and on and look again. Unplugging USB does not switch off a board with a battery.
6. **Only now** connect Studio again, start the host again or give a radio to another role.

The participant's profile is for one test. Delete it afterwards. The host's profile is the host: keep it private, and back it up only while the host is stopped.

## If you stop halfway

| Where | What was done | What to do |
|---|---|---|
| **Cancel** in Studio's review | Nothing was exported and nothing was sent to the board | Choose **Disconnect USB** before you leave |
| `check` only | Nothing was opened | Nothing |
| Any answer but `yes` at `start` | Nothing was opened | Nothing |
| `start` was refused, or its last line begins `Not started:` | The window names the reason | Read section 4. Check the board for standby before you try again |
| The host is running and you want out | It keeps transmitting until it stops | Do all of section 10, from step 1. Stopping the host alone leaves the phone's radio on |
| The host's session ended by itself | It asked the radio to switch off, as at `stop` | Read its window and check the board as in section 10, steps 3 to 5. Then stop the phone and the participant, or start the host again and do section 8 |
| The host window was closed or its process was ended | The radio may not have been asked to switch off | Treat the radio as on. Check the board, and power it off and on if it is not in standby |
| **Cancel** in a phone question | Nothing was announced, looked up or stopped | Nothing |
| The phone says **This radio session has ended** | Its radio link is gone. Nothing is resent | Check the board, then tap **How to reconnect** |

## What has been shown, and what has not

All radio results come from one private bench: one Galaxy S20, two Heltec V4 boards at 915 MHz and one Windows computer. A result applies to the files named in its record. The records are kept on that bench and are not part of the public source. None is a result for RNode Messenger alpha 78: see [qualification and limits](releases/android-alpha78-qualification.md).

| Record | What passed |
|---|---|
| Studio export and TCP participant | A file downloaded from Studio on a real board, the guarded host and the participant exchanged one signed text each way with the phone, over Bluetooth and over Wi-Fi, and stopped to verified standby |
| Private 77 discovery and route refresh | Listening off at the start, selection of a discovered full address, an exchange, loss of the host, one route refresh on the phone and a fresh exchange. One Wi-Fi run and one Bluetooth run passed. Two earlier runs stopped incomplete because of faults in the test controller |
| Phone app restart | An exchange, an ordinary **Stop** and reopening of the phone app with a manual reconnection, listening off and an empty list afterwards, one route refresh and a fresh exchange. One Bluetooth run and one Wi-Fi run |
| Linux and Studio private builds | Linux Direct 67.2 and Private 69.2 and the Studio snapshot were built and checked. The Studio view read one real status file of a host without a radio |
| Studio snapshot with the real radio host | One signed pair over each phone transport; exact imported host aggregates; historical view after normal host Stop; Clear and verified standby |
| Same-profile host restart | The phone and native participant stayed running, the same host identity returned, one route refresh reported `known`, and a fresh signed pair passed over each phone transport |
| Attended network quickstart flow | Fresh Studio export, reciprocal full-address discovery, a checked pair before and after one same-profile host restart on each phone transport, reviewed route refresh, aggregate status import/Clear and verified shutdown; eight texts total, no duplicate saved message observed |

The attended quickstart flow used the ordinary Python entrypoints with the existing qualified Python 3.11 environment. The batch launcher correctly refused the separate default Python 3.12 environment because its pinned RNS dependency was absent; the prescribed venv installation was not performed in that run. The result qualifies the recorded hardware flow, not a fresh install or an unaided setup.

Not shown by any of this:

- **A person working alone from this page.** The bench runs were attended by the developer and driven by test controllers. This page was checked at a desk against the source and those records. Nobody has yet followed it unaided on hardware.
- A third radio, a relay hop that was needed, another radio route or an autonomous mesh.
- Radio range, long sessions, many programs, a sleeping phone, or recovery from a board restart or a lost USB port during a host session.
- Android Direct 68 or RNode Messenger alpha 78 with this host.
- Linux Messenger with this host, the host on Linux, or a native Debian or RHEL installation.
- Any public release. These files are private builds.

## Still needed before someone else can do this

1. The private files: the Android Private 77 APK, the Studio snapshot and this source tree, each with its SHA-256 from the person who built it.
2. The pinned Python packages on the host computer. The install step needs the package files. Nothing later fetches them.
3. A host radio whose firmware image the guard admits, and a phone radio that Messenger accepts: a Heltec V4 that reports 1.86.
4. An unaided walkthrough of this page on hardware, to find the steps that are still unclear.
