# Wording for the Direct preview

Both clients use these words. A change to a delivery label is a cross-client change and needs a recorded update here before either client ships it. The Android labels are pinned by `android/tests/java/test/org/seaforged/rnode/messenger/WordingTest.java`.

## The two builds

| Name on screen | Selected by | Use |
|---|---|---|
| **Direct preview** | `direct` | Attended direct text. The default build. |
| **Private development build** | `private` | Adds the manual mailbox check and opt-in background running. Never the default build. Linux Private and Android Private up to 77. |
| **RNode Messenger** | `private` | Android alpha 78: the same full-feature mode on the normal package, with direct messages and the manual mailbox in one app. Not the default build. |

Use **Direct preview** for the attended build. Direct refuses mailbox and background activation before starting any work. Android displays **Not available in the Direct preview. Nothing was started.** for operations with a refusal message.

## Delivery labels

The stored state is the token in saved history. It does not change. Only the visible label is wording.

| Stored state | Visible label | It means | It does not mean |
|---|---|---|---|
| `queued` | Queued · awaiting confirmation | The client handed the message to the engine. | That anything was transmitted or received. |
| `delivered` | LXMF acknowledged · inbox unconfirmed | The other LXMF client acknowledged the transfer. | That the message was accepted into their inbox or read. |
| `received` | Received | This client accepted a verified incoming message. Check any save warning separately. | Anything about a message you sent. |
| `failed` | Delivery failed | The attempt ended, and Messenger knows of no copy that was handed over and left unanswered. | That your contact knows about it, or that an earlier copy did not arrive. Ask before sending again. |
| `unconfirmed` | Delivery unconfirmed | The sender has no proof. The session ended, the answer was lost, or the attempts ran out without an acknowledgment. | Failure, or that anything went on air. Ask before sending again. |
| anything else | Status unknown | The saved row carries no state this client knows. | Delivery. |

Only a **Received** row on your own client establishes that your client has a message. A counter, a queued card or an acknowledgement on the sender's side does not. An acknowledgement can arrive even when the receiving app has not saved a copy.

## Connection words

| Word | Use it when | Never use it for |
|---|---|---|
| **Online** | The local link check is current: the phone reaches its radio, or the client reaches its server. | The other person being reachable. |
| **Checking** | The last status said connected but its link check is no longer current. | A fault. |
| **Unknown** | The last status request failed. | Offline. |
| **Offline**, **Connecting** | No link, or a TCP connection in progress. | |
| **Link restored** | An earlier loss in this session was recovered. Reception was not continuous. | The present state. |
| **This radio session has ended** | Retries are over. Only **Stop** and a new launch reconnect. | A temporary loss. |

## Stamp words

The first announce of an address needs a stamp, and making it is the long wait of a first session. The clients word it differently, so guides name the one on the screen in question.

| Where | Waiting | Done |
|---|---|---|
| Android, radio modes, before a session | **Prepare offline**, then **Preparing stamp** with seconds | **Stamp ready and saved** |
| Android, radio modes, in a session | **Preparing stamp** with seconds. **Announce** is off. | **Stamp ready**, or **Stamp ready for this session only** when it could not be saved |
| Android TCP mode and Linux, after **Announce** | **Local stamp pending** with the time | **Local stamp ready** |

A ready stamp is local. It says nothing about the other person.

## Addresses

An LXMF address is 32 hexadecimal characters. Say **full address** and **all 32 characters**. The phone shows the destination of a draft in groups of four on the **To** line, and **Copy ID** gives the 32 characters without spaces. Never ask anyone to compare a shortened address.

## Android prompts

