# Seaforged RNode Studio

Configure and inspect RNodes, display opted-in GPS reports, and exchange direct text messages over Reticulum. This independent project includes the browser-based **Studio** configurator, the **Messenger** clients and a **Heltec V4 PA R2** firmware build.

**[Studio and Linux alpha 6](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha6)** · [Android alpha 4](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha4) · [Firmware review package](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha3) · [Test status](TESTING.md) · [Licenses](THIRD_PARTY.md)

**RNode Messenger alpha 78 is a candidate, not yet a download.** It is one Android app, one APK with the package `org.seaforged.rnode.messenger`, for direct text and an explicit manual mailbox. Its qualification is pending. The [release guide](docs/releases/android-alpha78.md) says what it does and how it updates an installed Messenger. [Qualification and limits](docs/releases/android-alpha78-qualification.md) says what has and has not been shown.

**Following a guide with radios?** The [field quick start](docs/field-quickstart.md) takes an operator and a phone user from identifying the radios to a checked message and a safe stop. The [network quick start](docs/network-quickstart.md) then adds a Transport host on a computer, discovered addresses, one route lookup and a status reading. Both were written for, and tested with, the earlier private builds Direct 68 and Private 77. Alpha 78 has their controls in one app and has not been through either page on radios.

For separately extracted Windows network and Studio kits, use the [network kit quick start](docs/network-kit-quickstart.md). It covers the kit-local Python environment, offline Windows dependency lock, radio ownership and normal shutdown without a source checkout.

## Which build are you holding

