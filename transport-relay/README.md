# Transport relay (host)

The Transport relay runs Reticulum Transport on one computer, for the Reticulum programs that connect to it. Programs that cannot reach each other directly can exchange announcements, paths, links and messages through it. It runs in the foreground of a terminal, only after you say yes, and only for the number of minutes you choose. It has its own profile and Transport identity. It never uses the profile of Messenger, the mailbox operator or a radio.

This is a development kit tested on Windows. The guarded host, Studio export and TCP-only participant passed attended S20/two-radio signed exchanges over both Bluetooth and Wi-Fi. The record is kept on the project's private bench, and [what has been shown](../docs/network-quickstart.md#what-has-been-shown-and-what-has-not) summarises it. Native Linux remains unqualified. See [Limits](#limits).

| Service | What it does | Where |
|---|---|---|
| Fixed relay (firmware) | Forwards one configured route of GPS reports in one direction, on the radio, without a computer. | [fixed relay contract](../firmware/docs/fixed-relay-contract.md) |
| **Transport relay (this program)** | Runs Reticulum Transport across the reviewed USB RNode and/or localhost application interface: announcements, paths, links and packets in both directions. | this folder |
| Mailbox operator | Keeps LXMF messages for listed recipients until they fetch them. | [mailbox-operator](../mailbox-operator/README.md) |
| Autonomous mesh | Not offered. | |

Messenger (Direct) and the mailbox operator keep Transport switched off. This program changes neither.

## The network kit

A second operator does not need the whole source tree. The private network kit is one zip with the host, its [test participant](radio-client/README.md), the one Messenger file the participant loads, the pinned requirements, these guides, the [network quick start](../docs/network-quickstart.md) and the notices. It holds no venv, wheels, firmware, app, tests, profiles or identities.

**To make one,** from a source checkout with git:

```sh
python -IB transport-relay/kit.py OUTPUT_FOLDER
```

It writes `rnode-transport-network-dev-COMMIT.zip`, where COMMIT is the first 12 digits of the commit, and `rnode-transport-network-dev-COMMIT.zip.sha256` beside it. It takes every file from the commit's own objects: uncommitted changes and files that are only in the folder never enter. To build another commit, add its full ID after the folder. The same commit always gives the same bytes. If the zip or its receipt is already in OUTPUT_FOLDER, nothing is written. It downloads, installs and signs nothing.

**To use one:**

1. Get the zip and its `.sha256` receipt from the person who made it, privately. Ask them for the SHA-256 by another route too: a receipt that travelled with the zip shows damage on the way, not who made it.
2. Check it. On Linux: `sha256sum -c rnode-transport-network-dev-COMMIT.zip.sha256`. On Windows: `certutil -hashfile rnode-transport-network-dev-COMMIT.zip SHA256`, and compare the result with the receipt.
3. Extract it. The folder `rnode-transport-network-dev-COMMIT` is the kit folder of every command below and in the participant's guide. `MANIFEST.txt` in it names the source commit and lists the SHA-256, size and mode of every file.
4. Go on with section 1. Python and the pinned packages are not in the kit: you install them yourself.

A link in a guide that leaves the kit's files points into the source repository at that commit. The [tests](#tests) are in the source tree only.

**What a kit is not.** It is that commit's source in another shape: not a release, not published and not signed. Making it qualifies nothing. The frozen e669 kits have separate attended Windows installed-kit results. Their record, `installed-kit77-field`, is kept on the project's private bench, not in the public source, and the last section of `docs/network-kit-quickstart.md` summarises it. Those results do not qualify this changed build by construction.

## 1. Prerequisites