- **This starts the radio on** is followed by the selected board’s Bluetooth name and address suffix in **Reconnect this radio?** Check both against the entry you chose.
- **Retry same message?** (from Direct 50) sends the original message again under its own ID. **Send again?** makes a new message with a new ID. Never call one the other. Direct 51 also opens the retry review from an eligible unconfirmed outgoing card in the live inbox. Opening the review sends nothing.
- **Messenger was closed while a session was open.** Android ended the process and restored the screen. **Messenger was closed after you tapped Start radio.** and **Messenger was closed after you tapped Stop.** replace it when that result had not been read. With them, **Radio off not confirmed.** means unknown: never call the radio on or off. No notice is no proof of standby.
- **Message history may not have been saved.** The engine could not save or verify history before Messenger closed. It says nothing about the radio, and standby says nothing about history. **Saved messages** then starts with **This list may be incomplete.** A message missing there may still have been sent. A failed or cancelled start does not end this warning.
- **An earlier session may not have saved its messages.** The same doubt when Android kept nothing else about that session, or in the session after it.
- **Not saved** means the last check found no copy of this message in local history. Read it before closing.
- **Status update not saved** means the message is stored with a different delivery state. An LXMF acknowledgment remains real even if the app could not save the update.
- **Save not confirmed** means Messenger could not verify this message or its displayed delivery state in local history.
- Save warnings concern this device only. They say nothing about the other person's inbox. A failed save still blocks Send, Announce and Retry even when every visible message matches local history. A successful full refresh clears the warnings. No message is sent again automatically.
- **Bluetooth start cancelled.** The user left Messenger before the radio was set up. Turning the phone does not cancel a start.
- **Retry closed. Check the message and connection.** The message's status, the connection or the session changed while the question was open. Nothing was sent. Read the status again before you do anything else.
- **A path was found earlier for this request.** The 30-second lookup ended after it found a path. Nothing was sent. It does not say that the path still works or that the contact is reachable.
- **This list has changed. Tap Refresh list.** The rows in **Recent senders** hold still while the list is open. Only **Refresh list** replaces them.
- **The list changed. Tap the message again.** Messenger detected a different message under your finger. Find the intended row and tap it again.

## Sentences to keep whole

- **Keep Messenger open and Online to receive.** The Direct preview makes no promise about a client that is closed, behind another app or asleep.
- **Leaving the app does not end the radio session. Tap Stop to end it.** A session can outlive the screen for a while with no notification.
- **Unsent text is held in memory only. It is lost if Messenger closes or Android ends it in the background. Stop can store one draft on this phone if you choose.** Nothing is saved without that choice.
- **Check standby on the board.** After any lost link, failed start or warning at Stop. The app cannot always confirm that the radio stopped.
- **Tap Announce and ask your contact to announce.** Before first contact and after every reconnect.
- **Nothing is resent automatically. Pending messages may not arrive.**
- **The dialog shows this phone’s Wi-Fi address, not a network name.** Approve a Wi-Fi connection only while the phone is joined to the board's network.
- **Messenger remembers only your display name and the TCP server address and port.** The board, the frequency, the authorization tick and a Wi-Fi approval are entered and confirmed each time.

## Do not write

- "Send it again" or "type it again" as the answer to **Delivery unconfirmed**. The first step is always to ask the contact.
- "No duplicates", "exactly once" or "safe to retry". Reusing the ID helps the receiving client drop a second copy. Its memory of past messages is limited.
- "Delivered", "sent successfully" or a tick for a message whose label is not **Received** on the receiving client.
- "Offline" for a contact. The clients know only their own link.
- Any prompt to fetch mail, enable background retries, allow session notifications or check a mailbox in Direct. Keep the warning about Android ending an unsaved draft.
- "Automatic reconnect" without "while Messenger is open" and the two-minute limit.
- "Saved" or "remembered" for a draft, a board, a network or an approval that the user did not explicitly keep.
- "Secure" on its own. Say what is protected: message text is encrypted and signed between LXMF addresses. The local link to the radio is not encrypted.

## Synthetic values for guides, tests and evidence

| Kind | Use |
|---|---|
| Display names | `Test Phone A`, `Test Desk B` |
| LXMF addresses | `0123456789abcdef0123456789abcdef`, `fedcba9876543210fedcba9876543210` |
| Board address | `10.0.0.2`, as a placeholder for the board's own address |
| Message text | `Synthetic test message 1`, `Synthetic reply 1` |
| Frequency | None. Write "your permitted frequency". No guide gives an on-air value. |

Remove real names, addresses, network names and notification contents from anything shared.
