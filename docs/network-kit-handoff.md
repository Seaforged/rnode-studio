# Network kit handoff card

For the person who receives the private network handoff. It says what must be in the handoff, what to check, and the shortest way to one text each way between an Android phone and a Windows computer over two RNodes. Each step is written out in the detailed guide, `docs\network-kit-quickstart.md`, which is in both kits. Section numbers below are that guide's.

**Private test builds.** Not a public download and not a release. Send harmless test text only, and transmit only where you may.

`This type` is typed or read in a Command Prompt: `cmd.exe`, not PowerShell and not as administrator. **Bold** is what a screen says. Words in capitals stand for your own values. Keep every path in double quotes: a path with a space fails without them. You need no source checkout and no git. This card has no links, so that it reads the same wherever it is kept.

## 1. What you received

| In the handoff folder | Holds | Check |
|---|---|---|
| `kits` | `rnode-transport-network-dev-COMMIT.zip`, `RNode-Studio-development-COMMIT-private.zip` and a `.sha256` receipt for each | Run `certutil -hashfile "FILE" SHA256` for each ZIP. Compare the result with its receipt and with the value the sender gives you by a second route, such as a call |
| `wheels` | Six `.whl` files and nothing else: rns 1.6.2, lxmf 0.9.4, pyserial 3.5, cryptography 46.0.4, cffi 2.0.0, pycparser 3.0 | Setup takes only files whose SHA-256 is pinned in the network kit |
| `android`, only if the sender included it | The Android Private 77 APK and its receipt | As for the ZIPs |
| The top folder | A list of every file with its SHA-256, and perhaps this card | Compare the list with what you have |

If one value differs, stop and ask for the file again. Both ZIP names carry the same 12-digit `COMMIT`.

**Without an `android` folder, the phone must already have Android Private 77.** The handoff then cannot prepare a phone that lacks the app. With the folder, installing the APK on a phone that lacks the app is the phone owner's own step, as the sender describes it. Nothing on this card or in the guide installs, updates or removes an app. Never uninstall a Messenger to make room: that deletes its identity and messages.

Nothing else belongs in a handoff: no firmware, profile, identity, Wi-Fi password, signing key, backup or log.

## 2. What must already be there

- **A Windows computer with Python 3.11, 64-bit, from python.org,** with its `py` launcher. `py -3.11 -VV` must answer `Python 3.11.` and `64 bit (AMD64)`. Nothing in the handoff installs Python.
- **Desktop Chrome,** for Studio.
- **The phone with Android Private 77.** Its setup screen begins **Private development build.**
- **Two RNodes with antennas.** The phone's must be a Heltec V4 that reports firmware 1.86. The host admits two firmware images only: see section 4.
- **Permission to transmit** on the frequency and at the power you choose.

**Leave as they are:** the phone's app, its profile and messages, an existing Bluetooth pairing and the boards' firmware. If a step seems to need a reset, a new pairing or a firmware write, stop and ask.

## 3. Two radios, one owner each

| Radio | Owner while the network runs | Connection |
|---|---|---|
| Phone radio | Messenger on the phone | Bluetooth LE or the board's Wi-Fi |
| Host radio | The Transport host on the computer | USB |

The PC participant is a test program with no radio. It reaches the host through the host's local listener on `127.0.0.1`, at your `PORT`. The host has that listener only when its file asks for one: section 5. Studio uses the host radio's USB port only to write the host's file, and must **Disconnect USB** before the host starts.

## 4. Set up once

Extract each ZIP into a new, empty folder, never over an earlier kit. Then check both as section 1 says.

| Name | Stands for |
|---|---|
| `NETKIT` | The extracted network kit: the folder with `MANIFEST.txt` and `transport-relay` |
| `STUDIO` | The extracted Studio folder: the one with `index.html` and `serve.py` |
| `WHEELS` | The full path of the handoff's `wheels` folder |
| `PROFILES` | A new folder inside your own user folder, outside both kits |
| `PORT` | A free port number from 1024 to 65535 that you choose, such as 4242. The same number goes into the host's file in section 5 and into the participant's command in section 6 |
| `MINUTES` | How long the host may run, from 1 to 1440 |

```bat
cd /d "NETKIT"
transport-relay\setup-windows.bat install "WHEELS"
transport-relay\setup-windows.bat check
```

`install` makes `NETKIT\venv` from the six wheels, without a network. It needs `NETKIT\venv` to be absent and refuses otherwise. `check` only inspects a venv that exists: run it again before any later start. Neither one downloads, starts a radio, makes a profile, changes a pairing or asks for administrator rights. `echo %errorlevel%` straight after either must show `0`. After a failure, read what it reports before you remove anything: a partial `venv` may be left, and nothing deletes it for you.

If `MANIFEST.txt` does not list `transport-relay/setup-windows.bat`, the kit was made before these two commands. Use the manual install in section 2.

## 5. First start, or a later start

