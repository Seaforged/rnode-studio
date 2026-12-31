# Network kit quick start

For one operator at a Windows computer and one person with an Android phone, with two RNodes. It starts from the files you were given: two ZIP files, the **network kit** and the **Studio snapshot**, and a folder of six Python wheel files. It ends with one checked text each way through a Transport host, a status reading and a verified stop. It also covers a later start with the same host. You need no source checkout and no git.

The one-page version is the handoff card, `docs\network-kit-handoff.md`, in a kit that lists it. This page is the long form of the same steps.

**These are private test builds.** Nothing here is a public download or a release. Get each file and its SHA-256 from the person who built it. Send harmless test text only.

**Bold** is what a screen says. `This type` is what you type or read in a terminal. Words in capitals inside a command, such as `NETKIT`, stand for something of yours: the table below says what.

This page has no links, so that it reads the same from either kit. It names other files by folder and path instead.

## The three services

Three services have similar names. This page uses the first one only. Starting one never starts another.

| Service | What it does | Its guide |
|---|---|---|
| **Transport host** | A computer runs Reticulum Transport and forwards announcements, paths, links and packets between its one USB RNode and one program on the same computer | this page, and `transport-relay\README.md` in the network kit |
| Fixed relay (firmware) | A board forwards one configured route of GPS reports in one direction, without a computer | `gps_share.md` in the Studio folder |
| LXMF mailbox | An operator keeps messages for listed recipients until they fetch them by hand | not in these two kits |

None of them is an autonomous mesh. With two radios there is one radio link. The clients report two Reticulum hops because the host is one of them. That is not a second radio hop.

## What you need

- **The network kit:** `rnode-transport-network-dev-COMMIT.zip` and its `.sha256` receipt.
- **The Studio snapshot:** `RNode-Studio-development-COMMIT-private.zip` and its `.sha256` receipt.
- **A folder with the six Python wheel files** that the kit's Windows lock pins, from the same person. In a handoff folder it is `wheels`, beside `kits`. The wheels are in neither kit. Keep them in a folder of their own, with nothing else in it.
- **Python 3.11, 64-bit, for Windows,** already installed with its `py` launcher. Nothing on this page installs or changes Python itself.
- **Desktop Chrome** for Studio.
- **Two RNodes with antennas.** The phone's must be a Heltec V4 that reports firmware 1.86.
- **The phone:** Android Private 77 already installed. Its setup screen begins **Private development build.** The app is in neither kit. A handoff folder may bring its APK in `android`. Without that folder, the installed app is a prerequisite. Nothing on this page installs, updates or removes an app.
- **Permission to transmit** on the frequency and at the power you choose.

**What you do not need to do.** Keep the phone's app, its profile and messages, and an existing Bluetooth pairing as they are. Nothing on this page uninstalls or resets an app, removes a pairing or writes firmware. If a step seems to need one of those, stop and ask.

## Names and windows used on this page

| Name | Stands for |
|---|---|
| `NETKIT` | The extracted network kit folder: the one that holds `MANIFEST.txt` and `transport-relay` |
| `STUDIO` | The extracted Studio folder: the one that holds `index.html` and `serve.py` |
| `WHEELS` | The full path of the folder with the six wheel files: `wheels` in a handoff folder |
| `PROFILES` | A folder inside your own user folder, outside `NETKIT` and `STUDIO`, such as `C:\Users\you\rnode network test`. New and empty at the first start, and kept for a later one |
| `COMMIT` | The 12 digits in each ZIP's name |
| `PORT` | A free port number from 1024 to 65535 that you choose, such as 4242 |
| `MINUTES` | How long the host may run, from 1 to 1440 |

The two kits are separate. `NETKIT` and `STUDIO` can be anywhere and need not be side by side. Write every path in double quotes, as the commands below do: a path with a space fails without them.

Use **Command Prompt** (`cmd.exe`), not PowerShell. You will have four windows. Each command below says which one it belongs to.

| Window | Opened in | Used for |
|---|---|---|
| Studio window | `STUDIO` | Studio's local server, sections 3 to 10 |
| Host window | `NETKIT` | Setup, then the running host |
| Participant window | `NETKIT` | The PC participant |
| Command window | `NETKIT` | `status` and `stop` while the host runs |

## Where the guides are

