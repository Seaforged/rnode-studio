# RNode Messenger for Linux

An unsigned alpha desktop client for direct Reticulum LXMF text messages. This is a separate application from the browser-based RNode Studio configurator. Use a dedicated test profile. No radio or phone is required to try messaging over a Reticulum TCP server.

## Install

Download the DEB or RPM with its matching SHA-256 receipt. In that folder run the appropriate pair of commands. Compare the digest with the one published for your build. The receipts do not authenticate a publisher.

Debian 12 or newer is a target. The DEB also targets Ubuntu 24.04.

```sh
sha256sum -c rnode-messenger_0.1.0.alpha6-1_all.deb.sha256
sudo apt install ./rnode-messenger_0.1.0.alpha6-1_all.deb
```

For Red Hat Enterprise Linux 9 or newer, use a graphical installation with the Python Tk bindings and Python cryptography packages available from your configured repositories.

```sh
sha256sum -c rnode-messenger-0.1.0.alpha6-1.noarch.rpm.sha256
sudo dnf install ./rnode-messenger-0.1.0.alpha6-1.noarch.rpm
```

Run `rnode-messenger --check` to check imports. Open **RNode Messenger** in the desktop menu, or run `rnode-messenger` as your ordinary desktop user. A working X11 session or XWayland is required. These packages depend on the distribution's Python 3.9+, Tk and cryptography 3.4.7+. The pinned, platform-independent RNS, LXMF and pySerial modules are private to the app. Neither package has an installer script or invokes pip.

## Exchange a message

1. Enter a display name and a trusted Reticulum TCP **server** host and port. A raw RNode Wi-Fi modem endpoint uses a different protocol. The default port field is 4242 and can be edited.
2. Click **Connect**. A dedicated profile and persistent LXMF address are created on first use. Wait for **Interface online**. This means a Reticulum interface is active. Peer reachability and message delivery still require separate confirmation.
3. Click **Copy**. Exchange your 32-digit LXMF addresses on a channel you trust. Verify the full address before sending. On both clients, click **Announce** when ready to share your address and display name. If **Local stamp pending** appears, wait for **Local stamp ready** on each client. The timer tracks elapsed waiting time. Generating the first stamp can take several minutes of CPU time. A ready stamp only confirms local availability. Ask the other person to confirm receipt of your first message.
4. Paste the other person's LXMF address into **Recipient LXMF address**. Spaces, line breaks and the `<…>` brackets Reticulum prints around an address are ignored. Anything else, such as a prefix or a second address, is rejected. Type a message of up to 2,048 UTF-8 bytes and click **Send** or press Ctrl+Enter. Keep both clients open. If a path is missing, ask the peer to announce and try again. The first-contact reminder appears until you receive a message from that contact. Messenger includes your display name when you choose Announce. Reticulum can reply to path requests automatically.
5. Incoming messages appear in Conversations. The dot denotes incoming history outside the open conversation. Select an entry to see its full address and messages. Direct messaging requires the recipient to be reachable. There is no propagation node or background service here.

**LXMF acknowledged · inbox unconfirmed** means the remote LXMF service acknowledged the message. The recipient's app can still filter or discard it. Only the recipient can confirm whether it appeared in their inbox or was read. **Queued** means sending is pending. **Unconfirmed** means this app cannot verify a protocol acknowledgement.

Messenger accepts signed direct and opportunistic text. A message from a sender whose identity is unknown cannot be verified yet. It is held in memory, never shown, and a banner counts the messages waiting. Ask the person messaging you to click **Announce**. Messages expire after 15 minutes. If eight messages from one source or 32 overall are waiting, the next unverified message over that limit is discarded. The banner counts expiry and overflow during this session. Closing the client clears remaining held messages. They did not reach your inbox, although their sender may already see **LXMF acknowledged · inbox unconfirmed**.

## Profile and radio setup

The default profile directory is `~/.local/share/rnode-messenger`. With an absolute XDG_DATA_HOME, the app uses `$XDG_DATA_HOME/rnode-messenger` instead. The profile must belong to your user and have mode 0700. It contains the identity, private keys, transport state and up to 200 recent messages. Local history is plaintext. Protect the directory and back it up privately after closing the client. Avoid sharing profiles between devices. Uninstalling does not remove this data.

To use your own RNode interface, place a dedicated, trusted Reticulum configuration in `reticulum/config` inside this profile before starting the client. Select **Use my local Reticulum profile**. The configuration defines your interfaces and may produce radio traffic. Ensure the authorized radio parameters, antenna and device permissions are correct. Close any other application holding the serial port, including Studio. Use **Connect** only when ready to bring those interfaces online. Restart the client to change profiles or connections.

To remove the desktop application, use `sudo apt remove rnode-messenger` or `sudo dnf remove rnode-messenger`. No hardware settings are modified by installation or removal.

## Rebuild from the repository

Both package managers see version `0.1.0~alpha6-1` so the prerelease sorts before the stable version. The builder uses `0.1.0.alpha6-1` in download filenames and matching checksum receipts.

Use a Linux build host with Python 3.11 or later, pip, GNU ar (binutils), dpkg-deb and rpmbuild. From the repository root, run as an ordinary user.

```sh
python3 -m pip download --only-binary=:all: --no-deps --require-hashes -r linux/requirements.txt -d wheels
python3 -IB linux/package.py wheels out
python3 -IB linux/check_packages.py wheels out
```

The only network step is downloading the three pinned wheels. The builder verifies their hashes again. The output directory must be new. The optional SOURCE_DATE_EPOCH controls package timestamps. The verification script additionally needs rpm, rpm2cpio and cpio. It checks exact payloads without installing system-wide.

To test an installed package with a display server, run `python3 -B linux/test_desktop.py /usr/share/rnode-messenger`. You can also pass the extracted application's directory. The tests use disposable profiles, send messages between two desktop clients on IPv4 loopback, and verify acknowledgements. Only the local test profiles reduce Reticulum stamp work. The tests do not access a radio. To check address handling, drafts, focus and the verification banner without a display or network, run `python3 -IB linux/test_states.py`. It drives the app with recording stand-ins for Tk and the messaging process.

## Licensing

Original application code is MIT. Reticulum and LXMF carry the Reticulum License, including its usage restrictions. pySerial carries BSD-3-Clause. See `/usr/share/doc/rnode-messenger/copyright` after installation, or the exact versioned notices in this source directory and the repository LICENSE. The MIT grant covers the original code only.