**First start.** Start Studio and write the host's file, as sections 3 to 5 describe:

```bat
cd /d "STUDIO"
py -3.11 -I serve.py
```

Open `http://127.0.0.1:8765/` in Chrome. With both boards in standby, connect the host radio with **Connect USB** and wait until Studio shows its serial. Open **Advanced → RNS Config** and expand **Transport host export**. Then:

1. Tick **Export for the separate Transport host role**. **Review host export** cannot be chosen before.
2. In **USB port of this RNode on the host computer**, type the port name this computer gives the host board, such as `COM5`. Device Manager lists it under **Ports (COM & LPT)**. Studio cannot read it for you.
3. Tick **Add a local application listener on 127.0.0.1** and type your `PORT` in **Listener port, 1024 to 65535**. This box starts unticked.
4. Choose **Review host export**. Under **What this file says**, find `USB port on the host:` with your port, and `Local application listener: 127.0.0.1 port PORT, for programs on this computer only` with your `PORT`. If it says `Local application listener: none`, do step 3 and review again.
5. Choose **Download interface.config**, then **Disconnect USB**.

**Why step 3 matters.** A file without the listener is valid, and the host accepts it. It is the file of another role: a radio-only host that forwards between other radios. The PC participant of section 6 then has nothing to connect to. This walkthrough needs the listener. Its two-radio results do not show a forwarding hop that was needed.

Then, in `NETKIT`:

```bat
mkdir "PROFILES"
transport-relay\relay.bat create "PROFILES\host"
copy /Y "%USERPROFILE%\Downloads\interface.config" "PROFILES\host\interface.config"
```

**A later start with the same host.** Keep `PROFILES\host` and skip those three commands. `create` refuses a path that exists and changes nothing. Export and copy again only if the board's USB port name or a radio setting has changed, or if `check` shows no listener: section 9 has that correction.

**Every start, first or later:**

```bat
transport-relay\relay.bat check "PROFILES\host" MINUTES
transport-relay\relay.bat start "PROFILES\host" MINUTES
```

`check` ends with `Checked. Nothing was opened or started.` **Read its review before `start`.** It must have these two lines, with the radio's values between them. Here they are with `COM5` and `4242` as examples:

```text
Interface: RNode on USB, one guarded USB RNode on COM5
Interface: Local hub, a TCP server on 127.0.0.1 port 4242 (this computer only)
```

The first names your USB port. The number in the second is the port the participant must use in section 6: it should be your `PORT`. With no `TCP server` line, the file has no listener. Do not start it for this walkthrough: correct the file as section 9 says. `start` prints the same review above its question. If the line is missing there, answer anything but `yes`.

`start` asks `Type yes to run Transport on this interface for` your minutes. It asks at every start: a kept profile never starts by itself, and an earlier `yes` does not count. Only `yes` switches the radio on. Do not retype an unconfirmed text: check the receiving history first and use a reviewed retry only if needed. The running host can forward automatic Reticulum traffic.

## 6. One text each way

In a second Command Prompt:

```bat
cd /d "NETKIT"
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py create "PROFILES\client"
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py run "PROFILES\client" PORT MINUTES
```

`PORT` is the number in the host review's `TCP server` line. `run` answers with one line that begins `{"event": "ready"`. Go on only when it holds `"connected": true`. With `false`, wait ten seconds and type `status`. If `connected` is still `false`, see section 9.

1. **Phone:** choose its radio, tap **Start radio**, answer the question and wait for **Online**. Section 8 has the first-time preparation.
2. **Participant:** type `discover on`. **Phone:** tap **Announce** and confirm. **Participant:** type `peers` and compare the listed address with the phone's **Copy ID**.
3. **Phone:** **New message → Discovered peers → Listening: off. Tap to turn on**. **Participant:** type `announce`, then `address`. Compare all 32 characters with the row on the phone.
4. **If one character differs, stop.** Do not go by a name or by the first few characters.
5. **Participant:** type `send`, the phone's address and a short text. The person at the phone reads it back. **Phone:** reply. **Participant:** type `messages`. The sent text must show `"state": "confirmed"` and the reply `"state": "received"`.

## 7. Stop, in this order

1. **Phone:** **‹ Inbox**, **Stop**, read **Stop messaging?**, **Stop**.
2. **Participant:** type `stop`.
3. **A third Command Prompt,** in `NETKIT`:

   ```bat
   transport-relay\relay.bat stop "PROFILES\host"
   ```

   The host window must then say `USB cleanup: off_confirmed.` and that the listener port `is free again`.
4. **Look at both boards.** In standby the **LORA** icon is a plain word. After any other cleanup word the radio may still be on: power that board off and on, and look again.

Only then connect Studio to a radio or start the host again.

## 8. Keep or remove