| File | In `NETKIT` | In `STUDIO` |
|---|---|---|
| This page | `docs\network-kit-quickstart.md` | `docs\network-kit-quickstart.md` |
| Handoff card | `docs\network-kit-handoff.md`, when `MANIFEST.txt` lists it | `docs\network-kit-handoff.md`, when `SHA256SUMS.txt` lists it |
| Field limits and next radio checks | `docs\network-kit-field.md`, when `MANIFEST.txt` lists it | `docs\network-kit-field.md`, when `SHA256SUMS.txt` lists it |
| Host guide | `transport-relay\README.md` | |
| Participant guide | `transport-relay\radio-client\README.md` | |
| Setup commands | `transport-relay\setup-windows.bat`, when `MANIFEST.txt` lists it | |
| Windows lock | `transport-relay\requirements-windows.txt` | |
| File list and source commit | `MANIFEST.txt` | `SHA256SUMS.txt`, `REVISION.txt`, `PROVENANCE.txt` |
| Terms | `LICENSE` and the notices `MANIFEST.txt` lists | `LICENSE`, `THIRD_PARTY_NOTICES.md` |
| Studio guide | | `README.md` |
| Host export guide | | `docs\transport-host-export.md` |
| Status view guide | | `docs\transport-status.md` |
| Private firmware caveats | | `docs\candidate-firmware.md` |

Those guides were written in the source tree. Where one links to a file of the other kit, open that file at the path in this table. A link to a test record or to any other source file leads into the source repository. You need none of them here.

## 1. Check and extract the two archives

1. Ask the builder for each ZIP's SHA-256 by a second route, such as a call. A receipt that travelled with a ZIP shows damage on the way. It does not show who made the ZIP.
2. In a Command Prompt in the folder that holds the two ZIPs, which is `kits` in a handoff folder:

   ```bat
   certutil -hashfile "rnode-transport-network-dev-COMMIT.zip" SHA256
   certutil -hashfile "RNode-Studio-development-COMMIT-private.zip" SHA256
   ```

   Compare each 64-digit result with the value you were told and with the first word in the `.sha256` file of the same name. If one differs, stop: do not extract it. A handoff folder has a list of all its files with their SHA-256 at its top. The same command checks any other file against that list.
3. Extract each ZIP into a new, empty place. Never extract over an earlier kit.
4. Read `NETKIT\MANIFEST.txt` and `STUDIO\REVISION.txt`. Both name the source commit. They should name the one the builder told you.
5. Check the extracted files against their lists. If `py -3.11` is not found here, Python 3.11 is not installed. Install the 64-bit Python 3.11 from python.org yourself, with its `py` launcher, then repeat this step. In a Command Prompt in `NETKIT`:

   ```bat
   py -3.11 -I -c "import hashlib,pathlib; rows=[r for r in (l.split() for l in pathlib.Path('MANIFEST.txt').read_text().splitlines()) if len(r)==4 and len(r[0])==64]; print(len(rows), 'files listed; differ:', [r[3] for r in rows if hashlib.sha256(pathlib.Path(r[3]).read_bytes()).hexdigest()!=r[0]] or 'none')"
   ```

   And in `STUDIO`:

   ```bat
   py -3.11 -I -c "import hashlib,pathlib; rows=[l.split('  ',1) for l in pathlib.Path('SHA256SUMS.txt').read_text().splitlines()]; print(len(rows), 'files listed; differ:', [n for h,n in rows if hashlib.sha256(pathlib.Path(n).read_bytes()).hexdigest()!=h] or 'none')"
   ```

   Each must end with `differ: none`. These commands only read files.
6. `MANIFEST.txt` must list `transport-relay/requirements-windows.txt`. If it does not, this network kit was made before the Windows lock existed. Stop and ask for the current kit. Do not install from another requirements file in its place.
7. Read the terms the table above names before you install or run anything. The notices for RNS and LXMF restrict use.

## 2. Install the Python packages into the kit's own venv

Everything goes into a new folder `NETKIT\venv`. Nothing is added to your system Python, and nothing is downloaded: only files from `WHEELS` are used, and only those whose hash is the one in the lock.

**Host window.** Open a Command Prompt, as yourself and not as administrator:

```bat
cd /d "NETKIT"
py -3.11 -VV
```

The answer must begin `Python 3.11.` and contain `64 bit (AMD64)`. If `py -3.11` is not found, Python 3.11 is not installed: install the 64-bit Python 3.11 from python.org yourself, then come back here.

`NETKIT\venv` must not exist yet. If it does, the install was done before: go to "A later start with the same host profile" in section 6. To install afresh, extract the kit again into a new folder.

There are two ways to install. Use one of them.

### The two setup commands

Use these when `MANIFEST.txt` lists `transport-relay/setup-windows.bat`:

```bat
transport-relay\setup-windows.bat install "WHEELS"
transport-relay\setup-windows.bat check
```

- `install` makes `NETKIT\venv` and fills it from the six wheel files and the kit's unchanged Windows lock. It refuses when `NETKIT\venv` exists.
- `check` inspects a venv that exists. It installs and repairs nothing. Run it again before every later start.
- Both use Python 3.11, 64-bit, and no package of your system Python. Both look at where the six packages are really loaded from, at the cryptography provider and at pip's own dependency check.
- Neither downloads anything, upgrades pip, starts a radio, makes a profile or an identity, changes a pairing or asks for administrator rights.
- `echo %errorlevel%` straight after either one must show `0`. After a failed `install`, a partial `NETKIT\venv` may be left, and nothing deletes it for you. Read what was reported, then delete that one folder yourself before you run `install` again. Nothing falls back to your system Python.

