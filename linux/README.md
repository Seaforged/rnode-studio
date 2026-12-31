# RNode Messenger for Linux

An unsigned alpha desktop client for Reticulum LXMF text messages. This is a separate application from the browser-based RNode Studio configurator. Use a dedicated test profile. No radio or phone is required to try messaging over a Reticulum TCP server.

It is built in two modes, and a package is one or the other for good. `rnode-messenger --check` names the mode.

- **Direct**, version `0.1.0~alpha67.2-1`, is the attended preview. It sends and receives direct messages over a Reticulum TCP server, or over one RNode on USB that you set up and approve yourself. The application contains no mailbox code, window or wording.
- **Private**, version `0.1.0~alpha69.2-1`, adds a separate manual mailbox sender, manual retrieval and a local record of unresolved attempts. Its custom Reticulum profile can contain multiple interfaces. For this private trial use one isolated interface.

Nothing at run time turns one into the other: no setting, no file placed beside the application and no device. Everything below applies to both modes unless it says otherwise.

## Install

Download the DEB or RPM with its matching SHA-256 receipt. In that folder run the appropriate pair of commands. Compare the digest with the one published for your build. The receipts do not authenticate a publisher. The names below are those of the Direct build. A Private build has `alpha69.2` in place of `alpha67.2`.

Debian 12 or newer is a target. The DEB also targets Ubuntu 24.04.

```sh
sha256sum -c rnode-messenger_0.1.0.alpha67.2-1_all.deb.sha256
sudo apt install ./rnode-messenger_0.1.0.alpha67.2-1_all.deb
```

`apt` fetches `python3-tk` and `python3-cryptography` from your configured Debian sources if they are not installed yet, so those sources must be reachable. A note that the download is performed unsandboxed because the user `_apt` could not access the file is harmless. It appears when the file is in a folder only you can read. If `sudo` answers that you are not in the sudoers file, as on a Debian installation that was given a root password, become root with `su -` and run `apt install` with the full path of the file. Use `su -` and not plain `su`, which keeps a search path without `/usr/sbin`.

For Red Hat Enterprise Linux 9 or newer, use a graphical installation with the Python Tk bindings and Python cryptography packages available from your configured repositories.

```sh
sha256sum -c rnode-messenger-0.1.0.alpha67.2-1.noarch.rpm.sha256
sudo dnf install ./rnode-messenger-0.1.0.alpha67.2-1.noarch.rpm
```

Run `rnode-messenger --check` to check imports. It prints the version and the mode, such as `RNode Messenger 0.1.0~alpha67.2-1 direct`. If a Direct build adds a line about `start_linux_usb`, its engine cannot start an RNode on USB and refuses to, while a TCP server still works. Open **RNode Messenger** in the desktop menu, or run `rnode-messenger` as your ordinary desktop user. A working X11 session or XWayland is required. These packages depend on the distribution's Python 3.9+, Tk and cryptography 3.4.7+. The pinned, platform-independent RNS, LXMF and pySerial modules are private to the app. Neither package has an installer script or invokes pip. Close Messenger before you install another version over it. The checklist near the end of this page covers installing, upgrading and removing.

## Exchange a message

1. Enter a display name and a trusted Reticulum TCP **server** host and port. A raw RNode Wi-Fi modem endpoint uses a different protocol. The default port field is 4242 and can be edited.
2. Click **Connect**. A dedicated profile and persistent LXMF address are created on first use. Wait for **Interface online**. This means a Reticulum interface is active. Peer reachability and message delivery still require separate confirmation.
3. Click **Copy**. Exchange your 32-digit LXMF addresses on a channel you trust. Verify the full address before sending. On both clients, click **Announce** when ready to share your address and display name. If **Local stamp pending** appears, wait for **Local stamp ready** on each client. The timer tracks elapsed waiting time. Generating the first stamp can take several minutes of CPU time. A ready stamp only confirms local availability. Ask the other person to confirm receipt of your first message.
4. Paste the other person's LXMF address into **Recipient LXMF address**. Spaces, line breaks and the `<…>` brackets Reticulum prints around an address are ignored. Anything else, such as a prefix or a second address, is rejected. Type a message of up to 2,048 UTF-8 bytes and click **Send** or press Ctrl+Enter. Keep both clients open. If a path is missing, ask the peer to announce and try again. After such a refusal the status can read **Interface status unknown** and **Send** can be unavailable for a second or two, until the next status check. The first-contact reminder appears until you receive a message from that contact. Messenger includes your display name when you choose Announce. Reticulum can reply to path requests automatically.
5. Incoming messages appear in Conversations. The dot denotes incoming history outside the open conversation. Select an entry to see its full address and messages. Direct messaging requires the recipient to be reachable. There is no background service, and Messenger never fetches or stores anything on a propagation node by itself. A message that could not be sent directly stays unsent. A Private build can fetch messages a sender left for you on a node when you ask it to, as its own section below describes.

At the end of a conversation the view follows new messages. A message longer than the view starts at its heading, which carries its state. Once you scroll to older messages it stays there. New messages, updated states, the recovery banner, a resized window and **Reconnect** leave the same message at the top.

A message that arrives where you cannot see it never moves the view. This includes a delayed message that is placed above the ones on screen, also while you are at the end. **New messages** then appears beside **Recipient LXMF address** with their number. It covers no message. With larger text it shortens to **New · 2** where the full words would lie over the ones beside it. Click it, or press **Tab** twice from **Send** and then Space: the first of them moves to the top of the view, and the button stays until each has been on screen. Scrolling to them has the same effect. If the keyboard was on the button when it goes away, it moves to the message box. A message you send returns the view to the newest message once it is accepted. A rejected send moves nothing and keeps the number. If you leave the conversation first, it gets its dot in Conversations, and the button is there again when you come back.

Text you selected stays selected only while it is exactly the same text of the same messages. If a message arrives between the selected ones, or a state inside the selection changes, the selection is removed so that Copy can never take text you did not choose. Select again to copy. Another recipient, or another LXMF address after **Reconnect**, opens at its newest message and starts without the dots of the earlier address.

You can draft a message while the interface is offline or its status is unknown. **Send** and **Announce** become available when the interface reports online. Reconnecting leaves the draft unsent. If you change the address while drafting, Messenger shows both addresses before sending. Choose **No** to keep the draft.

