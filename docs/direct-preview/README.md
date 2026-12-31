# Direct preview guides

This private test kit pairs Android Direct 68 with Linux Direct 67. Both use the same messaging engine and report which messages or delivery updates could not be saved. To review an unconfirmed message, tap its sent card on Android or choose **Retry unconfirmed…** in the Linux conversation. Confirm the original text and recipient before retrying. Native Linux testing is pending.

The Direct preview is attended text messaging between an Android phone and a Linux desktop, each with its own RNode radio. Someone has to be at each client. Direct has no mailbox or Android background service. Keep both clients open and online. On Android, keep Messenger on screen. Reception can stop if you switch apps or the phone sleeps.

| Your role | Guide |
|---|---|
| Prepare both radios | [Board quick start](QUICKSTART-BOARD.md), one page |
| Use the Android phone | [Phone quick start](QUICKSTART-PHONE.md), one page |
| Use the Linux desktop | [Linux quick start](QUICKSTART-LINUX.md) |

For reviewers and testers: [Wording](WORDING.md) and the [Android screen catalogue](SCREENS.md).

## Who does what, in order

One person can hold more than one role. Agree on another way to talk first. Finish a row before you start the next.

| | Board | Phone | Linux |
|---|---|---|---|
| 1 | Both boards in standby with antennas on. Everyone has the same radio settings. | **Prepare offline** has finished. | `rnode-messenger --check` names the Direct build. The radio profile is written. |
| 2 | | Start the radio, wait for **Online**, say so. | Connect, wait for **Interface online**, say so. |
| 3 | | Give the full address from **Copy ID**. | Give the full address from **Copy**. |
| 4 | | **Announce**, say so. | **Announce**, wait for **Local stamp ready**, say so. |
| 5 | | Send `Synthetic test message 1`. | Confirm the text and the sender's 32 characters. Reply `Synthetic reply 1`. |
| 6 | | Confirm the reply is **Received**. | |
| 7 | Check both boards for standby. | **Stop**. | Close Messenger, then unplug the radio. |

If either side drops, both stop sending and talk. Each says what its inbox shows as **Received**. After a new session, repeat rows 2 to 4. Do not write a message again because it looks lost.

## What is qualified

Phone and radio results exist for named builds on one Galaxy S20 with a Windows PC as the other client. An exchange with a native Linux desktop that owns its radio over USB has not been done. Do not describe the pair as tested until it has.

- **[HW]** in the Linux quick start and the screen catalogue needs confirmation on the hardware before the step can be relied on.
- The [Linux USB procedure](../../linux/README.md#direct-set-up-one-rnode-on-usb) covers the profile, access checks and exact configuration file.

The screen catalogue separates kinds of evidence, because one does not stand in for another.

| Evidence | What it shows | What it does not show |
|---|---|---|
| **Layout** | A screenshot at a named size, orientation and font scale. | Where focus goes. |
| **Focus** | An accessibility tree dump with the focus order and touch-target sizes. | How it looks. |
| **Speech** | A TalkBack pass by a person, written down as heard. Optional: this preview does not require it and claims nothing about it. | Layout at other sizes. |

Every example name, address and message in these guides is synthetic. Use your own only on your own devices, and never in shared evidence.