**These two commands are not verified from a delivered kit yet.** They are newer than the kits of this page's radio result. Until the last section names a record for them, the manual install below is the one that has been run from an extracted kit.

### The manual install

Use this when the kit has no `transport-relay\setup-windows.bat`, or when you are asked to. These are the steps and pip options of the recorded install.

```bat
set "PIP_CONFIG_FILE=NUL"
py -3.11 -I -m venv venv
type venv\pyvenv.cfg
```

Read the second answer: it must contain `include-system-site-packages = false`.

```bat
venv\Scripts\python.exe -I -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --find-links "WHEELS" --no-deps --require-hashes -r transport-relay\requirements-windows.txt
venv\Scripts\python.exe -I -m pip --isolated --disable-pip-version-check --no-cache-dir check
venv\Scripts\python.exe -I -m pip --isolated --disable-pip-version-check --no-cache-dir list
venv\Scripts\python.exe -I -c "import RNS, LXMF, serial, cryptography; from RNS.Cryptography import Provider as p; print(RNS.__version__, LXMF.__version__, serial.__version__, cryptography.__version__, 'PyCA' if p.PROVIDER == p.PROVIDER_PYCA else 'NOT PyCA', RNS.__file__)"
```

No activation is needed. Every command on this page names the venv's Python itself.

- `--no-index` and `--find-links` make pip use `WHEELS` only. `--require-hashes` makes it compare every file with the lock. `--no-deps` installs exactly what the lock lists and nothing else.
- `pip check` must answer `No broken requirements found.`
- `pip list` must show what the lock pins. The lock pins exactly this set: rns 1.6.2, lxmf 0.9.4, pyserial 3.5, cryptography 46.0.4, cffi 2.0.0 and pycparser 3.0. The list also shows `pip` and `setuptools`, which came with the venv. If a pinned package is missing, has another version, or an unexpected one appears, stop and ask. The lock file in your kit is the authority.
- The last command imports the packages and must answer `1.6.2 0.9.4 3.5 46.0.4 PyCA` and a path inside `NETKIT\venv`. `NOT PyCA` means that Reticulum fell back to its built-in cryptography because the `cryptography` package did not load. That is not the stack this kit was checked with: stop and ask. A path outside `NETKIT\venv` means that another Python's packages were used.

If the manual install fails:

| pip says | Meaning | Do |
|---|---|---|
| `No matching distribution found for` a package | `WHEELS` lacks the file for that package, for Python 3.11 on 64-bit Windows | Get that file. Do not remove `--no-index` |
| A hash does not match | A file in `WHEELS` is not the one the lock names | Replace that file. Do not remove `--require-hashes` and do not edit the lock |
| It cannot open `transport-relay\requirements-windows.txt` | The Command Prompt is not in `NETKIT`, or the kit has no Windows lock | Run `cd /d "NETKIT"` again. If the file is still missing, see section 1, step 6 |

**Which Python the launcher uses.** `transport-relay\relay.bat` runs `NETKIT\venv\Scripts\python.exe` when that file exists. Only when it does not, it falls back to `py -3`, which is another Python. So check:

```bat
dir venv\Scripts\python.exe
```

If a later host command answers `The relay needs rns 1.6.2` followed by a Python path in brackets, that path is the Python that ran. It must be `NETKIT\venv\Scripts\python.exe`. If it is, the install above is incomplete. If it is another one, there is no `venv` in the folder that holds `transport-relay`. Either way nothing was opened.

Then make the folder for the two profiles. At a later start it exists already: keep it.

```bat
mkdir "PROFILES"
```

## 3. Start Studio

**Studio window.** Open a second Command Prompt:

```bat
cd /d "STUDIO"
py -3.11 -I serve.py
```

It answers with a line that begins `RNode Studio: http://127.0.0.1:8765/`. Leave the window open. The server uses the standard library only and accepts connections from this computer only.

Open `http://127.0.0.1:8765/` in desktop Chrome. Choose **Advanced**, then **Overview**. **Studio HTML** there must be the first 12 digits of the `index.html` line in `STUDIO\SHA256SUMS.txt`.

## 4. Give each radio one owner, and prepare both

Only one program may use a radio at a time. Decide this before you plug anything in, and mark each board.

| Role | Owner while the network runs | Connection |
|---|---|---|
| Phone radio | Messenger on the phone | Bluetooth LE or the board's Wi-Fi |
| Host radio | The Transport host on the computer | USB |
| PC participant | No radio. It is a test program on the same computer | TCP to `127.0.0.1`, at the `PORT` of the host's listener |
| Studio | Nothing while the host runs. It uses the host radio's USB port only in this section and the next | USB, then released |