Each message of yours carries one state. The words are the same in the Android app.

- **Queued · awaiting confirmation** means sending is pending. Nothing has been acknowledged.
- **LXMF acknowledged · inbox unconfirmed** means the remote LXMF service acknowledged the message. The recipient's app can still filter or discard it. Only the recipient can confirm whether it appeared in their inbox or was read.
- **Delivery failed** means the attempt ended and Messenger knows of no unanswered transfer from it. An earlier copy could still have arrived.
- **Delivery unconfirmed** means Messenger has no proof of delivery. The session may have stopped, or the acknowledgment may have been lost. The message could already be in the other inbox.
- **Status unknown** stands for a saved state this build does not know. It is never shown as one of the others.

A message you received shows **Received**. If a send status warning appears, check the conversation and ask your contact before sending again.

Messenger accepts signed direct and opportunistic text. A message from a sender whose identity is unknown cannot be verified yet. It is held in memory, never shown, and a banner counts the messages waiting. Ask the person messaging you to click **Announce**. Messages expire after 15 minutes. If eight messages from one source or 32 overall are waiting, the next unverified message over that limit is discarded. The banner counts expiry and overflow during this session. Closing the client clears remaining held messages. They did not reach your inbox, although their sender may already see **LXMF acknowledged · inbox unconfirmed**.

The smallest window is 760 by 540 pixels at ordinary text size. It grows with the display's text scaling, as far as the screen allows. Where larger text leaves the title bar too narrow for the name and the status together, the status keeps every word and the name gives way; the window's own title still shows it. Where larger text still leaves the top row too narrow, the **My LXMF address** caption takes a second line. All of it stays readable, and the address, **Copy** and **Announce** stay whole. The address is a read-only field that always shows all 32 digits. Select it with the pointer, or reach it with Tab, which selects all of it, and press Ctrl+C. **Copy** does the same in one step.

## Recently heard addresses and one route request

**Peers…**, at the lower right under the message box, opens a second window in both builds while a session is connected. It has two parts. Neither replaces typing or pasting an address, and **Recent addresses** stays what it was: the addresses of this profile's own conversations.

**Recently heard** lists delivery addresses whose LXMF announcements this session heard.

- Listening is off at every start. Nothing is listed until you choose **Start listening**, and **Stop listening** or the end of the session empties the list. Listening sends nothing and saves nothing. The list is kept in memory only: at most 32 addresses, each dropped ten minutes after it was last heard.
- Opening the window and **Refresh list** only show what the last status check already reported. They do not scan, announce, request a route or send.
- Each row starts with the complete 32-digit address, then how long ago it was heard, what this computer's route table says of it, and a name if the announcement carried one. The name is the sender's own choice and is marked **unverified name**: anyone can announce any name. Compare the full address with the person before you rely on it. A row shows that an announcement arrived. It does not show that its sender can receive now.
- The rows stay as drawn until you choose **Refresh list**, so a new arrival never moves another address under your selection. The line beside the switch says when the list below is older than what Messenger holds. An address that has left the list can no longer be chosen from its old row.
- **Use as recipient** puts the selected address into **Recipient LXMF address** and does nothing else. If the message box holds a draft for another address, it asks first. The draft stays as it is whatever you answer, and **Send** still asks before a draft goes to another address than it was written for.

**Route to the recipient** works on the address in the main window's recipient field, which the window shows in full.

- **Request route…** asks once whether a route to that address is known. If one is already stored on this computer, nothing is requested. Otherwise one route request goes out over your interface, which can cause radio traffic. **Refresh route…** first drops the stored route. If it has not gone within five seconds, nothing is requested. Both ask you to confirm the full address first, and **Cancel** requests nothing.
- For up to 30 seconds the window then shows what happened: waiting, a route arrived, none arrived, the interface went offline, or nothing was requested. This is an observation of this computer's route table. It is not a delivery state, it does not show that the recipient can receive now, and it is separate from the notice **Send** shows when it is refused for a missing route.
- Nothing is repeated by itself. No message is sent, nothing is announced, no new message ID is made and a message that is still queued is not changed. While a message for that address is queued, or while another request is with the messaging process, Messenger refuses and says why. Within two seconds of a request, the same request is not made again and a different one is refused.
- Both controls need a connected, idle session. A refusal or an incomplete answer changes one line in this window and nothing else: the draft, the recipient, the connection status and earlier warnings stay.

Stopping or losing the session closes the window and forgets the list and the last route result. If you stop while a route request is still waiting, the request ends without being sent where the system provides shared memory for the messaging process; where it does not, the stop waits for the request to return, about five seconds at the most. An answer that arrives after a stop, or from an earlier session, is shown nowhere.

At ordinary text size the window needs about 640 by 430 pixels. On a screen too small for all of it at larger text, the window ends at the screen, the list keeps fewer rows and scrolls, and the buttons stay whole.

### The workflow as tested between two clients

One local test ran this sequence with two Private clients, each with its own messaging process and real Reticulum and LXMF at the stamp costs RNS ships, joined only by a TCP interface on one computer's loopback. It is also the order to use between two people.

1. Both connect, open **Peers…** and choose **Start listening**. Each list starts empty. An announcement made before listening began is not listed.
2. One person chooses **Announce** in the main window. The first announcement needs its stamp prepared: in the test the address reached the other client 49 seconds after one Announce and 112 seconds after the other. That client then says its list is older, and **Refresh list** draws one row with the complete address, **route stored** and the announced name.
3. The other person selects the row and chooses **Use as recipient**. With a draft in the message box the question came first. **No** changed nothing, and **Yes** changed only the recipient.
4. **Request route…** for that address reported the stored route and sent no request. **Refresh route…** dropped it, sent one request and reported the route that arrived. Neither sent a message, and the first person's list stayed empty: a route request does not announce you.
5. For a reply, the second person also chooses **Announce** once, and the first picks that address from their own list.
6. Each sent one text with one press of **Send**. Each arrived once and was saved once.
7. Closing and reopening the peers window, **Refresh list**, selecting a row and the status checks asked the messaging process for its status and nothing else.
8. Closing the client while a **Refresh route…** was waiting ended that request inside the engine with no route request, and the messaging process ended normally. After connecting again, listening was off, the list was empty, no route result was shown and both messages were still there. The other client heard nothing new from that start.

