# RNode Messenger alpha 78: qualification and limits

**State: candidate. Qualification pending.** As of 30 December 2026 nothing on this page is a radio result for alpha 78, and alpha 78 is not a published download.

RNode Messenger alpha 78 is one Android app: one APK, application ID `org.seaforged.rnode.messenger`, version code 78, version name `0.1.0-alpha78`. The [release guide](android-alpha78.md) says what it does, how it updates an installed Messenger and which gates come before a release. This page says what has been shown, with which files, and what has not.

Three words are kept apart here:

- **Implemented** means that it is in this source. It says nothing about a built file.
- **Qualified** means that a named, unchanged file passed a recorded check.
- **Pending** means that the check has not passed. A pending gate is not a result.

## Alpha 78 itself

| Gate | State | What is recorded |
|---|---|---|
| Source for one full-feature app on the normal package at version 78 | Implemented | In this source. The Android [build recipe](../../android/README.md#build-and-inspect) names the build mode |
| The release APK: built from the public commit, with its package check, signature, alignment and SHA-256 | **Pending** | Nothing yet for the public commit |
| Signer | Recorded, and no more than this | The project compared the certificate of the existing public Android APK with the signer that this candidate reuses. They match. No new key was chosen, no decision on signing custody was made and no change of signing key was tested |
| Update in place on a phone and isolated USB exchange | **Passed for the private-built candidate APK only** | On one Galaxy S20, Direct 68 updated in place to alpha 78. The same address and four exact original saved rows were checked before and after one synthetic PC text and one phone reply, with a confirmed send and a signature-valid received reply over isolated localhost TCP/USB. Mailbox review and Cancel passed without a fetch. Normal Stop, temporary forwarding cleanup and the unchanged separate Lab 77 were checked. Original incomplete controller observations were retained. This is sampled history retention, not a comparison of the entire database, and not RF or mailbox-operator proof |
| One signed direct text each way with alpha 78, over Bluetooth and over Wi-Fi | **Pending** | Nothing yet |
| **Leave a message** and **Check mailbox** with alpha 78 on radios, with a mailbox operator | **Pending** | Nothing yet |
| The published download compared with the tested SHA-256 | **Pending** | Nothing is published |

This table is the qualification snapshot at the public source cut. A row changes only when a sealed result for the exact file exists. Until then, read every pending row as not shown. The private-built USB candidate was built from commit `bfefed2c74111a4e0b278a2fc21a32b3bad0beda`; its APK SHA-256 is `e9cf8f8286b1f3c601ffb3b49dfa37bd57f02b1e86cf89ec95296d5bbe91c949`. A public-commit rebuild needs its own build record and comparison. Later artifact qualification belongs with the release assets; this source snapshot alone does not establish it.

## Earlier results belong to earlier files

These passed for the exact files named. None is an alpha 78 result. A rebuild from this source is not one of those files, even where a version number is the same.

| Files | What passed | Help and limits |
|---|---|---|
| The Windows network kit built from commit `c55ffb2503980efe11db4e5e626320431a40980e`, with Android Private 77 in its separate Mailbox Lab package, one Galaxy S20 and two Heltec V4 boards | Two attended setup walkthroughs of that kit, one over Bluetooth and one over Wi-Fi | Attended and assisted, on a Windows computer and a phone that were already set up. The app was already installed. Not unaided first use, not a clean Windows installation and not a radio result for alpha 78 |
| Android Direct 68, Android Private 74 to 77, and the operator, host, participant and Studio files named with them | The rows of [What has been tested](../field-quickstart.md#what-has-been-tested) and [What has been shown](../network-quickstart.md#what-has-been-shown-and-what-has-not) | As each row says. All on one private bench, attended by the developer, with Windows test programs or kits as the other side |
| Earlier alphas | The records in [TESTING.md](../../TESTING.md) | As recorded there |

The original records of these runs are kept on the project's private bench. They hold bench details and are not part of this public source. The guides summarise them. Nothing in this source needs them to build, to install or to follow a guide.

Alpha 78 is built from the same full-feature mode of this source as those Private builds, on the normal package and with a new first line on its setup screen. That is a statement about source. It moves no result from an earlier file to alpha 78.

## Not established

- **Delivery while Android is idle.** Background running is opt-in and guarantees nothing. Keep Messenger open for an exchange that matters, and fetch a mailbox by hand.
- **A person working alone.** Every radio run was attended by the developer. Nobody has followed a guide unaided on hardware.
- **Native Linux.** Deferred. No native Debian or RHEL installation is qualified.
- **A screen reader.** The TalkBack check was cancelled. There is no such result.
- **A third radio.** A necessary relay hop, an alternative physical route and an autonomous mesh are not shown. Two radios cannot establish those claims. Logical host restart and selected-route recovery observations remain limited to the earlier files identified above.
- **Range, capacity and endurance.** No distance, no number of active radios or programs, no battery life and no behavior in Doze is claimed for alpha 78.
- **Firmware.** Alpha 78 is an Android app. It brings no new firmware image and qualifies none.
- **A mailbox service.** Alpha 78 publishes none. **Leave a message** and **Check mailbox** need a [mailbox operator](../../mailbox-operator/README.md) that someone you know runs, and that both people agreed to use.
- **A Transport host.** It is a separate program again. The [network quick start](../network-quickstart.md) has not been run with alpha 78.

## Licenses

Original Seaforged application code is under the [MIT license](../../LICENSE). That grant does not cover the whole distribution. The APK bundles Reticulum and LXMF, under the Reticulum License with its use restrictions, and other components under their own terms. The firmware derivative in this repository is GPL-3.0-or-later. Read the [component notices](../../THIRD_PARTY.md) and the [notices packaged in the APK](../../android/app/src/main/assets/THIRD_PARTY.txt) before you redistribute anything.