The phone connects to its own radio in its usual way. It never connects to the host's TCP listener, which accepts programs on the host computer only.

For each board, one at a time:

1. Attach the LoRa antenna before power.
2. In Studio, turn **Virtual RNode** off, connect the board and choose **Connect USB**. Wait until Studio shows its serial.
3. In **Advanced → Overview**, read the model and firmware. Use **Blink LED** to see which board it is, then mark it with its role.
4. Choose **Identify firmware & board** if it is offered, and note both digests. If they differ, stop and ask whoever supplied the board. **For the host radio** they must be equal and be one of the two the host admits: `f312de7d…1d12`, the stock 1.86 image of the bench's host board, or `9ee98534…a966`, the private candidate. A board with any other image is refused at the host's start and is not changed. The candidate is not offered for other boards: see `docs\candidate-firmware.md` in `STUDIO`.
5. Choose **Disconnect USB** before you connect the next board.

Agree on the radio settings. The first four must be the same on both radios. If one differs, the radios do not hear each other and nothing says why.

| Setting | Accepted |
|---|---|
| Frequency | 863 to 870 or 902 to 928 MHz, and only where you may transmit |
| Bandwidth | 125000, 250000 or 500000 Hz |
| Spreading factor | 7 to 12 |
| Coding rate | 5 to 8, meaning 4/5 to 4/8 |
| Transmit power | 13 or 14 dBm, each radio its own |

**The phone's radio.** If the phone already reaches this board over Bluetooth or Wi-Fi, change nothing. If it was never paired: with the board's display lit, hold its button for 6 to 9 seconds and release. The board shows **PAIRING** and a six-digit code for about 35 seconds. Pair it in Android's Bluetooth settings. Otherwise do not press the button while the display is lit: a short press switches the board's Bluetooth on or off and saves that. The board's Wi-Fi is set up in Studio under **Wireless**, as `README.md` in `STUDIO` describes. That link is not encrypted, so use only the board's own network or one you trust.

**Both boards must be in standby before you go on.** Look at the board:

| Board | **LORA** icon | Text panel |
|---|---|---|
| Standby | Plain word | Turns through **TRX READY** and **VERSION** |
| Radio on | Waves above and below the word | **TRANSCEIVER ONLINE**, or signal readings |

A dark display proves nothing. One short press wakes it. The host refuses a radio that is already on, and a board with a prepared Battery sharing or Fixed relay session.

## 5. Write the host's file in Studio, then release the port

Studio writes a file here. It sends nothing to the board, changes no setting and transmits nothing. More in `docs\transport-host-export.md` in `STUDIO`.

1. Connect the **host radio** and choose **Connect USB**. Wait until Studio shows its serial.
2. Find the port name Windows gives this board: Device Manager, under **Ports (COM & LPT)**, such as `COM5`. A browser cannot read it, so you type it.
3. Open **Advanced → RNS Config** and expand **Transport host export**.
4. Tick **Export for the separate Transport host role**. **Review host export** cannot be chosen before. Then type the port name from step 2 in **USB port of this RNode on the host computer**.
5. Tick **Add a local application listener on 127.0.0.1** and type your `PORT` in **Listener port, 1024 to 65535**. This box starts unticked, and Studio never ticks it for you. Without the listener the PC participant cannot connect.
6. Choose **Review host export**. Studio either shows the review or lists what to change first. It corrects nothing for you. Radio values come from the board's report or from what you typed in **Advanced → Radio & TNC**. A typed value is exported as typed and is not applied to the board. **Do not choose Push Live Radio Config:** it switches the radio on, and the host refuses a radio that is already on.
7. Read the review under **What this file says**: the board, the port, all five radio values and the listener. The listener line must read `Local application listener: 127.0.0.1 port PORT, for programs on this computer only`, with your `PORT`. If it reads `Local application listener: none`, the box in step 5 is not ticked. Tick it, which closes this review, type the port and review again. Then choose **Download interface.config**. **Cancel** exports nothing.
8. **Choose Disconnect USB.** Leave the cable in. The host cannot open a port that Studio still holds. Also close Sideband, `rnsd`, serial terminals and anything else on that port.

Studio cannot check that the port name you typed belongs to the board you reviewed. Compare it yourself. The host checks the board again when it starts.

**A file without the listener is not a broken file.** It is the file of another role, a radio-only host that forwards between other radios: see **Without a listener** in `docs\transport-host-export.md` in `STUDIO`. The host accepts it. This walkthrough cannot use it, because its PC participant connects to the listener. Its two-radio results do not show a forwarding hop that was needed.

## 6. Create, check and start the host

**Host window,** in `NETKIT`:

```bat
transport-relay\relay.bat create "PROFILES\host"
```