Limits of that test:

- It was one run under WSL with a virtual display, with no radio, relay or second computer. It shows nothing of radio timing or range.
- A Direct build has the same window and messaging process, but two Direct clients cannot be joined without a relay, so the sequence was not run in Direct.
- RNS removes a dropped route within about a quarter of a second, so a stop rarely meets a waiting refresh. The test asked for the stop 30 ms after the request. The two other orders, a stop before the messaging process took the request and a stop after the request had gone out, did not occur in that run and are covered only by checks with stand-ins.
- The answer that nothing was requested because the stored route had not gone after five seconds did not occur either.

## Retrying an unconfirmed message in Direct

Ask your contact over a separate channel whether the message is missing. If you cannot check, wait. After they confirm it is missing, open that conversation with an empty message box and choose **Retry unconfirmed…** beside **Send**. It shows the newest message from you there that can be sent again under its own ID, in full, without retyping. An exact match entered by hand also prompts for a retry. A typo can send a new message. The button appears only for an eligible message. It leaves drafts untouched. If Messenger needs a route, wait for the route notice and review the message again. Finding a route never sends it. You cannot send from **Saved messages**.

- **Retry same message?** Check all 32 address digits and the text. **Cancel** is the default, Escape also cancels, and the draft is kept. An accepted **Retry** uses the original message ID and updates that entry. This helps the recipient recognize a repeated copy. Their history is limited, so they may still see it twice.
- **A copy of this text to this address is still queued** means the original attempt is still pending. Wait for its outcome. **An earlier copy of this text to this address has no known outcome** means Messenger cannot identify one message it can retry. This can happen with multiple unconfirmed copies or an older entry without the original sending time. Both refusals keep your draft.
- **Possible duplicate** can appear after **Delivery failed**, when a stop left the handoff to LXMF uncertain, or when an earlier copy of the text in the message box was acknowledged after **Send** found it. **No** is the default. **Yes** requests a new message with a new ID. Choose **No** if you meant to retry the original.
- **Send status changed** means the selected copy or its status changed while you were deciding. Check the conversation again. If Messenger says **Delivery is being checked** or that a message is still pending, wait. If it says **Cannot safely retry this message** or **The original message ID could not be verified**, stop and check with your contact. A refused retry keeps your draft and never falls back to a new ID.

Messenger checks all retained outgoing entries for that exact address and text. An acknowledgment for another copy does not settle an earlier one. History holds up to 200 messages. If **Send** has already warned about a match for the current draft, that warning survives a canceled recipient change even if the original entry leaves history. An entry that is gone cannot be retried under its original ID. After 200 distinct matches in one draft, Messenger asks before every new send until you clear or send that draft. A new draft can create a new message without warning if the earlier entry has gone. Changing the text or address also changes what Messenger checks. Do not edit a draft to get around a refusal.

## Leave a delayed test message in Private 69.1

1. Ask the recipient to agree to a particular private operator. Verify the full delivery addresses and propagation address out of band. While both clients are available, announce to one another and verify a direct exchange. Ask the operator to announce the node. A display name or a radio label is insufficient.
2. Check your connection and choose **Leave a message…**. Enter the agreed recipient address, node address and fresh test text. This is a separate editor. Closing it discards the text.
3. Choose **Review** and verify all three addresses and the complete message. Confirm consent only while the agreement is current. **Submit once** permits one attempt in this session for up to three minutes. Keep the window in front. The node can observe the recipient, timing and size. There is no public enrollment or automatic check of remote revocation.
4. A node acknowledgment does not by itself mean the node saved the message. A stock LXMF propagation node, such as lxmd, acknowledges a short message even when it failed to store it. Only an operator running this project's mailbox operator (`mailbox-operator/README.md`) acknowledges after the exact message is on its disk, and Messenger cannot tell which software a node runs. A longer message, above about 80 characters, goes as a transfer, and transfer completion alone confirms nothing about storage at any node. No result tells you whether the recipient has it. Only the recipient can tell you what arrived. The recipient must open the private client, connect and explicitly check the mailbox. Receipt of a direct message never triggers mailbox submission.
5. If interrupted, check with the recipient before doing anything else. After an uncertain handoff, the next review for the same recipient and node shows an **Earlier attempt** warning. **Clear warning** resolves only that local warning. It sends nothing.

   Until then the profile keeps an encrypted copy of that exact attempt: its text and the exact envelope that went to the node, sealed with your profile's identity, in the record described next. This Linux build has no **Retry** for it and never sends that copy again. **Clear warning** deletes the copy together with the warning. An attempt the node acknowledged or rejected, or one that never left this computer, leaves no record and no copy. Submit again only after verifying what happened. A fresh deposit has a new ID and may create another copy.
6. This record is separate from conversation history. It holds up to 16 outstanding recipient and node pairs per profile. Never delete the journal to bypass a warning. If the profile cannot save the record, submission stops. Cancellation or Stop can prevent a pending handoff but cannot recall one already started.

## Private builds only: check a private mailbox for delayed messages

A Direct build has none of this. It has no **Check mailbox…** button, window or shortcut and no mailbox wording after a stop, and its messaging process refuses a mailbox request before it does anything. Messages that an earlier build fetched from a mailbox are ordinary received messages in your history. Every build shows them as **Received**, and nothing is migrated or removed.

Use only an agreed private LXMF propagation node. Verify both full addresses using another channel. **Send** is always direct. The separate **Leave a message…** action is the only way to submit delayed text.

1. While **Interface online** shows and nothing is being sent, choose **Check mailbox…** below Conversations. Opening the window requests nothing.
2. Your own address is shown in full. Enter the sender's LXMF delivery address and the node's propagation address, then choose **Review**. Both must differ from each other and from your address.
3. Check all three addresses. The node sees your address, timing and traffic size. Messenger asks for the list of items addressed to you and rejects lists longer than 64. It can download and decrypt up to three envelopes **from any sender** on this page. It checks the sender locally and saves only verified plain text from the approved sender.
4. Removal starts off on every page. Tick **Also ask the node to remove the copies saved from this page** only if you want that request. Choose **Check this page** to approve the displayed settings. Approval lasts up to 60 seconds from that choice, including time waiting for the worker. **Send** and **Announce** wait while the worker checks.
5. A completed check reports the number of requested envelopes verified and saved, including copies already in the sender's conversation. The node can omit an item. Messenger can also skip an older message that has rotated out of your local history. A lower count alone does not tell you why.

