# Field quick start

For two or three people with RNodes: one with an Android phone, one at a computer, and sometimes a third who is away. It covers a direct message, a message left in a private mailbox, and stopping safely. For a Transport host on a computer, discovered addresses, a route lookup and the host's status, go on to the [network quick start](network-quickstart.md).

**These are private test builds.** Nothing on this page is a public download. The [public alphas](../README.md#choose-a-download) are older and lack these controls. Get each file and its SHA-256 from the person who built it. A matching checksum shows that the file arrived intact. It does not show who made it. Send harmless test text only.

**RNode Messenger alpha 78.** This page was written for, and tested with, Android Direct 68 and Private 77. Alpha 78 is one app with the controls of both: where a step names Direct or Private on the phone, use that one app. It is a candidate whose [qualification is pending](releases/android-alpha78-qualification.md), and it has not been through this page on radios.

**Bold** is what the screen says.

## 1. Choose the mode

| You want | Use | The other person |
|---|---|---|
| Text now, with both people at their screens | **Direct**: Android Direct 68, or the Direct build of Linux Messenger | Online now, on their own radio |
| To leave text for someone who is away | **Private**: Android Private 77, or the Private build of Linux Messenger, plus one [mailbox operator](../mailbox-operator/README.md) | Agreed beforehand, and fetches it later by hand |

- **Check the build on the phone.** The setup screen begins **Direct preview.** or **Private development build.** Direct has no mailbox controls. Private also sends direct messages. Alpha 78 begins **RNode Messenger.** and has both.
- **Each app has its own address.** If a phone holds both Direct 68 and the separately packaged Private 77 Mailbox Lab, use the address from the app you will use, and stop one before you open the other.
- **Count the radios.** Every running client and the operator needs its own RNode. With only two, finish sections 3 and 4 with one radio at each client. Then stop both, give one radio to the operator, and let the sender and recipient use the other in turn.
- **Native Linux is not qualified yet.** The operator has been used with real radios on Windows only.

## 2. Prepare each radio

1. Attach the LoRa antenna before power.
2. Connect one board at a time to [Studio](../studio/README.md#start-studio) and choose **Connect USB**. Turn **Virtual RNode** off first.
3. In **Advanced → Overview**, read the model, firmware and serial. Use **Blink LED** to see which board it is, then mark the board with its role. For Android it must be a Heltec V4 that reports 1.86.
4. Choose **Identify firmware & board** if it is offered. Note both digests. If they differ, stop and ask whoever supplied the board. The current private firmware shows **Private V4 PA R2 candidate · Not approved for release**. Any other private build may show **Unrecognized build**. No step here installs firmware.
5. Agree on the settings below. The first four must be the same on every radio. If one differs, the radios do not hear each other and nothing says why.

   | Setting | Accepted |
   |---|---|
   | Frequency | 863–870 or 902–928 MHz, and only where you may transmit |
   | Bandwidth | 125000, 250000 or 500000 Hz |
   | Spreading factor | 7–12 |
   | Coding rate | 5–8, meaning 4/5 to 4/8 |
   | Transmit power | 13 or 14 dBm, each radio its own |

6. Choose **Disconnect USB** in Studio. **One application per radio**: also close Sideband, `rnsd`, serial terminals and other phones that use it.
7. Check that the board is in [standby](direct-preview/QUICKSTART-BOARD.md#standby-or-on).

Pair the phone's board or set up its Wi-Fi as the [board quick start](direct-preview/QUICKSTART-BOARD.md#prepare-each-board) describes.

## 3. Start the clients and check addresses

1. **Phone, once:** enter a display name, choose **RNode over Wi-Fi** or **Paired RNode over Bluetooth LE** and tap **Prepare offline**. Allow several minutes. At **Stamp ready and saved**, tap **Close Messenger** and open it again.
2. **Phone:** choose the same radio option, then the paired board or the board's address. Enter the agreed settings, tick the antenna and authorization box and tap **Start radio**. Read the question. **Allow reconnect** retries this radio after a loss, **Connect once** does not. Wait for **Online**. It means that the phone reaches its board, not that anyone else hears you.
3. **Linux:** follow [Set up one RNode on USB](../linux/README.md#direct-set-up-one-rnode-on-usb) and wait for **Interface online**.
4. **Exchange full addresses.** Use **Copy ID** on Android or **Copy** on Linux. Read all 32 characters to each other in person or on a channel you already trust. A display name, a radio's name or the first few characters are not enough.
5. **Both tap Announce** while both are online. It becomes available when the stamp is ready.

## 4. Send a direct message

**Do this even if you only plan to use a mailbox.** Send one text each way in the app you will use later. An app can forget a contact it has only heard announce, within minutes of its next start, and then it cannot leave or verify a mailbox message. After a direct message it remembers the contact for about a week.

1. Tap **New message** and paste the address. Compare the whole **To** line, then tap **Send message**. On Linux, use **Recipient LXMF address** and **Send**.
2. Ask the other person to read back the sender's address and the exact text, then to reply.
3. **LXMF acknowledged · inbox unconfirmed** means that their protocol layer answered. Only they can say that the text is in their inbox.

**If it says Delivery unconfirmed, do not write it again and do not leave it in a mailbox.** They may already have it. Ask them on the other channel.

- They have it: you are done.
- They confirm that it is missing: with an empty editor, tap that message in the live inbox, check the address and **Original message**, then tap **Retry**. On Linux choose **Retry unconfirmed…**. This sends the same message under its own ID. If no retry is offered, agree with them before you write anything new.
- You cannot reach them: wait.

Messenger never moves a direct message to a mailbox. Private refuses to leave the same text there while your direct copy is queued or unconfirmed.

## 5. Leave a message for later

The sender, the recipient and the operator agree first. The operator can see the recipient, the time and the size, but not the text.

### Operator: prepare and start

Install the kit as its [guide](../mailbox-operator/README.md#1-prerequisites) describes. These commands are for Windows, run from the kit folder. On Linux write `sh mailbox-operator/operator.sh` and a path such as `/home/you/mailbox-operator`.

```bat
mailbox-operator\operator.bat create C:\Users\you\mailbox-operator
```

1. In the new folder, write each recipient's **delivery** address in `recipients`, one per line.
2. In Studio, open **Basic → Reticulum Config** and set **Export for** to **Messenger Direct USB (complete file)**. Choose **USB (Windows)**, type the port Device Manager shows, and correct what the preview lists. Studio's default of 17 dBm is refused. Change radio values in **Advanced → Radio & TNC** until the preview shows the settings you agreed. **Download** `radio.config` and replace the one in the profile. You can also [edit it by hand](../mailbox-operator/README.md#4-edit-radioconfig).
3. Disconnect Studio, then start the operator. Check the port and all five radio values before you type `yes`.

   ```bat
   mailbox-operator\operator.bat start C:\Users\you\mailbox-operator
   ```

4. Give the printed **propagation address** to the sender and recipient. The apps call it the **node** address. Compare all 32 characters.

The operator asks for one announcement about 20 seconds after it starts. Anyone who comes online later needs a new one. From a second window:

```bat
mailbox-operator\operator.bat announce C:\Users\you\mailbox-operator
```

`Announcement requested` means that the request was accepted. It does not prove that anyone heard it. Sending can take minutes the first time.

### Sender: submit once

1. Be **Online** when the operator announces.
2. Scroll the controls above your messages and tap **Leave a message**. Enter the recipient's delivery address, the operator's node address and the text. Tap **Review**.
3. Compare the addresses, read the text, tick the box and tap **Submit once**. Keep Messenger open for up to three minutes.
4. Read the result. None of these says that the recipient has the message.

| Result | What is known | Next |
|---|---|---|
| **Accepted** | The node acknowledged it. This project's operator does so only after the exact message is on its disk. Messenger cannot tell which software a node runs, so it still calls storage unconfirmed | Tell the recipient to check |
| **Transferred** | All the data reached the node, with no acknowledgment. Normal for text above about 80 characters | Ask the operator to run `status`. A higher **Envelopes in the store** count suggests that it was stored |
| **No receipt**, **Outcome unknown** | The node may have a copy | Ask the operator and the recipient. Do not write it again |
| **Not submitted** | Nothing was handed over | Follow the note on the screen |
| **Rejected** | The node refused it | Ask the operator |

After **Transferred**, **No receipt** or **Outcome unknown**, the phone keeps the original and a warning. To act on it, enter the same two addresses, leave the text empty and tap **Review**. **Review retry**, then **Retry same message**, sends the saved envelope once more under its own ID. Do that only if the recipient still lacks it. **Clear warning** removes the saved original and sends nothing. Linux Private keeps the warning but has no retry. More in the [sender guide](../android/MAILBOX-SENDER.md).

### Recipient: fetch and compare

Messenger never checks a mailbox by itself.

1. Go **Online** and ask the operator to run `announce`. Wait a minute or more.
2. Scroll the controls above your messages and tap **Check mailbox**. Enter the sender's delivery address and the operator's node address, tap **Review**, compare them and tap **Fetch now**.
3. **Verified 1 of 1 requested** means that the text came from that sender and is saved on this phone. Tap **Inbox** and read it. Compare the exact text and address with the sender on your other channel.
4. A second check is safe. It still leaves one copy on the phone. Checking never removes the mailbox copy. **Request removal** is a [separate choice](../android/MAILBOX-RECIPIENT.md#removing-the-mailbox-copy-is-your-choice).

## 6. When something is missing or late

| You see | Do |
|---|---|
| **Path requested. Text not submitted.** | Nothing was sent and your draft is kept. Ask the other person to announce. When a path is found, check the address and tap **Send message** again |
| **This phone does not know this sender yet, or has no route to the node** | Check both addresses. Ask the operator to run `announce`, wait, then check again. If it still fails, your app has forgotten the sender, who must announce while you are online |
| **Not submitted**, asking you to have the recipient and the operator announce | Do that while you are online, then start a new review |
| The operator says that a request is waiting | It makes at most one request a minute. Wait for `Announcement requested` in its own window |
| **Check complete. The node listed no messages** | Ask the sender for their result and the operator for `status`. A message that arrives after your check is there next time |
| **Check failed** or **Check interrupted** | Messages may still be waiting. Read your inbox, then check again |
| Incoming messages are hidden | Ask the sender to announce within 15 minutes, and keep Messenger open |
| Still nothing after several announcements | Compare frequency, bandwidth, spreading factor and coding rate digit by digit. Check both antennas |
| **This radio session has ended** | Check the board for standby and tap **How to reconnect**. Announce again. Nothing is resent for you |
| The phone slept | Do not rely on messages sent meanwhile. Reconnect, then ask your contact or check the mailbox |

## 7. Stop and check standby

1. **Phone:** open the inbox, tap **Stop** and confirm. Leaving with Home does not end the session.
2. **Linux:** close the window and wait until it is gone.
3. **Operator:** stop it from a second window, then read its last line.

   ```bat
   mailbox-operator\operator.bat stop C:\Users\you\mailbox-operator
   ```

4. **Look at every board.** The **LORA** icon is a plain word in [standby](direct-preview/QUICKSTART-BOARD.md#standby-or-on). If a board stays on with no client, power it off and on, then look again. Unplugging USB does not switch off a board with a battery.

Keep the operator's profile folder private and back it up while it is stopped. It is the mailbox: starting it again serves the same address and stored messages.

## Location is separate

Messenger and the mailbox never send a position. GPS sharing needs firmware that supports it, consent and its own setup in Studio. Do it in a separate session with the [GPS field checklist](../studio/gps_share.md#field-checklist).

## What has been tested

As of 29 December 2026. All radio trials used one Galaxy S20 and two Heltec V4 boards at 915 MHz. A result applies only to the files named here. A rebuild from this source can carry the same version number without being the tested file. The records behind these rows are kept on the project's private bench and are not part of the public source. No row is a result for RNode Messenger alpha 78: see [qualification and limits](releases/android-alpha78-qualification.md).

| Tested files | What passed | Not shown |
|---|---|---|
| Android Direct 68, SHA-256 `e0c878f0…a18d` | Direct replies, interruptions and same-message retries over Bluetooth and Wi-Fi, 27 December | The other side was a Windows test program, not an installed Messenger |
| Android Private 74 Lab, `b7822b08…b509`, and the operator run from source `6d4b4f16` | Two trials, one over Bluetooth and one over Wi-Fi. A 200-byte message survived an operator restart and was fetched twice as one saved copy | Storage stayed unconfirmed for the sender |
| The same app and operator kit `ed8654551c10`, `02570c58…a037`, on Windows | The phone missed the first announcement, then fetched after one `announce`. Passed over Wi-Fi and Bluetooth, and over Bluetooth after one board restart | The first Wi-Fi run checked the sender and a matching test text, not a kept original |
| The same app, a kit operator, and corrected private firmware on one board, application `a3aa32db…7ac2` | Bluetooth, 487 seconds: recovery after one board restart. Wi-Fi, 717 seconds: recovery after one dropped connection, without a board restart. Each run used one `announce`, two exact fetches and left one saved copy | Losing and rejoining the Wi-Fi network. The Wi-Fi run used a test helper on the phone to drop the connection. One board only. Rollback was not exercised |
| The same Private 74 and corrected firmware, full Wi-Fi rejoin | 576 seconds: one phone Wi-Fi off/on cycle, rejoin to the same hotspot with a new Android network epoch, Cancel then fresh approval in the original app process. One kit `announce`, two exact fetches and one saved copy | One attended run; no reliability rate, sleeping delivery or automatic approval of a changed network |

| Private 74 native sender, the same actual operator kit and corrected firmware | Bluetooth and Wi-Fi: one native Accepted deposit, operator restart and two exact fetches with one mailbox copy per trial. The PC recipient was offline during deposit | Awake S20 on USB, short text, Windows control recipient and a direct contact exchange first |

Earlier receiver trials used a Windows sender; these new native-sender trials use the S20 and a Windows control recipient. The tested Private 74 does not contain the separately integrated contact-retention correction; that correction needs a new build and qualification.

### Later records, to 30 December 2026

Private 77 is the last separately packaged Android Private build before RNode Messenger alpha 78. These records are kept on the private bench and used the same phone and boards. The rows above are kept as they were written.

| Tested files | What passed | Not shown |
|---|---|---|
| Android Private 75 Lab, `496cb83f…a4df` | Contact retention: native submit and fetch over Bluetooth and Wi-Fi with the correction included | Contact aging over days. Its restart check found that a fetch after an app restart failed |
| Android Private 76 Lab, `05408334…9926` | A fetch after a normal app restart with the sender offline, over Bluetooth and Wi-Fi, with the earlier operator kit. The rebuilt kit kept one message through a stop and restart, over Bluetooth and over Wi-Fi | Long-term aging, a crash, deep sleep |
| Android Private 77 Lab, `4aec0911…38a9`, with the Transport host and its PC participant | Discovered addresses and one route refresh after the host was lost, and again after an app restart. One passing run each over Bluetooth and Wi-Fi. Two earlier runs stopped incomplete on faults in the test controller | The mailbox controls of Private 77 were not run on radios again. No third radio |
| Linux Direct 67.2 and Private 69.2, and the Studio snapshot `RNode-Studio-phase5-discovery-e35a7ba6387c-private` | Built and checked on a test desktop. Private's same application code passed a [genuine local peer workflow](../linux/README.md#the-workflow-as-tested-between-two-clients) | A native Linux installation, Linux with this radio host, and Direct's genuine-peer flow. The existing packages retain their earlier bundled guide |
| The same Private 77 app, Studio snapshot and guarded radio host | Real host status import over Bluetooth and Wi-Fi, exact aggregates, historical view after Stop, Clear and standby | Live-file races, another browser or a new radio route |
| The same Private 77 app and native PC participant | Same-profile host restart on both phone transports: retained processes, explicit route refresh and fresh acknowledged pairs | Automatic phone route repair, a host crash or a necessary third-radio hop |

Not established: delivery while a phone sleeps, a relay hop that is really needed (this takes a third radio), 64 active radios, native Debian or RHEL use, or a first-time user working alone from this page. The private firmware is [not an upgrade for other boards](../studio/docs/candidate-firmware.md).

The private bench holds these records. They are not part of the public source. [Qualification and limits](releases/android-alpha78-qualification.md) says how they relate to RNode Messenger alpha 78, and [TESTING.md](../TESTING.md) describes the earlier runs.