`create` refuses a path that exists. It prints `Created a relay profile at` and the host's Transport identity, which is public. The folder holds the host's private identity file. Keep it private, and never use the profile of Messenger or a mailbox here.

Replace the `interface.config` that `create` made with the one from Studio. If Chrome saved it in your Downloads folder under exactly that name:

```bat
copy /Y "%USERPROFILE%\Downloads\interface.config" "PROFILES\host\interface.config"
```

A second download of the same name is saved as `interface (1).config`: make sure you copy the one you just reviewed.

```bat
transport-relay\relay.bat check "PROFILES\host" MINUTES
```

`check` prints what a start would run and ends with `Checked. Nothing was opened or started.` Compare the USB port and the five radio values with what you agreed. **Then find the two `Interface:` lines.** The radio's values stand between them. Here they are with `COM5` and `4242` as examples:

```text
Interface: RNode on USB, one guarded USB RNode on COM5
Interface: Local hub, a TCP server on 127.0.0.1 port 4242 (this computer only)
```

The number in the second line is the port the participant must use in section 7. It should be your `PORT`. If there is no `TCP server` line, the file was exported without the listener. `check` does not refuse that file, because a radio-only host is a valid role. Do not start it for this walkthrough: see "If the host's file has no listener" below.

If `check` answers `Refused:` and names the `listen_port` line, the profile still holds the file that `create` made: copy Studio's file over it as above, then run `check` again.

```bat
transport-relay\relay.bat start "PROFILES\host" MINUTES
```

`start` shows the same review, says what you are agreeing to and asks `Type yes to run Transport on this interface for` your minutes. **Read it. This is the one consent for the whole session.** After `yes`, the host switches the radio on with those settings. Until it stops, it then transmits by itself, without asking again: it repeats the announcements it hears and forwards path requests, links and packets between the radio and the listener. Announcements are public. It cannot read message contents, stores nothing for later and cannot tell whether anything was delivered. It ends by itself when the minutes are over.

- Only the word `yes` starts it. Any other answer prints `Nothing was started. No interface was opened.` Give such an answer if the review above the question has no `TCP server` line.
- A refusal before the question begins `Refused:`. Nothing was opened. `Refused: The selected USB RNode is unavailable or cannot be bound to this review.` means that the host radio is not at the port the file names. Plug it in. If it is plugged in, read its port name in Device Manager, do section 5 again, copy the new file and run `check` again.
- After `yes`, the host opens the USB port and checks standby and the firmware image before it sends any setting. If one of those checks fails it sends none, and its last line begins `Not started:`. Above that line, `USB cleanup: not_opened.` means that it could not open the port, usually because another program holds it: choose **Disconnect USB** in Studio, close any other serial program and start again. `USB cleanup: off_unconfirmed.` means that it left the radio as it found it, which may be on. Look at the board.
- When it runs, the window says `Transport relay running until` and a time. Leave that window open.
- If the USB port is lost, the session ends. The host never reopens or reconfigures a radio by itself. Check the board, then start again yourself.

### If the host's file has no listener

The sign is a `check` or `start` review without a `TCP server` line, or a participant that stays at `"connected": false` in section 7. The host profile is not at fault. Keep `PROFILES\host`: do not delete it and do not run `create` again. The host's identity stays, and only the one file is replaced.

1. If the host is running, stop first: section 11, steps 1 to 5, in that order, for each program that was started. Read `USB cleanup: off_confirmed.` in the host window and see both boards in standby. Studio must not take the USB port before that. A host without a listener ends its last line with `No local listener was opened.`
2. Delete the earlier `interface.config` in your Downloads folder, so that the new download keeps that name.
3. Do section 5 again, with the box in step 5 ticked. Read the listener line in the review, download the file and choose **Disconnect USB**.
4. Run the `copy /Y` line again, then `check`, and read both `Interface:` lines.
5. Run `start` and answer its question afresh. Then run the participant's `run` line of section 7 again. Its profile stays, and so does its address.

### A later start with the same host profile

`PROFILES\host` is the host. Kept private, it gives the same Transport identity on another day. Do not run `create` again: it refuses a path that exists and changes nothing.

1. **Host window,** in `NETKIT`: check the venv again. With the setup commands of section 2:

   ```bat
   transport-relay\setup-windows.bat check
   ```

   Without them, run the `pip` line that ends in `check` and the import line of the manual install again.
2. See that both boards are in standby, as in section 4, and that nothing else holds the host radio's USB port.
3. If the board's USB port name or a radio setting has changed since the export, or the file has no listener, do section 5 again and copy the new file over `PROFILES\host\interface.config`. Windows can give the same board another port name at another USB socket. Otherwise the file stays.
4. Run `check` and read the review again, with both `Interface:` lines. Then run `start` and answer its question. **The question comes at every start.** A kept profile never starts by itself, and an earlier `yes` does not count.
5. Make a new participant profile, as in section 7, and compare the full addresses again, as in section 8: a new participant has a new address. The phone starts its radio and announces again.