Keep the mailbox window in front while it checks. **Cancel**, Escape, closing the window, moving the keyboard to another window or program, stopping messaging or reaching the time limit ends approval. The worker stops at its next check. It also stops if it observes no usable Reticulum interface or loses the active link to the approved node. A short outage between checks or a failure on one of several interfaces can go unnoticed. A request already sent cannot be recalled. Check the inbox for any messages already saved. The first request to close Messenger during a check ends approval and keeps the window open so you can read the result. Close again to exit.

With removal approved, Messenger first verifies the saved copies by reading them back. It can then attempt removal of those copies at this node only. **Removal attempted** means the worker tried to send the request. **Deletion is unconfirmed** even if the node answers. If the result is lost or incomplete, Messenger cannot tell whether a removal request reached the node. Leaving removal off makes no guarantee about how long the node keeps copies.

If the node lists more, **Review next page** shows the same three addresses again and needs a new approval. A list that began with removal continues only if you tick removal again for the next page. To keep those copies instead, go back and start a new check. A list that began without removal cannot add it: go back and start a new check for that too. Messenger never repeats a check by itself and never offers this window after a failed **Send**.

A check needs the sender's identity and the node's identity to be known to your profile, and a route to the node. Ask both to announce while you are connected. Otherwise the result says so and nothing is requested from the node. Reticulum 1.6.2 and LXMF 0.9.4 are required, which the packages include.

## Read saved messages without connecting

**Saved messages** on the setup screen shows the messages this account's profile already holds, before any connection. Messenger reads them from disk and starts nothing: no profile is created, no Reticulum or network is started, nothing is announced, and no file in the profile is written or changed. If there is no profile yet, the view says there are no saved messages and still creates nothing.

The view is a snapshot from the moment you opened it, and its first line says when that was. It is read only. You can select and copy text. There is no message box, **Send**, retry or **Announce**, and opening it marks nothing as read. Each message shows the full address it went to or came from, its time and its saved state. A message saved as queued shows as **Delivery unconfirmed**, because nothing is delivering it now. A profile keeps up to 200 messages. An older entry can disappear when history fills. **Back to setup** returns to the form as you left it.

By keyboard, **Tab** reaches **Saved messages** after **Connect** and Space opens it. The keyboard is then on **Back to setup**. **Tab** moves to the scroll bar for the arrow and page keys, and once more back to the button.

**Saved messages** and **Connect** wait for each other. Both are unavailable while a messaging process is starting, connected, reconnecting or stopping. If the profile is open in another Messenger, is not private to your user, has lost its identity, or holds history that cannot be read, the reason appears on the setup screen and nothing is shown. Close the other client or restore the profile from your backup, then try again.

## Close the client

Closing asks first if it would discard a draft or a message still being sent, stop delivery of queued messages, discard held unverified messages, or lose history that the last status check could not save. **Keep open** has the initial focus, so Enter keeps the window open. Escape and the question's own close button do the same. Press Tab, then Enter, to choose **Close anyway**. Status updates continue while the question is open, and it lists what is at stake at that moment.

Messenger then saves history and stops Reticulum while the window stays responsive. It closes once the engine confirms. If the engine does not finish within 10 seconds, Messenger signals only its own messaging process and the jobs it started, and stops waiting within about 14 seconds. If the stop cannot be confirmed, history could not be saved or a message was not sent, the window stays open and says what remains unknown. In a window too short for both this explanation and the conversation, a notice above the conversation shows it instead of the line at the bottom. Any unsent text stays in the message box so you can copy it. Close again to exit. After a restart, check the conversation before resending. Messages that were still queued show as **Delivery unconfirmed**.

Closing does not confirm that a radio in your Reticulum profile has returned to standby. Check the device yourself before using it elsewhere.

## If messaging stops unexpectedly

The messaging process can end without being asked, for example when Reticulum rejects the profile or the process is killed. **Send** and **Announce** then become unavailable and the status shows **Stopping…**. Messenger waits for that process and any jobs it started, such as stamp work, to end. It signals them if needed and stops waiting within about 14 seconds, while the window stays responsive. It never reconnects, announces or resends by itself, and it does not confirm that a radio has returned to standby.

If the messaging process dies during stamp work, Python may warn about leaked semaphores when you close the window. Its resource tracker normally removes these objects at shutdown. If the tracker also dies, some can remain. The warning alone cannot confirm cleanup.

- If it stopped before connecting, Messenger returns to setup. Check the settings and profile, then choose **Connect** again.
- If it stopped after connecting, the window stays open and says what remains unknown, including whether a message being sent reached LXMF. Queued messages show as **Delivery unconfirmed**. Any unsent text stays in the message box so you can copy it. A banner above the conversation keeps these warnings and offers **Reconnect**. You can select and copy its text.
- In a small window the banner shows part of its text and scrolls, with the mouse or with **Page Down** after **Tab** reaches it. The reminder under the message box and one line of the message box make room, so the newest message and its state stay in view with the recipient, your draft, **Send** and **Reconnect**. **Tab** goes from the message box to **Send** and on through the window.
- Where the window is too short for the banner and the line at the bottom together, as with larger text on an 800 by 600 screen, the banner also shows what the bottom line says, in the same colour, and scrolls. A warning about a message that may have been sent comes first. The conversation keeps room for the newest message with its heading, and the draft and the recipient stay whole. The line returns to the bottom when the window has room for it.
- The explanation of the stop stays in the banner when the bottom line later says something else, such as **LXMF address copied.** It goes when you choose **Reconnect**.
- If Messenger cannot confirm that all the jobs ended, the profile may still be locked and **Reconnect** stays unavailable. It becomes available by itself once they have ended. Otherwise check the listed process and its jobs before restarting. Process numbers can be reused.

