# Private mailbox operator

The mailbox operator runs one private LXMF propagation node, a mailbox, on one RNode. It keeps delayed messages for the people who asked you to, and for nobody else. It is not a public service. Nobody can enroll: you list each person it serves.

This is a private development kit. It runs in the foreground of a terminal and installs no service. It has run with real RNodes on Windows in a few short trials. Real radios on Linux and native Debian and RHEL installs are not qualified. See [What has been tested](#what-has-been-tested).

**First time?** The [field quick start](../docs/field-quickstart.md) covers the whole exchange, with the sender and recipient. It and the other linked pages are in the source repository, not in the kit.

## 1. Prerequisites

- Python 3.9 or later with its Tk module. Python from python.org on Windows includes Tk. On Debian or Ubuntu install `python3`, `python3-venv`, `python3-tk` and `python3-cryptography`.
- The three packages pinned in `linux/requirements.txt`: rns 1.6.2, lxmf 0.9.4 and pyserial 3.5.
- One RNode with a USB cable, and RNode Studio disconnected from it.

Extract the kit, compare its SHA-256 with the one its builder gave you, and make the kit's own venv inside the extracted folder. The launchers use that venv. They never download or install anything.

On Linux:

```sh
cd rnode-mailbox-operator-dev-<id>
python3 -m venv --system-site-packages venv
venv/bin/python -m pip install --no-deps --require-hashes -r linux/requirements.txt
```

On Windows:

```bat
cd rnode-mailbox-operator-dev-<id>
py -m venv venv
venv\Scripts\python.exe -m pip install --no-deps --require-hashes -r linux\requirements.txt
```

pip fetches exactly the pinned files, or takes them from a folder you name with `--no-index --find-links FOLDER`. Without the `cryptography` package, as on Windows here, Reticulum uses its own slower built-in implementation. If anything is missing, the operator names it and changes nothing.

The commands below are written for Linux, run from the kit folder: `sh mailbox-operator/operator.sh COMMAND PROFILE`. On Windows write `mailbox-operator\operator.bat COMMAND PROFILE`. PROFILE is always an absolute path.

## 2. Create a new profile

```sh
sh mailbox-operator/operator.sh create /home/you/mailbox-operator
```

`create` refuses any path that exists, so it never reuses or overwrites a profile. It makes the folder, a new identity, an empty store, and two files to fill in: `radio.config` and `recipients`. On Linux the folder is readable only by you, and the operator refuses it otherwise. On Windows it takes the permissions of its parent, so make it inside your own user folder.

Every other command refuses a path that is not a complete profile. None of them ever makes an identity, so a mistyped path never becomes a new operator.

## 3. Verify the recipients and the propagation address

Write each delivery address in `recipients`, one per line: 32 digits, for each person who asked you to keep their mail, at most 64. Compare all 32 digits with them in person or over a channel you already trust. Lines starting with `#` are ignored. The operator does not start while the file lists nobody. Changes take effect at the next start.

`create` and `status` print the operator's propagation address. Give it to each recipient and sender the same careful way.

## 4. Edit radio.config

Replace the port and the five radio values, or [export the whole file from Studio](../studio/README.md#export-a-radio-profile-for-messenger-or-the-mailbox-operator) and put it in place of this one. Frequency, bandwidth, spreading factor and coding rate must be the same as on every client's radio. A complete file:

```ini
[reticulum]
share_instance = no
enable_transport = no

[interfaces]
[[RNode]]
type = RNodeInterface
enabled = yes
port = /dev/serial/by-id/usb-REPLACE
frequency = 868000000
bandwidth = 125000
txpower = 14
spreadingfactor = 8
codingrate = 5
```

The port values:
- On Windows, `port` is the RNode's COM port as Device Manager shows it, from `COM1` to `COM999`.
- On Linux it is the RNode's name under `/dev/serial/by-id/`.

The accepted radio values:
- frequency within 863–870 MHz or 902–928 MHz;
- bandwidth 125000, 250000 or 500000 Hz;
- spreading factor 7–12;
- coding rate 5–8;
- power 13 or 14 dBm.

The band, power and duty cycle that are legal where you are remain your responsibility. The rules are Linux Messenger's for an RNode on USB ([linux/README.md](../linux/README.md)). A refusal names the line.

## 5. Start

```sh
sh mailbox-operator/operator.sh start /home/you/mailbox-operator
```

`start` checks the profile, the recipients and `radio.config`. Then it shows:
- the port and the radio values;
- the propagation address, how many recipients are listed and how many envelopes are stored;
- what the operator will transmit.

Type `yes` to bring the radio online. Anything else, or no answer, starts nothing and does not open the port.

The radio gets one attempt. If it does not come online, the operator says what the radio did, stops and does not try again. At startup it asks LXMF to queue one propagation announcement around 20 seconds later. First-time stamp preparation and the radio's announce queue can delay emission for minutes. A request proves neither that the announcement was aired nor that a client heard it. The operator also answers path requests for that address. It does not peer with other nodes or forward anyone else's traffic.

`Operator running` means that the radio came online, not that the first announcement is ready. The operator's window and `status` then follow its preparation:

| `Announcement preparation:` | Meaning | Next |
|---|---|---|
| `waiting to begin` | LXMF has not passed the request on yet, or other work is ahead of it | Wait |
| `preparing for 3 min` | This computer is computing the stamp that Reticulum puts on the announcement. A new profile needs this once, and it can take minutes | Wait. The operator announces by itself afterwards |
| `prepared` | The stamp is ready, now or from an earlier run. This is local work. It does not show that an announcement was sent or heard, or that a client has a route | Allow a few minutes. If a client still has not heard the operator, [announce again](#6-request-an-announcement-for-a-late-recipient) |
| `not available` | The work failed or never began | Read any error in the operator's window, then run `announce` once |
| `not reported` | Only in `status`: the operator is waiting for its `yes`, starting or stopping | Look at its window |

Before a sender's or recipient's first try, wait for `prepared` and let their Messenger hear an announcement while it is online.

## 6. Request an announcement for a late recipient

A recipient whose Messenger was not listening at start did not hear that announcement. Once their Messenger is running on a radio with the same settings, ask the running operator to announce again:

```sh
sh mailbox-operator/operator.sh announce /home/you/mailbox-operator
```

| Reply | Meaning |
|---|---|
| `Announcement requested` | The operator passed the request to LXMF to queue around 20 seconds later. First-time stamp preparation and the radio's announce queue can delay emission for minutes. This proves neither that it aired nor that anyone heard it |
| `The request is waiting` | The operator requests at most one announcement every 60 seconds, counting the one at start. It requests this one when that time has passed, and its own window shows `Announcement requested` |
| `An announcement request is already waiting` | You asked again while one waits. Nothing is added |
| A profile that is not running | Refused |

If the announcement is still being prepared, the reply says so. Wait instead of asking again: the operator announces when it is ready.

`announce` never starts or reopens the radio, changes the recipients or makes an identity. Stop and the next start discard a request that was not yet made.

## 7. Status and stop

```sh
sh mailbox-operator/operator.sh status /home/you/mailbox-operator
sh mailbox-operator/operator.sh stop /home/you/mailbox-operator
```

`status` shows whether the operator runs, its propagation address, the counts of stored and set-aside envelopes, and the [announcement preparation](#5-start) of the operator that runs now. A stopped operator has none, even if an earlier one was prepared.

`stop`, or Ctrl+C in the operator's window, does two things: it saves what LXMF remembers, and it asks the radio to switch off. The operator's last line says whether that request could be written. A board with its own battery may stay on if it could not, so check standby on the board.

On Windows, prefer `stop` from a second window. After Ctrl+C, cmd may ask `Terminate batch job (Y/N)?` once the operator has finished. Either answer is fine.

If the radio's serial port is lost while running, the operator stops by itself and says so. It never opens the port again by itself.

## 8. Keep, back up and restart

The profile is the operator. The `identity` file is its address: anyone with a copy can run an operator with your address, so keep backups private. To back it up, stop the operator and copy the whole folder. Never run two copies of one profile at once. The operator refuses a second start on the same folder, but it cannot detect a copy.

Run `start` again with the same profile to restart. It keeps the same identity and address and serves the same stored envelopes. At each start, any stored file that is not the envelope its name says is moved to `lxmf/set-aside` and never served.

## 9. Manual retrieval

Each recipient checks the mailbox by hand in Messenger's Private build, with this propagation address. Only listed recipients can list and download, and each sees only their own mail.

A check that does not ask for removal leaves the stored copy, so a second check finds the same message, and Messenger keeps one saved copy. When a recipient's Messenger asks the operator to delete what it has saved, the operator deletes it. Otherwise LXMF deletes an envelope 30 days after it arrived.

## What senders and recipients see

These are three separate facts:

- **Packet acknowledgment.** A short message, up to about 80 characters, goes as one packet. This operator acknowledges it only after the exact envelope is in its store and flushed to disk. The sender sees **Accepted** on Android, or "The node acknowledged the packet" on Linux.
  - Messenger cannot tell which software a node runs, so it still says storage is unconfirmed.
  - A stock lxmd node acknowledges even when its write failed.
- **Transferred.** A longer message, such as an ordinary 200-character one, goes as a transfer. Reticulum confirms the transfer before the operator sees the bytes, so **Transferred** says nothing about storage. The sender's Messenger keeps its local original and its warning until the sender resolves them. If the operator cannot store the envelope, it closes the link. Over a slow radio, the sender may not see that close.
- **Recipient delivery.** No sender result says the recipient has the message. Only the recipient can say what arrived.

## What it keeps

- `lxmf/messagestore`: one file per stored envelope, encrypted by the sender's client for the recipient.
  - The operator can see each envelope's recipient address, arrival time and size. It cannot read the message.
  - It keeps at most 1,000 envelopes of at most 16,000 bytes each. A full store refuses new mail and never drops stored mail.
- `lxmf/set-aside`: files moved out of the store because they were damaged, partly written or not envelopes. A file that cannot be moved there is deleted instead.
- The IDs of envelopes it has seen. While LXMF remembers an ID, a retry of an envelope that was removed, expired or set aside is neither stored nor acknowledged.
- `reticulum/`: the reviewed radio configuration, written at each start, and Reticulum's own state.

## What has been tested

**With real radios, on Windows.** An operator on one RNode, a Galaxy S20 with Private 74 on the other, both at 915 MHz. Earlier receiver trials used a Windows sender and left one matching saved copy on the phone. Native Private 74 sender trials now also used the S20 to leave a message for an offline Windows control recipient. Each direction was checked without removal and ended with both boards in standby.

| Date and operator | Phone link | What it showed |
|---|---|---|
| Source `6d4b4f16`, before the kit existed | Bluetooth, then Wi-Fi | Two trials. A 200-byte message, sent while the phone was disconnected, survived an operator restart and was fetched twice. The sender saw **Transferred**, with storage unconfirmed |
| 29 December, kit `ed8654551c10` | Wi-Fi | The kit's `create`, `start`, `announce` and `stop`, with a `radio.config` exported by Studio's simulator. The phone had missed the first announcement and could fetch after one `announce`. This run matched the sender and a test text, but had not kept the original text for comparison |
| 29 December, same kit | Bluetooth | The same steps, with the exact text. Another run repeated them after the phone's board restarted once |
| 29 December, kit operator, with corrected private firmware on the phone's board | Bluetooth, then Wi-Fi | The same steps with the exact text, in one run each. The phone recovered by itself from one board restart on Bluetooth and one dropped connection on Wi-Fi |
| 29 December, same kit operator and corrected private firmware | Full Wi-Fi loss and rejoin | One S20 Wi-Fi off/on cycle kept the same app process and identity but required fresh network approval. Cancel kept the board in standby; approval then one `announce` enabled two exact fetches with one saved copy. The run took 576 seconds |
| 29 December, same actual kit and corrected firmware | Native Private 74 sender over Bluetooth and Wi-Fi | One Accepted phone deposit per transport; one actual operator envelope survived graceful restart; two fetches verified the exact sender/text and one saved mailbox copy on the Windows control recipient |

Two Bluetooth starts failed before the first Bluetooth pass. The cause is not known.

**In simulation.** The kit's launchers ran in an offline Linux lab against a simulated RNode: refusals, start, announce, status, stop, Ctrl+C, and a restart with the same store. `tests/test_mailbox_proof.py` checks the acknowledgment rules.

**Not shown:** real radios on Linux, native Debian or RHEL installation, the announcement preparation lines with a real radio, delivery while a phone sleeps, more than two radios, or a first-time operator working alone. RNode Messenger alpha 78 has not been run with this operator: its [qualification is pending](../docs/releases/android-alpha78-qualification.md). The records behind the table are kept on the project's private bench, not in the public source. A kit built from another commit is a different file. Its version of these commands has not been through these trials.