**Do not retype an unconfirmed text.** The other side may already have it. Compare the receiving history first and use the phone's reviewed **Retry** for the original message only if needed. Starting the host again requires fresh consent and can forward automatic Reticulum traffic; it does not establish delivery of an earlier text.

## 7. Connect the PC participant

The participant is a test program, not Messenger. It uses Messenger's engine with a disposable identity and one TCP connection to the host. More in `transport-relay\radio-client\README.md` in `NETKIT`.

**Participant window.** Open a third Command Prompt:

```bat
cd /d "NETKIT"
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py create "PROFILES\client"
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py run "PROFILES\client" PORT MINUTES
```

`run` answers with one line that begins `{"event": "ready"`. `"connected": true` means that it reached the host's listener. With `false`, the participant tries again every 5 seconds, and `status` shows `connected` again. If it stays `false`, one of three things is wrong:

- **The host is not running.** Its window must say `Transport relay running until` and a time.
- **The port differs.** The `ready` line names `TCPClientInterface 127.0.0.1:` and the port you typed. It must be the number in the host review's `TCP server` line. Type `stop`, then `run` again with that number.
- **The host has no listener.** Its review has no `TCP server` line, and the `status` command of section 10 prints `Interface: guarded USB RNode; no local TCP listener`. The file was exported without the listener. Correct it as "If the host's file has no listener" in section 6 says.

Do not go on to section 8 before `connected` is `true`. The participant then waits for commands, one per line, and answers each with one line. It sends only what a command asks for.

## 8. Listen, announce and compare full addresses

Discovery is a list of addresses whose announcements arrived while listening was on. It is off at every start on both sides, and listening sends nothing. A listed address is not a contact, not nearby and not proof that anyone can receive now. A name in the list is whatever its sender chose.

1. **Phone:** open Messenger. The first time only: enter a display name, choose **RNode over Wi-Fi** or **Paired RNode over Bluetooth LE** and tap **Prepare offline**. Allow several minutes. At **Stamp ready and saved**, tap **Close Messenger** and open it again.
2. **Phone:** choose the same radio option, then the paired board or the board's address. Enter the agreed settings, tick the antenna and authorization box and tap **Start radio**. Read the question: **Allow reconnect** retries this radio after a loss, **Connect once** does not. Wait for **Online**. It means that the phone reaches its board, not that anyone hears you. If it does not get there, read the reason the setup screen shows, see that the phone's board is powered and in standby, and tap **Start radio** again. Do not pair again and do not reset anything.
3. **Participant:** type `discover on`.
4. **Phone:** tap **Announce**, read **Announce this address?** and tap **Announce**. **Cancel** announces nothing.
5. **Participant:** type `peers`. Compare the listed `address` with the phone's own, which **Copy ID** on its inbox screen gives. If nothing is listed yet, wait and type `peers` again. An address leaves the list ten minutes after it was last heard.
6. **Phone:** tap **New message**, then **Discovered peers**, then **Listening: off. Tap to turn on**.
7. **Participant:** type `announce`. Its first announcement needs a proof of work and can take minutes.
8. **Phone:** when it says that the list has changed, tap **Refresh list**. A row shows the full address and **Unverified name:** or **No name shown**.
9. **Participant:** type `address`. Compare all 32 characters with the row on the phone.
10. **Phone:** if they match, tap the participant's row. This closes the list and only fills **LXMF delivery address**. It sends nothing. You can always type the address instead.

**If the addresses do not match in full, stop.** Do not go by the name or the first few characters.

## 9. Send one text each way

1. **Participant:** type `send`, the phone's 32-character address and a short text, such as `send PEER hello from the bench`. The text may be up to 160 bytes.
2. **Phone:** go back with **‹ Inbox**. The text appears there. Read back the sender's address and the exact words.
3. **Participant:** type `messages`. `"state": "confirmed"` means that the phone's Reticulum proved it received the packet.
4. **Phone:** tap **New message**, which reads **Resume draft** if you left text there. Check the whole address shown under the field, write a reply and tap **Send message**.
5. **Participant:** type `messages` again. The reply is listed with `"state": "received"`. Compare its text and sender.

On the phone, **LXMF acknowledged · inbox unconfirmed** means that the other side's protocol layer answered. Only the person there can say that the text is in their inbox.

**If a text shows as unconfirmed, do not write it again.** The other side may already have it. Look at the other screen first. Nothing here resends for you: the participant has no retry and refuses the same text to the same address while the first copy is unsettled, and the phone sends again only when you choose its reviewed **Retry** for that one message.

## 10. Read the host's status

**Command window.** Open a fourth Command Prompt:

```bat
cd /d "NETKIT"
transport-relay\relay.bat status "PROFILES\host"
```