**Reconnect** starts messaging again in the same window with the display name and connection you submitted with **Connect**. For a TCP server the banner shows them. For your local Reticulum profile it asks first, with **No** as the default, because this can bring a radio online. A Direct build lists every setting of the USB profile again and says whether they are the ones you connected with. A Private build names the configuration file and compares it with the version from the original **Connect**. To change the name or connection type, close the client and start it again.

Review any edits to `reticulum/config` before agreeing. Messenger checks the file again after the question and in the new process just before starting the engine. If the file changed or cannot be read, or in a Direct build the serial port now leads to another device, nothing starts. Check it and choose **Reconnect** again. Keep the file unchanged during startup. In a Private build Reticulum reads the file separately. A Direct build hands the engine the settings you approved.

Reconnect keeps the draft and recipient. You choose **Announce** and **Send** yourself. Reticulum can still generate network traffic. If reconnecting fails, the reason appears and you can choose **Reconnect** again or restart the client. A close that you asked for never offers Reconnect.

If a message was being sent when messaging stopped, its warning stays in the banner after reconnecting. The warning ends when the send is accepted or you empty the message box. Check the conversation and ask your contact before sending again. In Direct, follow [Retrying an unconfirmed message in Direct](#retrying-an-unconfirmed-message-in-direct). Reconnecting by itself never retries the draft.

After an unexpected stop Reticulum may no longer know the way to the recipient. **Send** then sends nothing and keeps your text and the address. An engine that reports the missing route shows a notice under the recipient, such as **Not sent: no route to this address yet**. Ask the recipient to choose **Announce**. The notice is about that one address. It goes when you enter another address, choose **Send** again, meet another error or end the session, when the engine's status no longer names that route, and after 30 seconds at the latest. A **Send** refused again within two seconds starts no new 30 seconds. If a route becomes known in that time and the interface is online, the notice asks you to check the address and choose **Send** again. It says so only while the engine's latest status names that route as known. Messenger never sends the text again by itself, makes no extra requests while the notice shows and does not announce for you. A known route is not a promise of delivery: the other device can be asleep or out of reach. An older engine answers **Path requested** in the line at the bottom of the window instead. That line stays until the next action.

A warning that history could not be saved, such as **Cannot save history**, comes from the status check and stays in the line at the bottom until a check succeeds. It and the route notice keep their own lines, whichever comes first, and neither removes the other. While the check fails, **Send** and **Announce** are unavailable and a route that was known is shown as one that cannot be checked. A confirmation such as **LXMF address copied** gives the line back to the warning at the next check.

In a window too short for everything, as with larger text on an 800 by 600 screen, a route notice hides the keyboard reminder and takes one line of the message box for as long as it shows. The newest message then stays readable with its heading and state.

If the profile reports a different LXMF address after reconnecting, you can still copy the draft. Restore the original identity to send an unchanged draft. If you edit it under a second identity, copy what you need, empty the message box and write a new message.

## Profile

The default profile directory is `~/.local/share/rnode-messenger`. With an absolute XDG_DATA_HOME, the app uses `$XDG_DATA_HOME/rnode-messenger` instead. The profile must belong to your user and have mode 0700. It contains the identity, private keys, transport state and up to 200 recent messages. Local history is plaintext. Protect the directory and back it up privately after closing the client. Avoid sharing profiles between devices. Uninstalling does not remove this data.

## Direct: set up one RNode on USB

A Direct build starts a local profile only if `reticulum/config` describes exactly one RNode on a USB serial port and nothing else. You write that file. Messenger never creates or edits it, never changes device permissions and never brings a radio online by itself. **Connect** reads the file, shows every setting and asks, with **No** as the default. A file it does not accept stays exactly as it is, and the line at the bottom of the window names what to change. Where that line points to this guide, it names the copy on this computer, which a package installs as `/usr/share/doc/rnode-messenger/README.md`. An installation that leaves documentation out has no such copy, and the line says **the Linux README** instead.

You need a radio that is already flashed and tested with RNode Studio, its antenna attached, and the frequency, bandwidth, spreading factor, coding rate and power you are authorised to use where you are.

1. **Close Studio's connection.** Only one program can use the port. In Studio choose **Disconnect**, then close its tab, because the browser keeps the port while the tab is connected. Also close anything else on that port, such as `rnsd`, Sideband, NomadNet, MeshChat or a serial terminal. Messenger looks for another program of yours that holds the port and names it. It cannot see other users' programs. The pinned driver takes no lock on the port, so two programs on one port corrupt each other's traffic without an error.
2. **Find the port.** Plug the RNode in and run `ls -l /dev/serial/by-id/`. Each entry is a stable name for one USB serial adapter and links to its current device, such as `../../ttyACM0` or `../../ttyUSB0`. Use the full `/dev/serial/by-id/…` path. A path such as `/dev/ttyACM0` also works, but its number can move to another device the next time something is plugged in. If the folder is missing, use the device path and check it again after every replug.
3. **Check access without root.** `ls -lL` on that path shows the device's group, `dialout` on Debian, Ubuntu and RHEL. `id -nG` lists your groups. If the group is missing, an administrator adds you with `sudo usermod -aG dialout "$USER"`. Without `sudo`, become root with `su -` and run `usermod -aG dialout NAME` with your login name, because `$USER` is root there. Log out and in again, then check that `id -nG` in a new terminal lists the group. If it still does not, restart the computer, because a desktop session can keep its old groups. That is your own change to the system. Messenger makes none. Do not run Messenger with `sudo` or as root, and do not loosen the device's permissions. A modem manager can hold a new port for some seconds after it is plugged in. Wait and try again.
4. **Make the profile private.** The profile and its `reticulum` folder must be real folders of your own, the profile with mode 0700, and `config` an ordinary file. Links are refused, also in any folder above the profile, such as a home folder that is a link to another disk. In that case set `XDG_DATA_HOME` to a folder of your own that is reached without links. Messenger reads `XDG_DATA_HOME` from its own environment. For the desktop menu that is the session's, which a terminal's start-up file does not change. With **Use my RNode on USB** ticked, the setup screen names the file it reads. If that is not the file you wrote, start Messenger from the terminal you used for the commands below.

   ```sh
   case "$XDG_DATA_HOME" in
     /*) profile="$XDG_DATA_HOME/rnode-messenger" ;;
     *)  profile="$HOME/.local/share/rnode-messenger" ;;
   esac
   mkdir -p "$profile/reticulum"
   chmod 700 "$profile"
   ```

5. **Write `reticulum/config`.** This is the whole file. Replace the port and the five radio values with your own.

   ```ini
   [reticulum]
   share_instance = no
   enable_transport = no

   [interfaces]
   [[RNode USB]]
   type = RNodeInterface
   enabled = yes
   port = /dev/serial/by-id/REPLACE-WITH-YOUR-ADAPTER
   frequency = FREQUENCY_HZ
   bandwidth = BANDWIDTH_HZ
   txpower = POWER_DBM
   spreadingfactor = SPREADING_FACTOR
   codingrate = CODING_RATE_DENOMINATOR
   ```

   Studio can write this file. In **RNS Config**, set **Export for** to **Messenger Direct USB (complete file)**, choose **USB Linux**, type the path from step 2, and save the download as `reticulum/config`. Studio names what to change first, such as a power other than 13 or 14 dBm.

   Studio's other export, **Reticulum interface**, is the `[[…]]` interface section alone. Paste it below `[interfaces]`, keep the two sections above it, and make `port` the Linux path from step 2. Then delete the lines Direct refuses: `mode`, `id_callsign`, `id_interval`, `network_name`, `passphrase`, `discoverable` and `flow_control`. `airtime_limit_short` and `airtime_limit_long` may stay.

   Airtime limits are percentages. Direct refuses a value if the pinned driver would round it down in transit, including 0.001% and 0.29%. Review an exactly representable setting before continuing. The configuration review cannot confirm the radio applied that setting.
6. **Match the five settings.** `frequency` (in Hz, within 863–870 MHz or 902–928 MHz), `bandwidth` (125000, 250000 or 500000 Hz), `spreadingfactor` (7–12) and `codingrate` (5–8, shown as 4/5–4/8) must be identical on your radio and the other person's. If one differs, neither radio hears the other and nothing reports why. `txpower` is each radio's own and must be 13 or 14 dBm in this preview, as in the Android app. All five must be written out, because nothing is assumed. The band, power and duty cycle that are legal where you are remain your responsibility. A network name or passphrase is refused: the Android app has no such setting, and a radio with one cannot hear a radio without.
7. **Connect.** Start Messenger, enter a display name, tick **Use my RNode on USB** and choose **Connect**. Scroll through the confirmation and check the interface, serial port, current device, frequency, bandwidth, spreading factor, coding rate, power, shared instance and transport. Choose **Yes** only if they are right. The messaging process checks the file and port again. Wait for **Interface online**.

   The radio gets one attempt. If it is not online when that attempt ends, a few seconds after **Yes**, Messenger stops the messaging process and returns to this screen. It does not wait and does not try again by itself. The line at the bottom says which of four things happened:

   - **The device at the serial port did not answer as an RNode.** It was sent the driver's queries once and was not asked to switch a radio on. Check the cable and the `port` line, and look at the radio in Studio. A radio that was plugged in a moment ago may still be starting.
   - **The radio was asked to switch on once and did not confirm** the settings the line names. Messenger then asks it once, on the port that is still open, to switch off again, waits one second and goes by the radio's last report in that second. **It reported that it is off** is the radio's own report, from a radio whose report of its settings had just differed. **Then the port was lost or the radio restarted, before an off request** means that request was never written. **It did not confirm that either. It may still be on** means that no report came or that the last one said on: check the radio on the board or in Studio. Messenger does not open the port a second time. Compare the five settings with what this radio supports.
   - **The radio's serial port was lost or the radio restarted during the start.** The device had answered as an RNode, and then the port failed, or the board restarted with its port still there, before the start was complete. The line says whether the radio had been asked to switch on by then, or was just being asked. If so, it was not asked to switch off and may still be on. Messenger closed the port and does not open it again by itself, so a board that appears under the same name a moment later is not queried, set up or switched on. Check the cable and the board before you try again.
   - **The radio did not start within 45 seconds.** The messaging process gave no answer, so Messenger ended it. Messenger cannot say what the radio had been told by then. Check it on the board or in Studio.

   Then choose **Connect** and answer the question again. The same holds for **Reconnect** after a session that ended unexpectedly: one attempt, then **Stopped** with the same line, your draft kept and **Reconnect** offered again. **Messaging stopped before it connected** means the messaging process itself ended during startup. Check the profile, device and firmware. The message alone cannot tell you whether the device answered.

   If the serial port is lost during a session, because the radio was unplugged or restarted or the port failed, the session ends. The window shows **Stopped** and **The radio's serial port was lost or the radio restarted**. Messenger has closed the port and does not open it again by itself, so a board that appears under the same name is not queried, set up or switched on. Your draft, the recipient and the saved messages are kept, queued messages show as **Delivery unconfirmed**, and nothing is sent again. Messenger could not switch that radio off: check standby on the board. **Reconnect** shows the settings and the device now at that port and asks again, as **Connect** did.
8. **Pair the delivery addresses.** Click **Copy** and give the other person your 32-digit LXMF address in person or over a channel you already trust. Take theirs the same way. Compare all 32 digits, not the first few. Paste theirs into **Recipient LXMF address**. Both of you choose **Announce**. Send a first message and ask the other person to confirm, outside Messenger, that it arrived in their inbox. **LXMF acknowledged · inbox unconfirmed** is not that confirmation.
9. **Finish.** Close Messenger before unplugging the radio, swapping boards or opening Studio. An ordinary close asks the driver to turn off the radio and release the port. A killed messaging process cannot send that request. Check standby on the board. Messenger cannot confirm standby for you. Unplugging the cable ends a session but does not switch off a board that has its own battery: such a radio stays as it was until it is told otherwise or powered off.

Direct refuses the following. Each refusal names the option, with its line number where the file has one, and never repeats a value from the file.

- A second interface, or none, and an interface that is disabled or is not an `RNodeInterface`.
- `interface_enabled` beside or instead of `enabled`, and any option or section written twice.
- `share_instance` or `enable_transport` missing or switched on, and any other option in `[reticulum]`, such as discovery, remote management or an instance name.
- Any other section, such as `[logging]`, sub-interfaces and `%` references.
- A `port` that is not a path under `/dev`, including `tcp://` and `ble://` addresses, or that holds a character other than letters, digits and `. _ : + / -`. For an adapter whose name under `/dev/serial/by-id` has another character, use its device path.
- A missing or out-of-range radio value, and any option outside the template above.
- A file over 16 KiB, not plain UTF-8 or starting with a byte order mark, a profile that is not private to you, and a profile below a linked folder.
- A missing port, an inaccessible port or a port held by another visible process. Direct checks Linux's terminal registration in sysfs and accepts local pseudo-terminals for simulation. It cannot establish a physical device's identity this way.

A port name does not prove which radio is behind it. The pinned Reticulum 1.6.2 driver has these limits, and Messenger does not remove them.

- A name under `/dev/serial/by-id` describes the USB adapter chip. Many boards share one name and serial number. Neither Messenger nor the driver identifies the radio or its firmware. The driver accepts any device that answers its detect query. It compares the frequency, bandwidth, power and spreading factor that the device reports back, but not the coding rate.
- As soon as the port is opened, the driver writes its queries to whatever is there, also to a device that is not an RNode. Left alone it would repeat them about every seven seconds, and would switch a radio that answers with other settings on each time. Messenger ends a start after the driver's first attempt, as step 7 describes.
- If the device is unplugged or restarts, during a start or during a session, the driver left alone would reopen the same path about every five seconds, query whatever appears there, and configure it with the approved settings and switch it on if it answers as an RNode. Messenger replaces that from before the driver first opens the port. It ends the start or the session instead, as step 7 describes, and opens nothing until you choose **Connect** or **Reconnect** and agree. That question names the port and the device now behind it. It still cannot prove which radio that is, so closing Messenger before swapping boards, as step 9 says, remains the safe order.
- A board that restarts while its USB adapter keeps the port in place is noticed only through the frame its firmware sends when it starts, and the driver acts on that frame only for ESP32 boards and only for a radio it has set online, half a second after it asked the radio to switch on. Messenger makes that hold from the request on, so a restart in that half second ends the start instead of leaving **Interface online** over a radio that is off. A board that restarts without that frame is not noticed by the driver or by Messenger: **Interface online** then says only that the port is open and the radio once confirmed its settings.

## Private: your own Reticulum profile

To use your own interfaces in a Private build, place a dedicated, trusted Reticulum configuration in `reticulum/config` inside this profile before starting the client. Select **Use my local Reticulum profile**. The configuration defines your interfaces and may produce radio traffic. Ensure the authorized radio parameters, antenna and device permissions are correct. Close any other application holding the serial port, including Studio. Use **Connect** only when ready to bring those interfaces online. A file that cannot be read starts nothing. Restart the client to change profiles or connections.

## Install, upgrade and remove on Debian and RHEL

This checklist is for a person at a native Debian 12 or RHEL 9 desktop. Nobody has run it for this build: the packages were built and their contents verified offline, and the application was tested from the unpacked packages, not on an installed system. Use a test account. The commands name the Direct build.

Before installing

- [ ] `sha256sum -c` on the receipt prints OK, and the digest is the one published for your build.
- [ ] The file name says the mode you want: `alpha67.2` is Direct and `alpha69.2` is Private. An `alpha67.1` or `alpha69.1` file is an earlier build.
- [ ] Every Messenger window is closed, and a profile that matters is backed up privately.

Install

- [ ] Debian: `sudo apt install ./rnode-messenger_0.1.0.alpha67.2-1_all.deb`. RHEL: `sudo dnf install ./rnode-messenger-0.1.0.alpha67.2-1.noarch.rpm`.
- [ ] `rnode-messenger --check` prints `RNode Messenger 0.1.0~alpha67.2-1 direct` with RNS 1.6.2, LXMF 0.9.4 and pySerial 3.5.
- [ ] `dpkg -s rnode-messenger` or `rpm -q rnode-messenger` shows version `0.1.0~alpha67.2-1`.
- [ ] `ls /usr/share/rnode-messenger/*.py` lists `app.py`, `build_mode.py`, `messenger.py` and `usb_profile.py`. A Private build also lists six `mailbox_*.py`. A Direct build lists none.
- [ ] `dpkg -L rnode-messenger` or `rpm -ql rnode-messenger` lists nothing outside `/usr/bin/rnode-messenger`, `/usr/share/rnode-messenger` (which also holds a copy of this guide, kept when an installation leaves out documentation), `/usr/share/applications`, `/usr/share/icons/hicolor/scalable/apps` and `/usr/share/doc/rnode-messenger`. No group, device rule or service was added.
- [ ] **RNode Messenger** is in the desktop menu and opens as your ordinary user. A Direct window has no **Check mailbox…**.

Upgrade

- [ ] With Messenger closed, the same install command with the newer file succeeds. `--check` shows the new version and mode. The profile, its address and its history are as before, and **Saved messages** shows them without connecting.
- [ ] Private 69.1 upgrades Direct 67.1, Direct 67 and Private 69. Direct 67.1 upgrades Direct 67 and is below both Private builds, so replacing Private 69 or 69.1 with it is a downgrade. Close Messenger first and keep a private backup. A Direct build cannot reconcile unresolved mailbox submissions. Keep the original profile and resolve them in Private.
- [ ] With a window left open on the setup screen: upgrade, then choose **Connect** in that old window. It answers **Messenger was updated or replaced while this window was open. Nothing was started. Close this window and start Messenger again.** and stays on setup. After closing and starting again, **Connect** works.
- [ ] With a window left open and connected: upgrade. The running session keeps the code it started with and is not checked again, so do not rely on it. Close it and start Messenger again. If it stops by itself and you choose **Reconnect**, it gives the same answer as above and starts nothing.

Remove

- [ ] Close Messenger, then `sudo apt remove rnode-messenger` or `sudo dnf remove rnode-messenger`.
- [ ] `command -v rnode-messenger` prints nothing, and `/usr/share/rnode-messenger` is gone. The application writes nothing there. If the package manager reports that the folder is not empty, look at what is in it before deleting anything.
- [ ] The profile in `~/.local/share/rnode-messenger` is still there with its identity and history. Removal does not touch it, a group membership you added, or the radio's settings.
- [ ] Deleting the profile is a separate decision. It destroys the identity and its LXMF address for good.

## Rebuild from the repository

Use the original revision for a frozen release. This checkout builds Private 69.1 using the commands below. 69.1 and Direct's 67.1 are proposed versions until the release owner confirms them. The builder also supports the Direct mode for development checks.

Use a Linux build host with Python 3.11 or later, pip, GNU ar (binutils), dpkg-deb, rpmbuild, rpm, rpm2cpio and cpio. From the repository root, run as an ordinary user.

```sh
python3 -m pip download --only-binary=:all: --no-deps --require-hashes -r linux/requirements.txt -d wheels
python3 -IB linux/package.py --mode private wheels out-private
python3 -IB linux/check_packages.py --mode private wheels out-private
```

The only network step is downloading the three pinned wheels. The builder verifies their hashes again. Each output directory must be new. The optional SOURCE_DATE_EPOCH controls package timestamps. Without `--mode` the builder builds Direct. It refuses a mode it does not know. It writes the mode and version into the packaged `build_mode.py`, and the same inputs give the same bytes.

The verification script needs `--mode` and additionally rpm, rpm2cpio and cpio. It checks exact payloads without installing system-wide. Independently of the builder's list, it also checks that the modules beside `app.py` are exactly those of the expected mode, that `build_mode.py` holds that mode and version and nothing else, that no name occurs twice, and that there is no compiled copy or nested archive. A Direct package with any file named after a mailbox fails, and so does a package checked as the other mode. A Direct payload holds `app.py`, `build_mode.py`, `usb_profile.py` and the engine `messenger.py`. A Private payload adds the six `mailbox_*.py` modules. `rnode-messenger --check` imports what its mode has from the installed directory.

`python3 -IB linux/test_discovery.py` checks the peers window and the two worker requests without a display, with synthetic snapshots and with this tree's engine over stand-ins for Reticulum, and `--tk` draws the real controls on a display with a recording worker. Neither uses an interface, an identity or the network, and neither is packaged.

`python3 -IB linux/test_desktop.py --peers`, in a Private tree with a display server, runs only the workflow described under **The workflow as tested between two clients**: two windows with their own messaging processes and real Reticulum and LXMF on IPv4 loopback, disposable profiles, no lowered stamp cost, one announcement and one text each way and three route requests. The one run took 195 seconds, and the check ends itself within twenty minutes. The ordinary run of `test_desktop.py` leaves it out, and a Direct tree skips it.

To test an installed package with a display server, run `python3 -B linux/test_desktop.py /usr/share/rnode-messenger`. You can also pass the extracted application's directory. The tests use disposable profiles, send messages between two desktop clients on IPv4 loopback, and verify acknowledgements. They also close the clients with a draft, a send in progress, a failed history save and a paused messaging process, and recover after Reticulum rejects a profile at startup and after the messaging process is killed while stamp jobs run. They also kill it with a draft waiting and with a send in progress, choose **Reconnect**, and check that nothing is sent until the test sends it again. Without an engine, they open **Saved messages** on a missing, empty, full, oversized, damaged, locked and unprotected profile and compare every file's digest and modification time before and after. They also check **New messages**, the status in the title bar, the keyboard, the address caption, selecting and copying the own address, and the notice for a refused route with the room it leaves the conversation, with text half as large again. In windows sized as on an 800 by 600 screen, at three text sizes, a recording engine stops with a draft waiting, with a send in progress and with unsaved history. The tests check that the newest message, the draft, the recipient and the explanation stay readable and can be copied through resizing, and that nothing is sent or started unasked. Only the local test profiles change Reticulum stamp costs. The tests do not access a radio. To check address handling, drafts, focus, closing, recovery and Reconnect after an unexpected stop, the verification banner, when **Saved messages** is refused and how long the notice for a refused route stays, all without a display or network, run `python3 -IB linux/test_states.py`. It drives the app with recording stand-ins for Tk and the messaging process. In three of its checks the engine's own `send` and `status` answer the window, over stand-ins for Reticulum and LXMF, with a history write that fails on request and a clock the check sets. Nine checks cover the mailbox window. They verify explicit approval, the exact addresses and choices sent, local sender filtering in the review text, removal off by default on each page, cancellation, expiry, late or malformed replies, session changes and how the window stays closed after a failed **Send**. In the desktop tests the mailbox window is shown at two text sizes with a recording engine. A second test holds the real messaging process loop in a check that never ends by itself and releases it by **Cancel**, by moving the keyboard away, by a close request and by killing it. A third lets the real engine refuse a page for an unknown sender before any node is contacted. None of these contacts a propagation node. `tests/mailbox/exercise.py` in the repository does that on loopback for the engine alone. Both test files run as the mode in the tested folder's `build_mode.py`, name it in their first line and print **SKIP** with the reason for each check that belongs to the other mode. A Direct folder skips the mailbox checks and the two desktop tests that bring their own Reticulum profile. `python3 -IB linux/test_states.py private` runs the state checks as Private in the source tree. It cannot make a Direct folder Private: the mode is set for that one test process, whose engine and mailbox are stand-ins. For the Private desktop tests, pass the application folder of a Private package. Further state checks cover the six state labels, version 1 history with messages a mailbox fetched earlier, a messaging process that refuses the window of another build and every request its mode does not serve before it imports anything, the USB profile and each kind of file and port it refuses, and **Connect** and **Reconnect** on that profile. In a Direct folder the desktop tests add `usb_start`: the real messaging process over a stand-in engine, with a pseudo-terminal as the serial port. The desktop tests also show the setup screen with the local profile ticked and the question for a USB profile with text half as large again, and check that **Connect**, **Yes**, **No** and every line of the question can be reached. Nothing in either file opens a real serial device.

## Licensing

Original application code is MIT. Reticulum and LXMF carry the Reticulum License, including its usage restrictions. pySerial carries BSD-3-Clause. See `/usr/share/doc/rnode-messenger/copyright` after installation, or the exact versioned notices in this source directory and the repository LICENSE. The MIT grant covers the original code only.
