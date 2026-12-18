# Seaforged RNode Studio

Configure and inspect RNodes, display opted-in GPS reports, and exchange direct text messages over Reticulum. This independent project includes the browser-based **Studio** configurator, the **Messenger** clients and a **Heltec V4 PA R2** firmware build.

**[Studio and Linux alpha 6](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha6)** · [Android alpha 4](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha4) · [Firmware review package](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha3) · [Test status](TESTING.md) · [Licenses](THIRD_PARTY.md)

## Choose a download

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

## First exchange

1. Start two clients with different test profiles on the same reachable Reticulum network. On Android, select either RNode mode and use **Prepare offline** before the first connection. Once the stamp is saved, close and reopen Messenger. A Reticulum TCP server and a raw RNode Wi-Fi socket speak different protocols. Only one application should control a given radio.
2. Verify the full 32-digit hexadecimal LXMF delivery addresses with the other operator. The short OLED name identifies hardware and cannot serve as a recipient address.
3. Choose **Announce** on both clients when ready to share the display names and addresses. First-time stamp generation may take several minutes. If a path is missing, wait for the other announcement and retry.
4. Send a short, non-sensitive message and check the text on the receiving client. Reply in the other direction. A delivery receipt is a protocol acknowledgement. It does not establish that someone read or retained the message.

Keep both clients open. There is no offline propagation inbox, automatic GPS transmission or Android background delivery service. Each profile keeps an identity and up to 200 recent messages on the device. Protect that data and use a fresh test profile. Never put private identities, device backups, coordinates or personal message logs in a public issue.

### First contact in Messenger

Messenger sends direct LXMF text and accepts signed direct and opportunistic text up to 2,048 UTF-8 bytes. If a sender's identity is unknown, the receiver holds the envelope in memory for up to 15 minutes. Ask the **sender** to announce while the receiver stays open. Only verified text enters the inbox. Ordinary Reticulum path requests can elicit an automatic response. Messenger supplies your display name on explicit announcements.

The hold queue allows up to eight envelopes per source and 32 in total, each up to 8 KiB. Closing the process clears the queue. Expiry or a full queue can require resending. LXMF can retain a message ID even if the inbox never accepted its text. A protocol receipt alone does not confirm inbox acceptance.

## Displays, location and relaying

Studio polls the active connected device's screen buffers on supported firmware. It displays a sampled preview. A separate [GPS receiver and enrollment workflow](studio/gps_share.md) plots the local fix and reports from approved senders. You cannot enumerate the live location of every network member. Battery sharing and configured forwarding are opt-in firmware features. They do not establish general autonomous mesh routing.

**64 approved identities is the roster limit. Capacity with 64 active radios is theoretical and unverified.** In a local [software test](tests/map_burst.py), Studio accepted signed, encrypted reports from 64 synthetic identities, drew 64 distinct markers in Chrome and expired them. This test uses prepared packets and no radios. Earlier RF testing covered two physical GPS senders in the same room. Relay coverage with an isolated direct path remains unverified.

## Build and contribute

Use the [Android](android/README.md), [Linux](linux/README.md) and [firmware](firmware/README.md) build guides. To package Studio from the repository root, run `python -IB tools/package_studio.py out` with a new output directory. See [TESTING.md](TESTING.md) for software tests and the physical acceptance plan.

Original Seaforged application code is [MIT licensed](LICENSE). The RNode firmware derivative remains GPL-3.0-or-later. RNS and LXMF retain the Reticulum License, which includes use restrictions. Read the [component notices](THIRD_PARTY.md) before redistributing.
