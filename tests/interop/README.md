# Direct LXMF interop check

Use a private test machine with Python 3.11, RNS 1.6.2 and LXMF 0.9.4 installed in the active interpreter or virtual environment. Run from the repository root.

```sh
python -IB tests/interop/check.py
```

The runner prints the SHA-256 of the shared Messenger source and the completed checks. Expect exit code zero and the final cleanup confirmation. It allows six minutes for participant replies, with additional bounded process cleanup. Allow eight minutes for an outer job timeout. Run one copy at a time on slower hosts.

The client uses a snapshot of this checkout's `messenger/messenger.py` for both process starts. The reference peer uses upstream RNS and LXMF directly. It never imports Messenger. Both processes use synthetic identities, private temporary folders and a single IPv4 loopback connection. The runner lowers Reticulum destination stamp work to 8 in those processes only. The reference peer enforces LXMF stamps at cost 8 and supplies a reply ticket.

The runner checks the following behavior.

- Both sides announce and learn each other's address.
- Short Unicode text and a 2,048-byte resource reach the Messenger inbox. The return messages have matching IDs and text, valid signatures, and a valid ticket stamp at the reference peer.
- The protocol acknowledges a 2,049-byte message and an opportunistic packet even though Messenger excludes both from its inbox.
- A separate destination accepts a signed link packet and withholds proof. The sender keeps the message queued during observation and marks it unconfirmed after a clean restart.
- The restarted client retains its delivery address and all five history rows. Temporary profiles are removed after the participants exit.

This checks application interoperability against the same upstream protocol libraries. It does not cover different protocol implementations, native installers, user interfaces, radios, production stamp timing, or whether a person read a message. An interrupted run can leave synthetic identity files in temporary storage. Keep those files private.