While the host runs, this prints `Relay: running`, the age of its last sample, the interface states at that sample, the session end, the programs connected, bytes, and counts of cached path and link entries. If the sample is more than ten seconds old it says that the current state is unknown. **This command is the only current assessment.** It compares the sample with the host computer's own clock and lock.

### Optional: view a copy of the record in Studio

Studio can show the same record as an **imported snapshot**. It needs no board and no USB port for this, so the host keeps its radio. Studio does not connect to the host, start it, stop it or change it. More in `docs\transport-status.md` in `STUDIO`.

1. **Command window,** while the host runs:

   ```bat
   copy "PROFILES\host\status" "PROFILES\status-copy"
   ```

   Copy that one file only. The other files in the profile are the host's identity, configuration and stored routes.
2. In Studio open **Advanced → RNS Config** and expand **Imported Transport snapshot**.
3. Choose **Choose status file** and pick `status-copy`.
4. Studio shows it under **Imported snapshot; live freshness unverified**, or says why it was not imported. If it could not be read, copy the file again: the host rewrites it every two seconds.
5. Choose **Clear snapshot** when you are done, and delete `status-copy`.

**The snapshot is history, not the present.** The record holds no time that a browser can check. The time Studio shows is when it loaded the file. A copy made before the host stopped still says "running" afterwards. The counts hold no addresses, names or positions, and they do not show that any peer is reachable or that anything was delivered. For what is true now, run `status` again.

## 11. Stop, then check standby yourself

Stop in this order, and read each last line.

1. **Phone:** go to the inbox with **‹ Inbox**, tap **Stop**, read **Stop messaging?** and tap **Stop**. With unsent text the choices are **Keep draft and stop** and **Discard draft and stop**. Leaving with Home does not end the session.
2. **Participant window:** type `stop`. Its last line begins `{"event": "stopped"` and lists the IDs of sent messages that are still unconfirmed.
3. **Command window:**

   ```bat
   transport-relay\relay.bat stop "PROFILES\host"
   ```

   Then read the **host window.** `USB cleanup: off_confirmed.` means that the radio answered that it is off. The last line says why the host stopped and that the listener port `is free again`. A host whose minutes ran out has already stopped by itself: read the same two lines.
4. **After a session that ran, any other cleanup word, such as `off_unconfirmed` or `port_lost`, is a failure.** The radio may still be on. Do not start anything else on it.
5. **Look at both boards.** The **LORA** icon is a plain word in standby: see the table in section 4. A program's last line is that program's own report. Your look at the board is the independent check. If a board stays on with no client, power it off and on and look again. Unplugging USB does not switch off a board with a battery.
6. **Only now** connect Studio to a radio again, start the host again or give a radio to another role.

Then put things back:

- **Studio window:** press Ctrl+C when you no longer need Studio.
- **The participant's profile** is for one test. Delete the folder `PROFILES\client`.
- **The host's profile** is the host. Keep `PROFILES\host` private if you will run it again: section 6 has the later start. Otherwise delete it.
- **Downloads:** delete the `interface.config` that Chrome saved, so that a later export keeps that name.
- **The phone:** if you switched on a hotspot or changed a permission for this test, put it back. After a Wi-Fi test, check that the phone is on its usual Wi-Fi network again. An earlier bench run needed the owner's selection; the later combined-kit run returned automatically. Check each time. The app, its profile and the pairing stay.
- **The kits:** keep `NETKIT` with its `venv` for a later start. The packages are in `NETKIT\venv` only. Deleting `NETKIT` removes them. Nothing was added to your system Python.

## If something stops or fails

| Where | What was done | What to do |
|---|---|---|
| A hash in section 1 differs | Nothing was installed or run | Stop. Ask for the file again |
| The install in section 2 fails | Nothing outside `NETKIT\venv` changed. A partial `venv` may be left | Read what was reported. Then delete the folder `NETKIT\venv` yourself and install again |
| **Cancel** in Studio's review | Nothing was exported and nothing was sent to the board | Choose **Disconnect USB** before you leave |
| `check` only | Nothing was opened | Nothing |
| Any answer but `yes` at `start` | Nothing was opened | Nothing |
| `start` was refused, or its last line begins `Not started:` | The window names the reason | Read section 6. Check the board for standby before you try again |
| The host is running and you want out | It keeps transmitting until it stops | Do all of section 11, from step 1. Stopping the host alone leaves the phone's radio on |
| The host's session ended by itself | It asked the radio to switch off, as at `stop` | Read its window and check the board as in section 11, steps 3 to 5. Then stop the phone and the participant |
| The host window was closed or its process was ended | The radio may not have been asked to switch off | Treat the radio as on. Check the board, and power it off and on if it is not in standby |
| The participant stays at `"connected": false` | It has not reached a host listener | Section 7 names the three causes. If the host's file has no listener, correct it as section 6 says |
| **Cancel** in a phone question | Nothing was announced or stopped | Nothing |
| The phone says **This radio session has ended** | Its radio link is gone. Nothing is resent | Check the board, then tap **How to reconnect** |
| The host was stopped and started again | Both sides can still hold the old route | Both announce again. On the phone, with the full address in **New message**, tap **Look up a route** and read the question. A stored route is not delivery. Then send a new text only if you decide to |

