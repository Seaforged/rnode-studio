# Export a Transport host radio configuration

Studio can write the `interface.config` of the separate [Transport relay](../../transport-relay/README.md) for one RNode on USB. The export is optional and is a file only. It sends nothing to the board, changes no radio setting, and is not a radio test or a permission to transmit. You can also write the file by hand: see [The file](#the-file).

The Transport host is its own role. Three other things have similar names and are not changed by this export:

| Role | What it does | How Studio sets it up |
|---|---|---|
| **Transport host** | A computer runs Reticulum Transport and forwards between its interfaces, in both directions. | This export. |
| Messenger Direct, mailbox operator | One radio for one program, with Transport off. | **Export for → Messenger Direct USB** in the same tab. See [Export a radio profile](../README.md#export-a-radio-profile-for-messenger-or-the-mailbox-operator). |
| Fixed relay (firmware) | The board forwards one route of GPS reports in one direction, without a computer. | **Advanced → GPS → Fixed relay**. See the [GPS guide](../gps_share.md). |
| LXMF mailbox | The operator keeps messages for listed recipients. | Its own [guide](../../mailbox-operator/README.md). |

## Before you start

- Use a Transport relay version that accepts a USB RNode. An earlier version accepts only a local listener. It refuses this file and starts nothing.
- Connect the RNode that the host will use to Studio over USB, and wait until Studio shows its serial.
- Know the port name the host computer gives this RNode. A browser cannot read port names, so you type it:
  - Windows: `COM5`, as Device Manager shows it.
  - Linux: a path under `/dev`, such as a name under `/dev/serial/by-id`.
- Stop or clear any Battery sharing or Fixed relay session on this board. Studio refuses the review while one is prepared or may be active.

## Steps

1. Open **Advanced → RNS Config** and expand **Transport host export**.
2. Tick **Export for the separate Transport host role**.
3. Type the USB port.
4. Optional: tick **Add a local application listener on 127.0.0.1** and type a free port from 1024 to 65535. One program on the same computer can then connect to the host. Other computers cannot. Leave it unticked for a host that only forwards between other radios: see [Without a listener](#without-a-listener).
5. Choose **Review host export**. Studio either lists what must change first, or shows the review.
6. Read the review. It names the role, the board it was reviewed with, the USB port, every radio value, the airtime limits, where the radio values came from, and the listener. Below it is the exact text of the file.
7. Choose **Copy** or **Download interface.config**. Choose **Cancel** to export nothing.
8. Put the file in the Transport relay profile as `interface.config`, replacing the one that `create` made. Then run the relay's own `check`.
9. Disconnect Studio before the host opens the port.

The review ends when anything it covers changes: the board, its session, a radio value or an entry in the card. Copy and Download check this again when you press them, and export nothing if something changed. Review again.

## What Studio refuses

Studio corrects nothing for you. It names each item and where to change it.

- **No identified board.** The simulator, a board without a valid locked identity, and a board that needs **Poll Device** are refused.
- **A port that is not a local serial port.** Bluetooth, WiFi and network addresses are refused.
- **Unknown radio values.** Each of frequency, bandwidth, spreading factor, coding rate and TX power must come from the board's report or from what you typed in **Advanced → Radio & TNC**. Studio's own defaults are not exported.
- **Values the board no longer reports.** If the board reports other values than the page shows, poll it first.
- **Values outside the profile limits.** These are the limits of Linux Messenger's USB profile:
  - frequency 863 to 870 MHz or 902 to 928 MHz;
  - bandwidth 125000, 250000 or 500000 Hz;
  - spreading factor 7 to 12;
  - coding rate 4/5 to 4/8;
  - TX power 13 or 14 dBm.
- **An airtime limit the radio driver cannot send exactly.** Studio suggests the nearest values.
- **A listener port outside 1024 to 65535.**

An airtime limit is written only when Studio knows it. Otherwise the review says the file does not set one.

A typed radio value is exported as typed, and the review says which values are typed and not applied to the board. Exporting does not apply them.

## The file

```ini
[reticulum]
share_instance = no
enable_transport = yes
[interfaces]
[[RNode on USB]]
type = RNodeInterface
enabled = yes
port = COM5
frequency = 915000000
bandwidth = 125000
txpower = 14
spreadingfactor = 8
codingrate = 5
[[Local hub]]
type = TCPServerInterface
enabled = yes
listen_ip = 127.0.0.1
listen_port = 4242
```

Without the listener, the file ends after the radio's lines. `airtime_limit_short` and `airtime_limit_long` follow `codingrate` when Studio knows them.

The file holds nothing else: no Bluetooth or WiFi address of the RNode, no listener for other computers, no interface access code, no interface mode, no discovery, no shared instance and no second radio. The band and power that are legal where you are remain your responsibility. `frequency`, `bandwidth`, `spreadingfactor` and `codingrate` must be the same on every radio that should hear this one.

## What happens at the host's start

Nothing happens until you start the Transport relay yourself and answer yes. The relay then checks the file again by itself, opens the USB port and sets the radio to the values in the file.

From then on the host transmits by itself, without asking again, until its session ends or you stop it. It repeats the announcements it hears. It forwards path requests, link requests and packets between the radio and the program on its local listener. A Transport node on one radio channel repeats announcements on that channel, so its airtime adds to the channel's.

### Without a listener

A file without a listener makes a host whose one interface is the radio. That is the forwarder role: a host that stands between two other radios.

- The review says **Local application listener: none**, and the file ends after the radio's lines. Studio adds no listener and no other interface by itself.
- The host accepts this file as it is. Its `check` names one guarded USB RNode and no TCP server, and after a session it says that no local listener was opened.
- No program on the host computer can connect to this host. The network kit's test participant needs a host with a listener.
- Whatever this host forwards leaves on the same radio and channel it arrived on. Reticulum is written to do that. **A radio-only host forwarding on real radios has not been shown.** It needs a third radio. The Network kit field guide, `docs/network-kit-field.md`, describes that check in its section 5.

## Limits

- Studio checks the file's shape and values. It does not check that the port name is right, or that the board on that port at the host's start is the board you reviewed. The host checks the board when it starts. A USB serial number is not a cryptographic identity.
- An exported file shows no radio range, no delivery and no working route. Only a run on real radios shows those.
- The checks behind this guide used a simulated board in a browser. One of them gives a file without a listener, with a Windows port name, to the host's own review, which accepts it without changing a byte. No host was started. They are not a hardware result.