| | What it is | Where it comes from |
|---|---|---|
| **Public alphas** | Studio and Linux alpha 6, Android alpha 4 and the `3c2ec00` firmware review package | The links above. They have none of the newer controls described below |
| **RNode Messenger alpha 78, candidate** | One Android app with direct text, manual **Leave a message** and **Check mailbox**, a list of discovered addresses and a route lookup for one address. Package `org.seaforged.rnode.messenger`, version code 78. The build names its full-feature mode `private`. That is a build-mode name, not a second app. It is meant to update an installed Messenger in place | Not published. Build it from this source with the [Android guide](android/README.md#build-and-inspect). Its [qualification](docs/releases/android-alpha78-qualification.md) is pending |
| **Earlier private builds** | Android Direct 68 for attended text. It stays the default build and is not offered as a second app. Android Private 77, separately packaged as Mailbox Lab, adds a manual mailbox, a list of discovered addresses and a route lookup for one address. It stays installed where it is, and nothing moves from it to alpha 78. Linux Messenger Direct 67.2 and Private 69.2 are built and checked, but not yet installed on a native Linux system. A mailbox operator kit, a Transport host kit and the Studio snapshot `RNode-Studio-phase5-discovery-e35a7ba6387c-private` go with them | The person who built your copy. There is no public download |
| **Private firmware on one bench board** | A corrected Heltec V4 PA R2 build that passed Bluetooth recovery, Wi-Fi socket recovery and full Wi-Fi rejoin trials on board 5653 | Not offered. It is not an upgrade for other boards. See [candidate firmware](studio/docs/candidate-firmware.md) |

The Android, Linux and Studio guides describe this source, not the public downloads. Building it does not reproduce the tested files, even where the version number is the same. The [quick start](docs/field-quickstart.md#what-has-been-tested) lists what was tested, with which files.

## Choose a download

**This section covers the public test builds only.** Saved messages, background sessions, Wi-Fi approval, the mailbox and Linux's Reconnect button are absent from Android Alpha 4 and Linux Alpha 6.

Alpha 6 updates Studio and Linux Messenger. Under **Advanced → GPS → Network map**, use **Label boards on this map** to associate a four-character board label with a trusted peer for the current receiver session. Verify the full peer identity first. Choose two sources to estimate their horizontal separation while both fixes are under five seconds old. GPS distance cannot predict radio coverage.

Linux Messenger shows the local stamp wait after you request an announcement. **Interface online** means a local interface is available. **Local stamp ready** means Reticulum has a stamp for this destination. Confirm actual delivery on the receiving client. The Android APK remains at alpha 4 and the 3c2ec00 firmware review ZIP remains at alpha 3.

**Android testing update.** A Galaxy S20 and a Windows test peer exchanged signed LXMF text and replies over LoRa using two RNodes. The phone connected by Bluetooth LE in one trial and direct Wi-Fi in the other. Both trials used prepared profiles. See the [physical test record](TESTING.md#physical-android-result) for scope and limitations.

| Goal | Download | First step |
| --- | --- | --- |
| Send and receive text on Android | Messenger APK, Android 8.0 or later, arm64-v8a or x86_64 | [Choose paired Bluetooth LE, direct RNode Wi-Fi or a Reticulum TCP server](android/README.md). |
| Send and receive text on Linux | Messenger DEB or RPM | [Install on a graphical desktop](linux/README.md). Use a Reticulum TCP server or your own dedicated Reticulum profile, including a serial RNode interface. |
| Configure a radio, follow its screen or view the GPS map | Studio ZIP | [Extract and start Studio](studio/README.md). Python 3.11 and desktop Chrome are the reference setup. Start with the virtual device. |
| Inspect custom firmware and check compatibility | R2 3c2ec00 review ZIP | [Read the target and recovery requirements](firmware/README.md). This is an application for a previously provisioned R2 with the correct layout. Exclude R8 and unverified targets. |

Compare downloads with the matching **.sha256** file or **SHA256SUMS.txt** from the same release. The APK is signed with a development key. The DEB and RPM are unsigned. Treat every download as test software. A checksum checks file integrity and does not independently verify the publisher.

## First exchange with the public downloads

1. Start two clients with different test profiles on the same reachable Reticulum network. On Android, select either RNode mode and use **Prepare offline** before the first connection. Once the stamp is saved, close and reopen Messenger. A Reticulum TCP server and a raw RNode Wi-Fi socket speak different protocols. Only one application should control a given radio.
2. Verify the full 32-digit hexadecimal LXMF delivery addresses with the other operator. The short OLED name identifies hardware and cannot serve as a recipient address.
3. Choose **Announce** on both clients when ready to share the display names and addresses. First-time stamp generation may take several minutes. If a path is missing, wait for the other announcement and retry.
4. Send a short, non-sensitive message and check the text on the receiving client. Reply in the other direction. A delivery receipt is a protocol acknowledgement. It does not establish that someone read or retained the message.

Keep both clients open during the exchange. These downloads have no background delivery and no mailbox. Messenger does not transmit GPS positions. Studio handles opt-in GPS sharing separately.

**In any build, keep Messenger open for important exchanges.** Delivery to a sleeping phone is not established. In December trials with private Alphas 25 to 28, a Galaxy S20 on Optimized battery settings [missed texts sent while its screen was off](TESTING.md#original-alpha-25-wi-fi-with-optimized-battery-settings-22-december-2026). **Unrestricted** [improved this in one comparison](TESTING.md#android-alpha-24-on-battery-22-december-2026) and guarantees nothing. Later private trials [fetched a waiting mailbox message by hand after deep sleep](TESTING.md#repeat-with-manual-retrieval-after-natural-deep-doze). The current builds have not repeated the sleep trials. After any sleep, check the conversation with your contact before resending.

Each profile keeps an identity and up to 200 recent messages on the device. Protect that data and use a fresh test profile. Never put private identities, device backups, coordinates or personal message logs in a public issue.

### First contact in Messenger

Messenger sends direct LXMF text and accepts signed direct and opportunistic text up to 2,048 UTF-8 bytes. If a sender's identity is unknown, the receiver holds the envelope in memory for up to 15 minutes. Ask the **sender** to announce while the receiver stays open. Only verified text enters the inbox. Ordinary Reticulum path requests can elicit an automatic response. Messenger supplies your display name on explicit announcements.

The hold queue allows up to eight envelopes per source and 32 in total, each up to 8 KiB. Closing the process clears the queue. Expiry or a full queue can require resending. LXMF can retain a message ID even if the inbox never accepted its text. A protocol receipt alone does not confirm inbox acceptance.

## Displays, location and relaying

Studio polls the active connected device's screen buffers on supported firmware. It displays a sampled preview. A separate [GPS receiver and enrollment workflow](studio/gps_share.md) plots the local fix and reports from approved senders. You cannot enumerate the live location of every network member. Battery sharing and configured forwarding are opt-in firmware features. They do not establish general autonomous mesh routing. A separate [Transport host](transport-relay/README.md) can forward Reticulum traffic between one USB RNode and a program on the same computer, for a session you start and stop yourself. It is not that firmware relay, not a mailbox and not a mesh. The [network quick start](docs/network-quickstart.md) walks through it.

**64 approved identities is the roster limit. Capacity with 64 active radios is theoretical and unverified.** In a local [software test](tests/map_burst.py), Studio accepted signed, encrypted reports from 64 synthetic identities, drew 64 distinct markers in Chrome and expired them. This test uses prepared packets and no radios. Earlier RF testing covered two physical GPS senders in the same room. Relay coverage with an isolated direct path remains unverified.

## Build and contribute

Use the [Android](android/README.md), [Linux](linux/README.md) and [firmware](firmware/README.md) build guides. See [TESTING.md](TESTING.md) for software tests and the physical acceptance plan. The [mailbox operator guide](mailbox-operator/README.md) and the [Transport relay guide](transport-relay/README.md) cover their kits. The [alpha 78 release guide](docs/releases/android-alpha78.md#release-checklist) has the release checklist.

To package the current committed **private Studio snapshot**, run `python -IB tools/package_studio.py --development HEAD out` from the repository root with Python 3.11 and a fresh output directory. The [Studio guide](studio/README.md) explains its commit-bound name, provenance and SHA-256 receipt. To build the separate **Transport network kit**, run `python -IB transport-relay/kit.py out FULL_COMMIT`; see the [kit guide](transport-relay/README.md#the-network-kit). These source ZIPs contain no dependencies, identities or profiles. Extracted-kit clean installation and radio qualification are separate gates.

The historical Studio modes retain their original pins: `--private` packages the `06ed8e1` candidate, and the default mode packages Alpha 6 from its release source. They refuse this checkout's newer Studio files. The earlier `phase5-discovery` snapshot remains identified by its original record, which is kept on the project's private bench and is not part of this source; the new recipe does not replace its bytes.

Original Seaforged application code is [MIT licensed](LICENSE). The RNode firmware derivative remains GPL-3.0-or-later. RNS and LXMF retain the Reticulum License, which includes use restrictions. Read the [component notices](THIRD_PARTY.md) before redistributing.