## What this has shown, and what it has not

As of 30 December 2026. All radio results come from one private bench: one Galaxy S20, two Heltec V4 boards at 915 MHz and one Windows computer. The records are kept on that bench as `installed-kit77-field`. They are not in the public source or in the kits.

- **Shown on radios, from extracted kits.** The kits were `rnode-transport-network-dev-e669de53a66b.zip` and `RNode-Studio-development-e669de53a66b-private.zip`, built from commit `e669de53a66b0ca2b903a7463986f8eb676cbe98`. The manual install of section 2 put the six wheels into a new venv of Python 3.11, 64-bit, without a network, and pip's check found nothing broken. The delivered `relay.bat` ran with that venv. With the extracted participant and the file that the extracted Studio downloaded, the phone and the computer listed each other, their full addresses matched, and one text and one reply were each acknowledged and saved once, with no resend by an application. A status import, the stop in the order of section 11 and standby on both boards followed. Both runs passed: 249.97 s over Bluetooth and 396.64 s over Wi-Fi. Those are whole-run times, not message delays. The phone kept its app, profiles, messages and pairing. No app and no firmware was installed.
- **How it was done.** The developer was present, and test controllers drove the screens and windows. It was a new venv on a Windows computer already in use, not a clean Windows installation.
- **Two things did not go smoothly, and stay on record.** At the Studio export, the first check after **Disconnect USB** met a reset indication from the board, and that step's own record stays incomplete. The cause was not found. A separate read-only check then found the board's identity, firmware, saved settings and standby as expected, and the installed host accepted the unchanged downloaded file. So the export is not shown as one unbroken pass. After the Wi-Fi run the phone did not rejoin its usual Wi-Fi network by itself. Its owner confirmed afterwards that it was connected again, and that is recorded apart from the run.
- **Also shown: the delivered setup commands and combined-kit radio walkthroughs.** The exact `a8eec2c7baca` combined handoff passed fresh offline `install` and `check`, then attended Bluetooth and Wi-Fi walkthroughs using that admitted venv and existing Private 77. Each verified a text/reply, normal phone/participant/host Stop, a new foreground host start with the same retained identity and fresh consent, and a second text/reply and normal Stop. Four distinct IDs, one saved copy per checked text, no manual resend and final standby. Bluetooth took 472.23 s and Wi-Fi 720.22 s; Wi-Fi returned to the original network automatically. Private bench records, not in the public source: `combined-handoff77`, `combined-handoff77-field` and `combined-handoff77-wifi`. These are exact frozen-artifact results, not a new RF pass for a later build with changed guides or programs.
- **Not shown yet: a later day's start with a kept host profile from an extracted kit.** The combined-kit restarts were within attended sessions on the same day. An app installed from a handoff's APK is not shown either.
- **Not shown: a person working alone from this page or from the card.** Nobody has followed them unaided on hardware.
- **Not shown:** a third radio, a relay hop that was needed, another radio route or an autonomous mesh. Two radios cannot show these. Radio range, long sessions, a sleeping phone, or recovery from a board restart or a lost USB port during a host session. The limits to stay inside, what is not measured and the two open radio checks are in `docs\network-kit-field.md`, in a kit that lists it, or in the source repository.
- **Not shown:** the host or this install on Linux. Native Linux installation is not qualified, and its owner has deferred it. `relay.sh` is in the kit, but this page is for Windows.
- **Not a release.** The kits are a commit's files in another shape: not published, not signed and without a public version.

## For the person who builds the kits

This part needs git and a source checkout at the commit to package. An operator needs neither. From the repository root, with the full commit ID and a new, empty output folder for each:

```sh
python -IB transport-relay/kit.py OUTPUT_FOLDER FULL_COMMIT
python -IB tools/package_studio.py --development FULL_COMMIT OUTPUT_DIR
```

Each reads the commit's files from git, writes one ZIP and its `.sha256` receipt named after the commit, and never replaces an existing one. Neither downloads, installs or signs anything. Build both from the same commit, so that `MANIFEST.txt` and `REVISION.txt` name one source. Both archives carry this page from `docs/network-kit-quickstart.md` of the commit, at the same path. The handoff card, `docs/network-kit-handoff.md`, and the setup commands enter a kit when its recipe lists them. A handoff folder is put together separately: the two ZIPs and their receipts, unchanged, in `kits`; the six wheel files of the Windows lock in `wheels`; an already verified APK and its receipt in `android`, if it is included; and a list of every file with its SHA-256.