| | What |
|---|---|
| Keep | `PROFILES\host`, private, if you will run the host again: it holds the host's private identity. `NETKIT` with its `venv`. The phone's app, profile and pairing |
| Remove | `PROFILES\client`, so that `create` works next time: its address is new each time, so compare again. Any copy of the host's `status` file. The `interface.config` left in Downloads, so that a later export keeps that name |
| Put back | Anything you changed on the phone for the test. After a Wi-Fi test, check that the phone is on its usual Wi-Fi network again and rejoin it by hand if not |
| To remove everything | Delete `NETKIT`, `STUDIO` and `PROFILES`. The Python packages are in `NETKIT\venv` only |

## 9. If it stops

| You see | Do this |
|---|---|
| `py -3.11` is not found | Install Python 3.11, 64-bit, from python.org yourself. Then repeat the step |
| Setup names a missing or different wheel | Get that file again from the sender. Do not fetch a substitute |
| `check` answers `Refused:` and names the `listen_port` line | The profile still has the file `create` made. Copy Studio's download over it, then `check` again |
| `start` answers `Refused: The selected USB RNode is unavailable` | The host radio is not at the port the file names. Plug it in, or read its port name in Device Manager, export again in Studio, copy the file and `check` |
| `Not started:` below `USB cleanup: not_opened.` | Another program holds the USB port. Choose **Disconnect USB** in Studio, close other serial programs, start again |
| The participant stays at `"connected": false` | One of three things. The host is not running: its window must say `Transport relay running until`. Or the participant has another port than the host review's `TCP server` line: type `stop` and `run` it again with that number. Or the host review has no `TCP server` line: the file was exported without the listener. Correct the file, as below the table |
| The phone does not reach **Online** | Read the reason the setup screen shows. See that the phone's board is powered and in standby, then tap **Start radio** again |
| A text shows as unconfirmed | Do not write it again. Ask the other person what arrived first |

**To correct a host file that has no listener.** Keep `PROFILES\host`. Do not delete it and do not run `create` again: the host's identity stays, and only the one file is replaced.

1. If the host is running, stop everything that was started, in the order of section 7, and see both boards in standby. Studio must not take the USB port before that. A host without a listener ends its last line with `No local listener was opened.`
2. Delete the earlier `interface.config` from Downloads, so that the new download keeps that name.
3. Do the five Studio steps of section 5 again, with the listener ticked. Then run the `copy /Y` line of section 5 again.
4. Run `check` and read both `Interface:` lines. Then run `start` and answer its question afresh. Run the participant's `run` line again: its profile stays.

Everything else is in the guide's own table, **If something stops or fails**.

## 10. Your record

Write what happened, not what should have. A "no" is a useful result. Leave out addresses, names, network names and message text.

| | |
|---|---|
| Date, and `COMMIT` from `MANIFEST.txt` and `REVISION.txt` | |
| Setup: the two commands and their exit codes, or the manual install | |
| Host profile: made today, or kept from an earlier day | |
| Phone connection: Bluetooth or Wi-Fi | |
| Host review showed the `TCP server` line with the participant's port | yes / no |
| Full addresses compared both ways, all 32 characters | yes / no |
| Text from the computer read on the phone, and `confirmed` | yes / no |
| Reply from the phone listed as `received` | yes / no |
| Stop order kept, and `USB cleanup: off_confirmed.` | yes / no |
| Both boards seen in standby | yes / no |
| Help from another person, and at which step | |
| Anything that failed or was done twice | |

## What has been shown, and what has not

- **Shown, attended, on one private bench:** kits built from commit `e669de53a66b0ca2b903a7463986f8eb676cbe98` were installed by hand from six wheels into a new venv and ran on a Galaxy S20 and two Heltec V4 boards, over Bluetooth and over Wi-Fi: discovery, one text and one reply, a status import and a stop to standby. The developer was present and test controllers drove the steps. The guide's last section has the details and two things that did not go smoothly.
- **Also shown, on the exact combined kit `a8eec2c7baca`:** the delivered offline `install` and `check`, followed by attended Bluetooth and Wi-Fi walkthroughs with the S20 and two radios. Each checked one text/reply, normal Stop, a new host process with the same retained profile and fresh consent, then another text/reply and normal Stop. Four distinct IDs and one saved copy per checked text, no manual resend and final standby. Bluetooth took 472.23 s; Wi-Fi 720.22 s and returned to the original network automatically. Private bench records, not in the public source: `combined-handoff77`, `combined-handoff77-field` and `combined-handoff77-wifi`. These exact-file results do not qualify another changed build by construction.
- **Not yet shown:** a later day's start with a kept host profile from an extracted kit, or an app installed from the handoff's APK.
- **Not shown:** a person working alone from this card. A third radio, a relay hop that was needed or another radio route. Linux. A clean Windows installation. Any public release.
- **Field limits and the next radio checks:** `docs\network-kit-field.md`, in a kit that lists it, or in the source repository. It has the limits to stay inside outside a desk test, what is not measured, what a third radio is needed for, and what to send back after a run.