- Python 3.9 or later. On Windows: CPython 3.11, 64-bit.
- rns 1.6.2, as pinned in `linux/requirements.txt`. The relay itself needs no other package. The same file installs lxmf 0.9.4 and pyserial 3.5, which the relay does not use.
- On Windows also cryptography 46.0.4, cffi 2.0.0 and pycparser 3.0, as pinned with those three in `transport-relay/requirements-windows.txt`. See [Windows](#windows) below.

Make a venv in the kit folder and install the pinned files. The launchers use that venv. They never download or install anything.

```sh
python3 -m venv venv
venv/bin/python -m pip install --no-deps --require-hashes -r linux/requirements.txt
```

### Windows

On Windows install `transport-relay\requirements-windows.txt` instead. It is for CPython 3.11, 64-bit, from python.org, and for no other Python. It pins six wheel files by SHA-256: the same three as `linux/requirements.txt`, and cryptography 46.0.4 with the two packages it needs. Reticulum uses cryptography (PyCA, with OpenSSL) when it is installed, and its own internal code when it is not. The Windows hardware records below were made with cryptography 46.0.4, so this file keeps that the same. Linux keeps `linux/requirements.txt`.

| Wheel file | Package |
|---|---|
| `rns-1.6.2-py3-none-any.whl` | rns 1.6.2 |
| `lxmf-0.9.4-py3-none-any.whl` | lxmf 0.9.4 |
| `pyserial-3.5-py2.py3-none-any.whl` | pyserial 3.5 |
| `cryptography-46.0.4-cp311-abi3-win_amd64.whl` | cryptography 46.0.4 |
| `cffi-2.0.0-cp311-cp311-win_amd64.whl` | cffi 2.0.0 |
| `pycparser-3.0-py3-none-any.whl` | pycparser 3.0 |

The SHA-256 of each file is on its package's line in `transport-relay\requirements-windows.txt`. The kit holds none of these files. Their terms are in `linux\notices` and `transport-relay\notices`.

**Get the six files once,** on a computer with internet access, Windows and the same Python, from the kit folder:

```bat
py -3.11 -m pip download --only-binary=:all: --no-deps --require-hashes -d C:\Users\you\transport-wheels -r transport-relay\requirements-windows.txt
```

pip fetches these six files from pypi.org and refuses a file whose SHA-256 differs from the pinned one. The folder then holds the six files of the table and nothing else. Keep it outside the kit folder, and carry it to the computer that runs the kit if that is another one. To check a file by hand, run `certutil -hashfile FILE SHA256` and compare.

**Install without a network,** in an ordinary terminal that is not run as administrator. The kit folder must have no `venv` yet:

```bat
transport-relay\setup-windows.bat install "C:\Users\you\transport-wheels"
```

The launcher finds the kit folder from its own place, so it does not matter in which folder you type the command. Put a path with spaces in quotes. It needs the py launcher and CPython 3.11, 64-bit.

`install` reviews first, and makes nothing if any of this is wrong:

- The Python is CPython 3.11, 64-bit, on Windows.
- `transport-relay\requirements-windows.txt` is the six pins of the table.
- The wheel files in the folder are exactly those six, each with the SHA-256 on its line.
- The kit folder has no `venv`. `install` never replaces one.

Then it makes `venv` in the kit folder, without the packages of the computer's own Python, and installs the six files with pip. It downloads nothing and does not upgrade pip. It ends with the same look at the result as this command, which you can repeat at any time:

```bat
transport-relay\setup-windows.bat check
```

`check` changes nothing: it installs, repairs and downloads nothing. It rejects unsafe venv settings before starting its Python, verifies its interpreter and import paths before loading the packages, then reports their versions/provider and runs `pip check`. Both helper commands disable inherited pip configuration. A good venv gives these lines:

- `No broken requirements found.`
- `Packages:` with cffi 2.0.0, cryptography 46.0.4, lxmf 0.9.4, pycparser 3.0, pyserial 3.5 and rns 1.6.2, and with pip and setuptools, which came with the venv. Any other package fails the check.
- `loads from` for each package, with a file under `venv\Lib\site-packages` of the kit folder.
- `Reticulum's cryptography: openssl, PyCA 46.0.4`. If it says `internal`, cryptography is not in this venv.
- `Checked, nothing changed:` and the venv's folder. After `install` the last line begins `Installed and checked:`.

| Exit code | Meaning |
|---|---|
| 0 | Installed and checked, or checked. |
| 2 | Refused. It says why, and `Nothing was made or changed.` |
| 1 | It stopped at the stage it names, or the venv is not the pinned set. |

If `install` stops after it began the venv, it says `A partial venv was left at` and the folder. It deletes nothing. Do not run the relay with that venv. When you know the cause, delete the folder yourself, then run `install` again. `check` on a venv that fails says the same: delete it yourself and install again.

Neither command makes a profile, opens a radio or a port, or needs administrator rights. To see the packages, they are imported in the venv's Python: that starts nothing.

By hand, `install` is these commands in the kit folder:

```bat
set "PIP_CONFIG_FILE=NUL"
py -3.11 -IB -m venv venv
venv\Scripts\python.exe -IB -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --find-links "C:\Users\you\transport-wheels" --no-deps --require-hashes -r transport-relay\requirements-windows.txt
venv\Scripts\python.exe -IB -m pip --isolated --disable-pip-version-check --no-cache-dir check
venv\Scripts\python.exe -IB -c "import RNS; print(RNS.Cryptography.backend())"
```

- `--no-index` makes pip use that folder only. `--require-hashes` makes it refuse a file that differs from the lock. `--no-deps` installs what the lock lists and nothing else. `pip check` then confirms that nothing is missing: it must answer `No broken requirements found.`
- `-I` ignores `PYTHONPATH`, the current folder and per-user packages. `--isolated` ignores pip user settings and ordinary environment options. `PIP_CONFIG_FILE=NUL` disables pip configuration files in this Command Prompt; the helper sets that only in its child processes.
- The venv does not see the packages of the computer's own Python: `venv\pyvenv.cfg` says `include-system-site-packages = false`.

`transport-relay\relay.bat` uses `venv\Scripts\python.exe` of the kit folder when it exists. Without it, the launcher falls back to `py -3`, which is whatever Python the computer has, with that Python's packages. Do not rely on that. Start the participant with `venv\Scripts\python.exe`, as [its guide](radio-client/README.md) says. Both programs run Python with `-I`. Nothing downloads or installs a missing package later.

The setup command was run on Windows 10 with CPython 3.11.9 only and without a radio: first on a copy of the kit with the two setup files added, then from the delivered a8eec2c7baca kit (private bench record `combined-handoff77`). The venv of the installed-kit hardware record, `installed-kit77-field`, was made with the same pip options, not with the setup command. The three packages of `linux/requirements.txt` alone also start on Windows: Reticulum then uses its internal code, and `pip check` reports that cryptography is missing. That is another provider than the one in the hardware records, and `check` fails it.

The commands below are for Windows, run from the kit folder: `transport-relay\relay.bat COMMAND PROFILE [MINUTES]`. On Linux write `sh transport-relay/relay.sh COMMAND PROFILE [MINUTES]`. PROFILE is always an absolute path. If anything is missing, the relay names it and does nothing.

### Moving to a newer kit on Windows

A newer kit is another folder with its own venv. The profiles belong to no kit: they stay where they are, and one kit at a time uses them. These steps keep the host's Transport identity, and a participant's address and saved messages. Nothing converts, migrates or downgrades a profile, and nothing here happens by itself.

**A profile holds private keys.** In the host profile it is `reticulum\storage\transport_identity`: that file is the host. In a participant profile it is `identity`, which gives its address, beside `history.json` with its saved messages. Keep every profile in your own user folder, outside the old and the new kit folder. A profile is not a file for a kit folder, a handoff ZIP or the wheel folder: never copy one there and never send one along. Do not delete one to tidy up either: its identity cannot be made again.

1. **Stop the old kit, then see that it has stopped.** If a phone session is active, normally Stop Messenger first and check its board, as section 11 of `docs/network-kit-quickstart.md` describes. Then type `stop` in each participant window. Its last line begins `{"event": "stopped"`, and the window is back at its prompt: that profile is free. In the old kit folder, with your own profile path and port:

   ```bat
   transport-relay\relay.bat stop "C:\Users\you\transport-relay"
   transport-relay\relay.bat status "C:\Users\you\transport-relay"
   netstat -ano -p TCP | findstr LISTENING | findstr /c:"127.0.0.1:4242 "
   ```

   - The host's own window ends with `127.0.0.1 port 4242 is free again.` With a radio, the line before it must begin `USB cleanup: off_confirmed.`, and you look at the board as well.
   - `status` answers `Relay: stopped`: no process holds the host profile.
   - The third command prints nothing: nothing listens on that port. While a host runs, it prints a line with `LISTENING`.

   If one of these is not so, stop here. End no program by force and delete nothing.
2. **Leave the old kit folder as it is.** Do not extract over it, rename it, move it or take its `venv` out. It is the way back in step 6.
3. **Extract the new kit into a new, empty folder and give it its own venv.** First check the ZIP against its receipt and the SHA-256 you were told, and read `MANIFEST.txt`, as [The network kit](#the-network-kit) says. Then, in the new kit folder, with the folder of the six wheel files:

   ```bat
   transport-relay\setup-windows.bat install "C:\Users\you\transport-wheels"
   transport-relay\setup-windows.bat check
   ```

   Both must end with exit code 0, as described above. The same six files serve while the new kit's `transport-relay\requirements-windows.txt` pins the same six. If it does not, `install` refuses and you need the files that kit pins.

   **Do not copy or move the old `venv` into the new folder.** `check` cannot tell a copied venv from its own: it passed one when that was tried after the run below. But that copy's `venv\Scripts\pip.exe` still started the Python of the folder the venv was made in, and its `pyvenv.cfg` still names that folder. A copied venv reaches back into the old kit, and a moved one leaves the old kit without its venv.
4. **Check, then start the host with its kept profile.** Do not run `create`: it refuses a path that exists, and a new profile would be another host. In the new kit folder:

   ```bat
   transport-relay\relay.bat check "C:\Users\you\transport-relay" 60
   transport-relay\relay.bat start "C:\Users\you\transport-relay" 60
   ```

   `check` must end with `Checked. Nothing was opened or started.` Compare its `Transport identity:` line with the one the old kit showed, and read the listener's port. With a radio, read the USB port name and the five settings too: Windows can give the same board another port name. If `check` answers `Refused:`, the new kit does not accept this profile. Change nothing in the profile and go back as in step 6. `start` asks its question at every start, in every kit. Choose the minutes anew and type `yes` yourself: a kept profile and an earlier `yes` start nothing.
5. **Run a kept participant with `run`, never `create`.** In the new kit folder, in a window of its own:

   ```bat
   venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py run "C:\Users\you\radio-client-test" 4242 60
   ```

   It has the address it had, and `messages` lists what it had saved. Compare the addresses again in full on both sides all the same: `address` here, and after `discover on` and an announcement from each side, `peers`. The list of heard addresses is empty at every start. Reticulum can reload routes from the retained host profile, and those routes can be stale; fresh announcements and a stored route are not delivery confirmation. Do not type an unconfirmed text again: ask the other side first.
6. **To go back,** stop the new kit as in step 1. Then use the old kit folder with its own venv as before, with the same profile paths: the venv check that kit's guide gives, then `relay.bat check`, `relay.bat start` with its question, and `run`. Nothing is converted on the way there or back, and no kit promises to read what a newer kit wrote into a profile. If the old kit's `relay.bat check` or `run` refuses, stop and ask, and leave the profile as it is.

**One kit at a time.** A profile runs in one process. While one kit runs a host profile, `start` from the other kit answers `Refused: This profile is already running.` While one kit runs a participant profile, `run` from the other answers `Refused: This profile is already open or cannot be locked.` Do not get around that with a copy of a profile: that is two programs with one identity. Running the old and the new kit side by side, even with separate profiles and ports, is not part of this procedure and was not tried.

**What has been run.** One run on 30 December 2026, on one Windows 10 computer with CPython 3.11.9, without a radio, with the delivered kits `e669de53a66b` and `a8eec2c7baca`, three disposable profiles outside both kit folders and a listener on 127.0.0.1. The complete original record, including its lab failure, is kept on the project's private bench as `retained-profile-field77`; validation records are not in the public source or in the kit. The phone-Stop instruction above comes from the separate radio walkthrough, not this device-free upgrade run.

- With the old kit, installed by hand as its own guide says, two participants sent one text each way. Both were confirmed and saved once at each end. The stop of step 1 gave the three answers above.
- The new kit's `install` and `check` ended with exit code 0. `create` on the kept host profile and on a kept participant profile was refused. After these and `relay.bat check`, every file of the three profiles had the bytes it had after the old kit's stop.
- The new kit showed the same Transport identity, and after a new `yes` the participants had the same two addresses and gave exactly the same `messages` answers as before. The two refusals of "One kit at a time" came from the old kit meanwhile. One more text each way was confirmed, and the stop gave the same three answers.
- Back in the old kit folder, its files still matched its `MANIFEST.txt`, and no file of its venv had been written since its install. It accepted the profiles, showed the same identity and addresses, and listed all four saved messages exactly as the new kit had left them. The two kits hold the same program files, byte for byte, apart from the setup commands and the guides. That is why this way back worked, and it says nothing about a kit whose programs differ.
- **One thing went wrong, in the test itself.** The test program stopped halfway on an error of its own and ended the new kit's host and two participants by force, moments after their start and with no text under way. Afterwards `status` answered `Relay: stopped`, nothing listened, the saved messages were unchanged, and the next `check`, `start` and `run` worked. That is one forced end at a quiet moment, not a promise about any other.

This shows that one move, there and back, on one computer within one hour. It does not show another pair of kits, another day or computer, a session with a radio or a phone, Linux, or a person doing it alone from this page.

## 2. Create a profile

```bat
transport-relay\relay.bat create C:\Users\you\transport-relay
```

`create` refuses any path that exists. It makes the folder, a new Transport identity, and `interface.config` for you to fill in. It prints the Transport identity. That is the relay's public identifier: programs that route through the relay see it as their next hop. The identity file, `reticulum\storage\transport_identity`, is the relay itself. Back up the profile and keep it private. On Linux the folder is readable only by you, and the relay refuses it otherwise. On Windows it takes the permissions of its parent, so make it inside your own user folder.

Every other command refuses a path that is not a complete profile. Before a start, the relay also refuses a missing or damaged identity file. Reticulum would otherwise quietly make a new identity, which would be a different relay.

## 3. Choose the port

Replace `REPLACE-WITH-A-PORT` in `interface.config` with a free port from 1024 to 65535. The rest stays as it is:

```ini
[reticulum]
share_instance = no
enable_transport = yes

[interfaces]
[[Local hub]]
type = TCPServerInterface
enabled = yes
listen_ip = 127.0.0.1
listen_port = 4242
```

You may rename an interface: up to 48 letters, digits, spaces, dots, dashes or underscores. Supported shapes are this single localhost server, one guarded USB RNode, or one of each. Other interface types, extra interfaces, non-loopback listeners, other sections, discovery, remote management, mode overrides and interface access codes are refused. `check` and `start` show the reviewed settings; Reticulum receives only their canonical configuration.

### Guarded USB radio and optional local application

To prepare the radio host, replace the template with the following shape and the explicit local port/settings you reviewed. The values below are the private bench profile, not a region-wide operating recommendation. Initial radio standby is required; the guard refuses an already active radio or prepared sharing/relay role without taking it over.

```ini
[reticulum]
share_instance = no
enable_transport = yes
[interfaces]
[[RNode USB]]
type = RNodeInterface
enabled = yes
port = COM10
frequency = 915000000
bandwidth = 125000
txpower = 13
spreadingfactor = 7
codingrate = 5
[[Local application]]
type = TCPServerInterface
enabled = yes
listen_ip = 127.0.0.1
listen_port = 4242
```

On Linux use the actual `/dev/...` USB path. The localhost section is optional; without it the host has no TCP listener. USB requires the pinned pyserial 3.5 package. The guard is a separate module, `rnode_guard.py`; it does not import the desktop window toolkit or modify Messenger/mailbox behavior.

`check` and Cancel never open the radio. After explicit yes, the guard binds the reviewed USB identity, opens it once and performs read-only board/image/standby admission on that same handle before configuration. Only the selected qualified stock `f312de7d...` or corrected `9ee98534...` runtime is admitted. This is a mix-up/readback check, not cryptographic hardware authentication. Other board/image combinations remain unsupported until qualified. All five radio settings, including coding rate, must report back together with On. A lost port ends the session; it is never reopened or reconfigured automatically. Stop blocks new writes, asks Off first, verifies a fresh Off reply when reachable and closes the handle. `off_unconfirmed` or `port_lost` is a failure requiring an attended check; it is not reported as standby.

This creates a useful two-radio test topology: a TCP-only local application through the host's USB RNode to the S20's radio on the same RF profile. Android's BLE/Wi-Fi connection remains its normal KISS/RNode connection. It does not connect to the Reticulum TCP listener. The exact037ad419 host passed normal startup, forwarding and Stop in the linked hardware record. Successful host inter-interface forwarding is separate from an isolated three-radio relay hop; it is not discovery, topology repair or autonomous mesh qualification.

### Radio only: the forwarder role

Leave the listener section out and the file holds one `RNodeInterface` and nothing else. This is the host profile that the forwarder in section 5 of `docs/network-kit-field.md` needs. The commands are the same. These lines differ:

- `check` and `start` print `one guarded USB RNode on <port>` and no TCP server line. `start` asks once. After yes it claims that radio for the session. It makes no listener claim and no test bind.
- `status` prints `Interface: guarded USB RNode; no local TCP listener`, then the radio's sampled state, and `Programs connected now: 0`. It has no listener line. `Bytes through the interface` counts the radio alone.
- Stop, the end of the session and a lost radio all take the radio cleanup. The window prints `USB cleanup: <result>. No port was reopened for cleanup.`, then the reason followed by `No local listener was opened.` Exit code 0 needs `off_confirmed`. With `off_unconfirmed` or `port_lost` it is 1.
- A second `start` of the same profile, or of another profile on the same USB device, is refused.

**Synthetic readiness checkpoint.** The checks described in this paragraph used no radio. `tests/test_host_start.py` runs the host's own `check`, `start`, startup comparison, status writer and `status` on it: Cancel, Stop, the session end with both cleanup results, and a lost radio. `tests/test_host_status.py` and `tests/test_topology_status.py` cover the offline, unknown and stale cases. In all three the guard, Reticulum and its interface table are synthetic objects, and the profile names a COM port, so the first file runs on Windows only. Once, on Windows with CPython 3.11.9, the same code also ran as six separate `start` processes with those synthetic parts, beside the unchanged `check`, `status` and `stop` commands. One session was stopped by `stop` (exit code 0), one ended at its real one-minute limit (0) and one was stopped with its cleanup scripted as `off_unconfirmed` (1). Two more were refused as second owners and one was cancelled. None imported pyserial and none was force-ended.

**Not exercised by those checks.** The real guard admitting a board for this shape, Reticulum creating the radio interface with no listener beside it, Ctrl+C, and any packet repeated on the air. A forwarder that repeats on its one radio is plausible from the stack and not verified on hardware. It needs the third admitted radio and the isolated endpoints of the field guide.

## 4. Check

```bat
transport-relay\relay.bat check C:\Users\you\transport-relay 60
```

`check` reviews the profile, the interface and the session length, and prints what `start` would run. It opens no port and starts nothing. It writes nothing.

## 5. Start

```bat
transport-relay\relay.bat start C:\Users\you\transport-relay 60
```

The last number is the session length in minutes, from 1 to 1440. It is required. `start` shows the same review and says what Transport does. Only `yes` starts it. Any other answer leaves the port closed and starts nothing.

Then the relay checks the following:

- no other relay on this computer owns that address;
- no other program listens on the port.

Next it starts Reticulum with the reviewed configuration and confirms these points:

- it is a standalone instance;
- Transport is on;
- remote management and probe answers are off;
- exactly the reviewed interface(s) are present, the optional listener is on `127.0.0.1`, and any USB RNode passed its guard;
- the profile's own Transport identity is in use.

If any of these differs, the relay closes the interface again and says so.

While it runs, the relay forwards for every program that connects, by itself. Announcements are public. The contents of links and messages are encrypted between those programs. The relay cannot read them and does not check who sent them. It stores nothing for later delivery. It cannot tell whether anything was delivered or read.

It stops when one of these happens:

- the session ends;
- you press Ctrl+C;
- you run `stop`;
- the interface closes by itself.

It then closes the interface and saves Reticulum's tables, and checks that the port is free. The last line says why it stopped and whether the port was released. Exit code 0 means it stopped as asked. Exit code 1 means it was refused, could not start, or could not confirm the port free.

## 6. Connect programs

Each program uses its own Reticulum configuration folder, with one TCP client to the relay:

```ini
[reticulum]
share_instance = no
enable_transport = no

[interfaces]
[[Relay]]
type = TCPClientInterface
enabled = yes
target_host = 127.0.0.1
target_port = 4242
```

A program learns paths through the relay after the other program announces. In the tested localhost topology it sees two hops, with the relay's Transport identity as next hop. The first announcement can take a minute or more. Existing RNode clients use the radio leg of the new mixed-interface topology; their KISS/TCP connection is not a Reticulum TCP client connection.

The supplied Windows lab observed failures while normal link setup was still preparing. Its small sample does not establish a general message-failure rate. No stamp costs or validation rules are changed here. An uncertain result is not proof of non-delivery: check the recipient and use the application's reviewed same-ID retry where available, rather than automatically creating a new text. The test fixture counts its deliberate additional submissions separately; they are not production automatic resends.

## 7. Status, stop and restart

```bat
transport-relay\relay.bat status C:\Users\you\transport-relay
transport-relay\relay.bat stop C:\Users\you\transport-relay
```

`status` shows whether the relay runs and its Transport identity. While it runs, it also shows:

- the interface and the session end;
- how many programs are connected;
- the bytes through the interface;
- the age of the last host sample, and observed USB/listener interface state;
- cached path and link-table counts, including a bounded path sample's marked/expired and offline-interface entries;
- whether sampling was complete or truncated/unavailable.

Every two-second heartbeat refreshes the record even when traffic counters stay unchanged. A missing, future or more-than-ten-second-old monotonic sample reports current state as unknown instead of claiming online. The topology snapshot uses separate nonblocking RNS locks and at most 512 cached paths; a busy lock or malformed entry is reported as incomplete. It never requests or deletes a route. An online interface and a cached path are not proof of reachability, delivery or reading. `stop` asks the running relay to stop and waits up to 30 seconds. A stop requested while no relay runs is removed and never acted on later.

One profile runs in one process at a time. A second `start` of the same profile is refused before the question. Two profiles with the same port are refused after the yes, before anything opens. A restart keeps the Transport identity. Connected programs reconnect by themselves within a few seconds. Each program should announce again after a restart, so that the relay learns its path afresh.

## Diagnostics and privacy

The relay prints the following:

- its own Transport identity, the interface and the session;
- counts;
- Reticulum's warnings and errors.

It never prints keys, the addresses or identities of connected programs, or message contents. In Reticulum's log lines it shortens every hexadecimal run of 12 or more digits to its first four. Two files in the profile hold the running relay's state: `status` holds only the counts above, and `lock` marks the profile as in use. Reticulum keeps its own tables under `reticulum\storage`. These include the paths and public keys of the programs that announced through the relay. Keep the profile private.

## Limits

- **One USB radio and at most one local listener.** The listener accepts only programs on this computer. No LAN listener, second radio or hidden interface is offered.
- **Bounded radio qualification.** The linked attended S20/Windows results cover the exact named guard, board/image subset, RF profile and ordinary startup/forwarding/Stop. They do not prove radio range, an alternative RF route, reboot/USB-loss recovery or every later change. Automatic Transport traffic consumes airtime; review the profile and finite session. The new status reporting remains observational and never weakens guard admission or authorizes automatic reopen.
- **Windows port reuse.** Pinned Reticulum opens its TCP server with address reuse. On Windows that lets a second server bind a port that is already listening. The relay therefore claims the address with a lock file in the temporary folder, and test-binds the port exclusively before Reticulum starts. A program that binds the port between that test and Reticulum's own bind is not detected.
- **What has been tested.** The [tests](#tests) cover this computer only. Data through the relay does not show any of these:
  - radio range;
  - a necessary radio hop;
  - discovery or repair after a change of topology;
  - behavior with many programs or over long sessions;
  - native Linux;
  - an autonomous mesh.

## Tests

```sh
python -IB transport-relay/tests/test_relay.py
```

Run it with Python and the pinned rns 1.6.2 and lxmf 0.9.4. It uses disposable identities, temporary folders and 127.0.0.1 only. It checks the following:

- the configuration rules;
- that `check` and a cancelled `start` open no socket and write only the profile's lock;
- refusals before the question;
- duplicate ownership.

It then runs one relay through its own command line with two separate endpoint processes, `tests/endpoint.py`. Each uses the pinned RNS and LXMF and has one TCP client. They use Messenger's LXMF router class. They exchange signed LXMF messages in both directions through the relay, at two hops with the relay's Transport identity as next hop. The test then covers stop, one restart with the same identity and a second exchange, and a last start that ends with its one-minute session. A message that LXMF gives up on after its five attempts is sent again, at most three times, and the evidence counts every send. Announcements use Reticulum's production proof of work, so the run can take ten minutes or more.

```sh
python -IB transport-relay/tests/test_kit.py
```

This one checks the [network kit](#the-network-kit) recipe and needs git and the repository's history, and no package. It builds the kit of the current commit twice into temporary folders and checks that both are the same bytes, that the zip holds exactly the listed files as committed, with their modes and the manifest's hashes, that files in a working tree or index never enter, and that an existing zip or receipt, a short or unknown commit ID, and a commit without one of the files write nothing. It starts no program of the kit.

## Troubleshooting

- **"port ... is in use by another program"**: choose another port in `interface.config`.
- **"port ... is still held"** after a stop: another program may be listening on it, or the system has not closed it yet. Wait a minute and check again before the next start.
- **Exit code 255 with a Reticulum error about the interface**: Reticulum could not open the port, typically because another program took it during the start. Nothing else was opened. Start again.
