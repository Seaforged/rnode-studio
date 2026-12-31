# Phone quick start · Direct preview

One page for the person with the Android phone. You need a board prepared with the [board quick start](QUICKSTART-BOARD.md), a contact who is at their own client now, and another way to talk to them. The [Linux quick start](QUICKSTART-LINUX.md) has the same eight parts. **Bold** is what the screen says. Keep Messenger on screen: Direct has no mailbox and no background service.

## 1. Identify the build and the board

1. Open Messenger. The line under the title must begin **Direct preview.** If it does not, stop.
2. Get these from the board operator: the board's Bluetooth name and address ending, or its Wi-Fi network and IPv4 address, and the frequency, bandwidth, spreading factor and coding rate you both use. The antenna is on and the board is in [standby](QUICKSTART-BOARD.md#standby-or-on).

## 2. Prepare the stamp once

3. Enter a display name. Under **Connect through** choose **RNode over Wi-Fi** or **Paired RNode over Bluetooth LE**, then tap **Prepare offline**. No radio is used. Allow several minutes with Messenger open. At **Stamp ready and saved**, tap **Close Messenger** and open it again. Later sessions reuse the stamp.

## 3. Connect and consent

4. Choose the same radio option again.
   - *Bluetooth:* tap **Choose paired RNode**, allow **Nearby devices** if asked, and pick the entry whose name and ending both match. If Android no longer asks, allow it under Messenger's permissions in Android settings. If you are not sure, stop.
   - *Wi-Fi:* join the board's network in Android settings, then enter the board's address.
5. Enter the radio settings. Tick the antenna and authorization box last, because any change clears it. Tap **Start radio**.
6. Read the question. Bluetooth names the board. Wi-Fi shows this phone's address, not the network name, so check the name in Android settings. **Allow reconnect** retries this board for up to 2 minutes after a loss. **Connect once** does not. **Cancel** starts nothing.
7. Wait for **Online**. It means the phone reaches your board. It says nothing about your contact.

## 4. Exchange and check full addresses

8. Tap **Copy ID** and give your address to your contact over a channel you trust. Get theirs the same way. Compare all 32 characters.
9. Both of you announce. Tap **Announce** and confirm. It stays off until the stamp is ready.

## 5. One message each way, checked in both inboxes

10. Tap **New message** and paste their address. Compare the whole **To** line with the address they gave you. Write `Synthetic test message 1` and tap **Send message**.
11. If you see **Path requested. Text not submitted.**, nothing was sent and your draft is kept. Ask your contact to announce. At **Path found for the last request**, check the address and tap **Send message** yourself. Messenger looks for 30 seconds. If it then says **Check the address and try again**, wait until they have announced and tap **Send message** again.
12. **Queued · awaiting confirmation** and **LXMF acknowledged · inbox unconfirmed** are not proof that they have it. Ask. They confirm the text and your full address, then reply. You are done when each of you sees the other's message as **Received**.

To answer someone, tap their message or use **Choose a recent sender**, then check the **To** line. That list holds still while it is open. **Refresh list** updates it.

## 6. If something goes wrong

An arrow at the right edge of a warning means it goes on below. Scroll the warning itself. The messages stay where they are.

| You see | Do |
|---|---|
| **Delivery unconfirmed** | **Do not write it again.** Ask your contact. If they have it, you are done. If not, see below. |
| **Delivery failed** | Ask your contact first. If they have it, you are done. If not, write it as a new message, check the address and confirm **Send again?** The retry below does not apply. |
| **Checking** for more than ten seconds | Stay near the board with Messenger open. If it stays, tap **Stop** and check for standby. |
| **Approve Wi-Fi network** | Check in Android settings that you are on the board's network, then approve. Every rejoin asks. |
| **This radio session has ended** | The link was lost. Check for standby and tap **How to reconnect**. Then both announce again. |
| Setup shows **Messenger was closed** | Read it all. Check the board for standby, even after **Stop**, and **Saved messages** before sending again. Nothing is resent. A draft may be missing. Reconnect from step 4. |
| Incoming messages are hidden | Ask the sender to announce. |
| **Cannot save history** | Free phone storage and keep Messenger open. **Send**, **Announce** and **Retry** return once saving works, and nothing is resent by itself. Until then a message can end with a line of its own. **Not saved**: it is only in memory, so read it now. **Status update not saved**: the message is stored, its new delivery status is not. **Save not confirmed**: Messenger cannot tell, so read it now too. None of them says whether your contact has a message. |
| **No radio settings were sent** or **Radio off not confirmed** | The first: the radio was not set up. The second: look at the board now. |
| **board check was denied (status 3)** at the start | Not a lost link: the board refused the first question. Check its name and ending, close other apps and start once more. Still denied? Keep the pairing. Ask the board operator. |

**Retry only when your contact confirms the message is missing.** Wait while queued. With no draft or address in the editor, tap your **Delivery unconfirmed** message in the live inbox. In **Retry same message?**, check the full address and **Original message**. Choose **Cancel** to leave it alone or **Retry** to reuse its ID. If the review does not open, or closes by itself, stop. Read the message's status again and check with your contact. Typing the text as a new message can create a duplicate. **Saved messages** is read-only.

## 7. Drafts

To save unsent text, tap **Inbox**, then **Stop**. **Cancel** stays visible. Scroll through the warning to reach **Keep draft and stop** when available and **Discard draft and stop**. Keeping stores one unencrypted draft on this phone. Next time you are **Online**, tap **Kept draft**, then **Resume**. Nothing is sent until you tap **Send message**.

## 8. Stop

From the inbox, tap **Stop** or, after a lost connection, **How to reconnect**. Confirm, read any warning and check the board for standby. To read messages later, open Messenger and tap **Saved messages**. It connects to nothing, and an unconfirmed message still shows as **Delivery unconfirmed**.
