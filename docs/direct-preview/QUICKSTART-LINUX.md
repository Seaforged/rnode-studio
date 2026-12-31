# Linux quick start · Direct preview

For the person at the Linux desktop. You need a desktop session on a supported distribution, one radio on USB prepared as in the [board quick start](QUICKSTART-BOARD.md) and a contact at their own client at the same time, with another way to talk to you. Keep Messenger open and check that it shows **Interface online** while you wait for a reply. The [phone quick start](QUICKSTART-PHONE.md) has the same eight parts.

Use the [Linux USB instructions and configuration template](../../linux/README.md#direct-set-up-one-rnode-on-usb) alongside this page. The package installs that guide as `/usr/share/rnode-messenger/README.md`, also on minimal installations that leave out `/usr/share/doc`, and a message about the configuration file names that path.

This preview still needs native hardware qualification. A step marked **[HW]** needs a real board in front of you and has not been run on one. [The last section](#what-was-checked-and-where) says what was checked without a board.

## 1. Identify the build and the board

1. **Check the file.** Before installing, compare the package SHA-256 with the one supplied by the build owner: `rnode-messenger_0.1.0.alpha67.1-1_all.deb` on Debian or `rnode-messenger-0.1.0.alpha67.1-1.noarch.rpm` on RHEL. `alpha67.1` is Direct and `alpha36` is Private. The file name writes the version with a dot. The package itself carries `0.1.0~alpha67-1`.
2. **Install one package.** Direct and Private are the same package, `rnode-messenger`, so installing either replaces the other. Close every Messenger window first, then install as the [Linux guide](../../linux/README.md#install-upgrade-and-remove-on-debian-and-rhel) describes. Both package managers put Direct 35, Private 36, Direct 50, Direct 52, Direct 58, Direct 67 and Direct 67.1 in that order before `0.1.0`.

   | You have | You install | The package manager sees | Command |
   |---|---|---|---|
   | Nothing, or an earlier alpha | Direct 67.1 | An install or an upgrade | `sudo apt install ./rnode-messenger_0.1.0.alpha67.1-1_all.deb` or `sudo dnf install ./rnode-messenger-0.1.0.alpha67.1-1.noarch.rpm` |
   | Direct 67.1 | Private 36 | A downgrade to the previous Private build | `sudo apt install --allow-downgrades ./rnode-messenger_0.1.0.alpha36-1_all.deb` or `sudo dnf downgrade ./rnode-messenger-0.1.0.alpha36-1.noarch.rpm` |
   | Private 36 | Direct 67.1 | An upgrade | Use the Direct install command above |

   Private 36 lacks the same-ID retry in Direct 67.1. Sending unconfirmed text again in Private 36 can create a second copy. Check with your contact before resending.

   A window that stayed open through an install starts nothing afterwards and says **Messenger was updated or replaced while this window was open.** Close it and start Messenger again.
3. **Check what is installed.** Run `rnode-messenger --check` as your ordinary desktop user. The output must name `0.1.0~alpha67.1-1 direct`. The package adds no group, device rule or service.
4. **Know what an earlier profile brings.** Installing, upgrading, downgrading and removing leave `~/.local/share/rnode-messenger` alone. The identity, its LXMF address and the saved messages stay, and **Saved messages** shows them without connecting. Back the folder up privately first. A Direct build starts a radio only from a `reticulum/config` that is exactly the one-radio template of step 9. A file written for a Private build or for another Reticulum program is refused, with the line or option named, and stays as it is. Move it out of the profile and write the template in its place. Messenger never edits that file.
5. **Find your board, not just a name.** Disconnect Studio and every other radio client, and connect this one radio only.
   - Run `ls -l /dev/serial/by-id/` before and after plugging the board in. The entry that appears is yours. **[HW]** It links to the device of the moment, such as `../../ttyACM0`. That number can move to another device at the next replug, so the configuration takes the full `/dev/serial/by-id/…` path.
   - That name describes the USB adapter chip. Two boards of one model can carry the same name, and neither Messenger nor the driver can tell which board or firmware is behind it. `udevadm info -q property -n /dev/ttyACM0 | grep -E 'ID_VENDOR_ID|ID_MODEL_ID|ID_SERIAL_SHORT|ID_PATH='` shows the adapter's USB identifiers and the socket it is plugged into, and `/dev/serial/by-path/` names that socket. **[HW]** These tell two adapters apart. They do not identify the radio either.
   - Identify the board itself in Studio and on its display, as the board quick start describes. Then choose **Disconnect** in Studio, close its tab and leave the cable where it is until part 3. **[HW]**
   - If plugging in adds no entry, the cable may carry power only, or the kernel has no driver for the adapter. `sudo dmesg | tail` shows what the kernel saw. **[HW]**

## 2. Prepare the stamp once

6. Nothing to do yet. The first stamp is made after your first **Announce** in part 4 and can take several minutes of CPU time.

## 3. Connect and consent

7. **Check access before you start.** This opens nothing.

   ```sh
   port=/dev/serial/by-id/REPLACE-WITH-YOUR-ADAPTER
   ls -lL "$port"   # the group in this line owns the device: dialout on Debian, Ubuntu and RHEL
   id -nG           # your groups
   [ -r "$port" ] && [ -w "$port" ] && echo "this user may open it"
   ```

   If the last command prints nothing, Messenger will say **Your user may not open** the device, where other programs say **Permission denied**. An administrator adds you to the group with `sudo usermod -aG dialout "$USER"`. Sign out and in again, then repeat the check in a new terminal. If the group is still missing, restart the computer. Do not run Messenger with `sudo` or as root and do not change the device's permissions. Messenger changes neither, and the package installs no rule. **[HW]**
8. **Free the port.** Only one program can use it.
   - Messenger looks before it asks. **… is open in another program**, followed by a name and a process number, means a program of yours holds the port. In Studio choose **Disconnect** and close the tab, because the browser keeps the port while the tab is connected. Close `rnsd`, Sideband, NomadNet, MeshChat or a serial terminal in the ordinary way. Then choose **Connect** again.
   - Messenger cannot see another user's program or a system service. A modem manager can hold a newly plugged port for some seconds: wait and try again. Where the `psmisc` package is installed, `sudo fuser -v "$port"` lists every holder. **[HW]**
   - The pinned driver takes no lock on the port. Two programs on one port corrupt each other's traffic without any error, so a start that works does not prove that the port was free.
9. **Write the profile.** Create the private profile directory and write the complete `reticulum/config` with the USB path and all five radio values as the Linux guide shows. Match frequency, bandwidth, spreading factor and coding rate to the phone. Power is each radio's own. A Studio export alone is incomplete.
10. **Connect.** Start the client, enter a display name, tick **Use my RNode on USB** and choose **Connect**. Read every setting in the question. Under **Serial port** it shows your path and, after **now**, the device behind it at this moment: compare it with step 5. **No** is the default. Choose **Yes** only if the file, the device and the radio values are the ones you prepared. A started radio can transmit protocol traffic by itself. If the screen says **Nothing was started**, the text after it names what to fix: the configuration file, a missing device, another program holding the port, or your access to it.
11. **Wait for Interface online.** This confirms only the local interface. The radio gets one attempt, a few seconds long. If that fails, Messenger stops the messaging process, returns to setup and says which of these happened. It never tries again by itself.

    | The line begins | What it shows | Do |
    |---|---|---|
    | **The device at the serial port did not answer as an RNode** | The driver's queries went out once. The radio was not asked to switch on. | Check the cable and the `port` line, and look at the radio in Studio. A board plugged in a moment ago may still be starting. |
    | **The radio was asked to switch on once and did not confirm** the settings it names | Messenger then asked once for off and goes by the radio's last report within one second: either **it reported that it is off**, or **It did not confirm that either. It may still be on**. If the port was lost or the board restarted first, the line says **Then the port was lost or the radio restarted, before an off request**. | Check standby on the board. **[HW]** Compare the five settings with what this radio supports. |
    | **The radio's serial port was lost or the radio restarted during the start** | The port failed, or the board restarted with its port still there, after the device had answered. The line says whether the radio had been asked to switch on by then, or was being asked. If so, it was not asked to switch off. | Check standby on the board. **[HW]** Then check the cable. |
    | **The radio did not start within 45 seconds** | The messaging process gave no answer and was ended. What the radio had been told by then is not known. | Check standby on the board. **[HW]** |
    | **Messaging stopped before it connected** | The messaging process itself ended during startup. | Check the profile, the port and the firmware. |

    After each of these, **Connect** asks the whole question again. A board that takes the same port name in the meantime is not queried, set up or switched on before you answer **Yes**.

## 4. Exchange and check full addresses

12. Click **Copy** and give your LXMF address to your contact over a channel you trust. Take theirs the same way. Compare all 32 characters, not the first few.
13. Both of you choose **Announce**. Wait while **Local stamp pending** counts, until **Local stamp ready**.

## 5. One message each way, checked in both inboxes

14. The phone's `Synthetic test message 1` appears under Conversations. Select it: it shows as **Received** with the sender's full address. Compare the address and tell your contact that it arrived.
15. Paste their address into **Recipient LXMF address**, type `Synthetic reply 1` and choose **Send**.
16. Your message reads **Queued · awaiting confirmation**, then usually **LXMF acknowledged · inbox unconfirmed**. Neither confirms it appeared in the other inbox. Ask your contact whether their inbox shows it as **Received**. The exchange is complete when each of you has seen the other's message in your own inbox. Both clients use the labels in [Wording](WORDING.md).

## 6. If the link drops

**Check with your contact on another channel before sending again.** An acknowledgment for a later copy does not settle an earlier one. Direct checks all matching outgoing entries still in history. If the original is gone, **Send** can create a new ID without warning. Never change the text just to get past a refusal.

| You see | Do |
|---|---|
| A banner with **Reconnect** | Messaging stopped by itself. Read the banner, then choose **Reconnect**. It shows every setting again, says whether they changed since you connected, and asks, with **No** as the default. The radio again gets one attempt. Both of you announce again. A new message that is acknowledged says nothing about an earlier one. |
| **Stopped**, and a line that begins **The radio's serial port was lost or the radio restarted** | The cable, the port or the board failed, or the board restarted with its port still there. Messenger closed the port and opens nothing by itself. The radio was not switched off. Check standby on the board. **[HW]** Run `ls -l /dev/serial/by-id/` again, choose **Reconnect** and compare the device after **now** in the question. |
| **Delivery unconfirmed** during a session or after a stop | Your message may have arrived. Wait for your contact to confirm it is missing. Open that conversation with an empty message box, then choose **Retry unconfirmed…** beside **Send**. It shows the newest such message in full, without retyping. If the button is missing, the message cannot be retried safely. Save any other draft elsewhere before clearing the box. |
| **Retry same message?** | Check all 32 address digits and the message text. **Cancel** is the default, and Escape also cancels. **Retry** reuses the original ID to help the recipient drop a second copy. A duplicate is still possible. |
| **A copy of this text to this address is still queued** | Wait for its outcome. |
| **An earlier copy of this text to this address has no known outcome** | More than one copy may be unresolved, or the original may lack the information needed for retry. Your draft stays. Stop and check with your contact. |
| **Stopped** again after **Reconnect**, with a line from step 11 | That attempt failed. Your draft is kept and **Reconnect** is offered again. |
| **Cannot save history** or **Could not save history** | The disk with your profile is full or cannot be written. Free space or fix the profile's permissions before you close or reconnect. Messages that arrive meanwhile are acknowledged to their sender, and some may be kept only in memory. A message is marked **Save not confirmed** when Messenger cannot tell whether it was saved, **Not saved** when it was not, and **Status update not saved** when its latest status was not. The warning explains the marks you can see. The marks go once a save succeeds. **Send** and **Retry unconfirmed…** stay unavailable until then. A refused **Send** keeps your text and sends nothing, and the warning says so until saving works or you change or empty the box. Closing asks first and names the marked messages. If a message arrives or a label changes while that question is open, the question closes so that you can read it first. If the final save is uncertain, read the messages marked **Save not confirmed** before closing. Reopen **Saved messages** and ask contacts to resend only what is missing. |
| **Send status may be incomplete** | Messenger accepted your message and does not send it again by itself. Messages marked **Not saved** or **Save not confirmed** may be missing after a restart, and those marked **Status update not saved** may show an earlier status. The marks go, and **Send** returns, once a status check succeeds. Check the conversation before resending. |
| **Possible duplicate** | A send failed, its result was uncertain, or an earlier match for this draft was acknowledged or left history. After 200 distinct matches in one draft, Messenger asks before any new send. **No** is the default. **Yes** requests a new message with a new ID. Choose **No** if you meant to retry the original. |
| **Send status changed** or **Cannot safely retry this message** | Check the conversation again. A refused retry does not create a new message. If delivery is still being checked, wait. |
| **Not sent: no route to this address yet** | Ask your contact to choose **Announce**. A route does not confirm receipt or send your draft. Check the address and the original message again. |
| A count of held unverified messages | Ask the sender to announce. |

Do not unplug or swap the radio while the client is open. If it happens anyway, Messenger ends the session as the second row says and leaves whatever appears at that port alone. Pulling the cable does not switch a radio off: a board with its own battery keeps running with its radio as it was. The question names the port and the device now behind it. It cannot prove which radio that is.

## 7. Drafts

Text in the message box and the recipient stay through an unexpected stop and through **Reconnect**. Reconnecting does not send the draft. If the banner says the handoff to LXMF is uncertain, check with your contact and follow [part 6](#6-if-the-link-drops).

Closing asks first if it would discard a draft or a message still being sent, with **Keep open** as the default. If the stop cannot be confirmed, the window stays open, says what remains unknown and keeps the text so that you can copy it. A draft is not kept across a restart: copy the text first if you need it.

## 8. Stop

Close the client before unplugging the radio, swapping boards or opening Studio. A normal close asks the driver to turn the radio off and does not wait for the radio's answer. A killed messaging process cannot send that request. If the port fails while Messenger is closing, the window stays open and says **The radio's serial port was lost or the radio restarted**. Close again to exit. **Messenger could not confirm that its connection closed cleanly.** means part of the connection reported an error as it closed. Warnings about history and the radio appear separately.

Unplugging is not a way to switch a radio off, because a board with its own battery keeps running. Check standby on the board. **[HW]** If the board stays active with no client connected, power it off as the board quick start describes.

**Saved messages** on the setup screen shows earlier messages without connecting. After a restart you review and approve the USB configuration again.

No mailbox check, delayed delivery or background service is in the Direct preview. The Reticulum TCP server mode is tested separately. A Windows peer, an extracted package or a related distribution does not stand in for the named distribution.

## What was checked, and where

Earlier Linux alpha checks used a virtual 800 by 600 desktop, with the application unpacked from the built packages and a simulated radio on a pseudo-terminal, at ordinary text size and at 150%. These checks do not qualify Direct 67 on hardware.

- The question and each line of step 11 that names the radio, at both text sizes, with a record of what the port was sent in each case.
- A port lost during a start, during a session and during a close, with another simulated board taking the same port name. That board was sent nothing before a new question was answered **Yes**.
- The draft and the recipient through an unexpected stop, **Reconnect** and a close that could not confirm the stop. A send without a known outcome was never repeated unasked.
- The earlier Direct 35 and Private 36 packages were installed, upgraded, downgraded and removed in a throwaway folder without dependency checks. Private 36 now sorts before Direct 67.
- The Direct package installed with `dpkg` into a throwaway folder the way a minimal image installs it, without `/usr/share/doc` apart from the copyright, and started by a user who is not root from its launcher and its menu entry. The guide named on the setup screen was still there, and a profile, its identity and its saved messages carried over a reinstall.
- In an earlier build, choosing **No** at **Possible duplicate** sent nothing.
- A later check ran the package's own engine with real Tk controls on two simulated radios, at both text sizes. The proofs of a message were withheld until it showed **Delivery unconfirmed**. **Retry unconfirmed…** then left a draft alone and sent nothing. In **Retry same message?**, the address, the text and both buttons were on screen, with **Cancel** holding the keyboard. **Cancel** sent nothing. **Retry** sent the original ID once, and the other party kept one copy.
- The status at the top right at 150%: it keeps every word. Where it does not fit beside the name, the name gives way.

Not shown by any of that, and still needed on the named distribution with a real board: **[HW]**

- The names under `/dev/serial/by-id`, the group check of step 7, `udevadm`, and a port held by Studio or a modem manager.
- What a real RNode does when its cable is pulled or it restarts, with and without a battery, and what standby looks like on its display.
- An installation with `apt` or `dnf`, with its dependencies and the desktop menu.
- One message each way over the radios.
