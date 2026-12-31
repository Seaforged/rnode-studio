# Radio client (PC-side test participant)

The radio client is an LXMF participant for tests of the [Transport relay](../README.md). It runs on the same computer as the relay and reaches everything through it: when the relay also has a radio, the client is the PC end of a conversation with a phone on the other side of that radio. It has its own disposable profile and identity and one TCP client to the relay on 127.0.0.1. It runs no Transport, shares no Reticulum instance, listens on no port and opens no radio. It runs in the foreground for the number of minutes you choose and sends only what a command asks for.

It uses Messenger's own engine, `messenger/messenger.py` of this source tree, with the pinned rns 1.6.2 and lxmf 0.9.4. Addresses, identities, signatures, stamps and their costs are the ones Messenger uses. Nothing is lowered or switched off.

This is a test tool. Its original two-participant tests used a relay with no radio. It has also served as the Windows participant in the real two-radio phone exchanges, discovery and route checks, and same-profile host restart that [what has been shown](../../docs/network-quickstart.md#what-has-been-shown-and-what-has-not) summarises. These are separate records, kept on the project's private bench, not extra runs of the loopback benchmark below. See [Limits](#limits).

## 1. Prerequisites

The relay's venv, as in section 1 of the [relay guide](../README.md): Python 3.9 or later with rns 1.6.2 and lxmf 0.9.4 from `linux/requirements.txt`. The client loads `messenger/messenger.py` from the folder two levels above its own. The [network kit](../README.md#the-network-kit) holds that file and everything else the client loads, so the kit folder is enough. A source tree works the same way.

## 2. Recipe

Run from the folder that holds `transport-relay` and `messenger`: the kit folder or the source tree. The relay is already running and its `interface.config` names the port, here 4242.

```bat
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py create C:\Users\you\radio-client-test
venv\Scripts\python.exe -IB transport-relay\radio-client\radio_client.py run C:\Users\you\radio-client-test 4242 60
```

On Linux write `venv/bin/python` and forward slashes. `create` refuses any path that exists: every test starts from a new profile. `run` takes the profile, the relay's port (1024 to 65535) and the session length in minutes (1 to 1440). The identity is made at the first `run` and kept, so a second `run` of the same profile has the same address.

`run` answers with one JSON line and then waits for commands, one per line:

```
{"event": "ready", "interface": "TCPClientInterface 127.0.0.1:4242", "interfaces": 1, "transport": false, "shared_instance": false, "autopeer": false, "connected": true, "text_limit": 160, "ends": "2026-12-30 14:05"}
```

`connected` is false while the relay is not running. The client keeps trying every 5 seconds.

| Command | What it does | Answer |
|---|---|---|
| `address` | Shows this participant's public LXMF address, to compare with what the other side sees. | `address` |
| `announce` | Announces that address once. Reticulum sends it when its proof of work is ready. The first one after a start can take minutes. | `destination_stamp`: `pending` or `ready` |
| `path PEER` | Says what is known about PEER now. Sends nothing. | `path`: `known`, `missing_path` or `missing_identity`. For a known path, `hops` and `via`, the next hop. |
| `request PEER` | Asks the network for a path to PEER once. | `path`, and `requested` |
| `refresh PEER` | Drops the cached path to PEER, waits up to 5 seconds for it to go, then asks for a new one once. See [section 5](#5-recently-heard-peers-and-a-route-refresh). | `peer_lookup` |
| `discover on` | Starts listing the LXMF addresses whose announces arrive. Sends nothing. Off at every start. | The same four fields as `peers` |
| `discover off` | Stops listing and forgets the list. | The same four fields as `peers` |
| `peers` | Shows the list and the last refresh. Sends nothing. | `discovery_enabled`, `discovery_ttl_seconds`, `nearby_peers`, `peer_lookup` |
| `send PEER TEXT` | Submits TEXT to PEER as one direct message. | `submitted`, and for a submitted message its `id`, `state`, `pending` and `repeat_of` |
| `messages` | Lists every saved message. | For each: `id`, `direction`, `peer`, `text`, `state`, `pending`, and `signature` for a received one |
| `status` | Counts only. | `connected`, `sent` by state, `pending`, `received`, `pending_verification`, and `discovery`: `enabled`, the number of `peers` and the `lookup` status |
| `stop` | Ends the session. | The `stopped` line |

PEER is the 32-digit LXMF address the other side shows. The other side must announce before a first `send`: until its identity and a path are known here, `send` submits nothing, asks for a path and says so.

`via` is the Transport identity of the next hop. Through the relay it is the identity that `relay.bat status` prints, and the peer is 2 hops away.

The session ends at `stop`, at the end of input, at Ctrl+C or when its minutes are over. The last line says which, and lists the IDs of sent messages that are still unconfirmed:

```
{"event": "stopped", "ok": true, "reason": "stop command", "unconfirmed": []}
```

## 3. What a state means

| State | Meaning |
|---|---|
| `confirmed` | The recipient's Reticulum proved that it received this message's packet. This is the only state that says the message arrived. |
| `unconfirmed`, `pending` true | LXMF still has the message: it is opening a link or waiting for the proof. |
| `unconfirmed`, `pending` false | A copy left this participant and no proof came back, or the session stopped first. The message may have arrived. Ask the recipient. |
| `failed` | LXMF gave up and no copy left this participant, or the recipient refused the only copy. |
| `received` | A message for this participant whose signature LXMF validated with the sender's announced identity. `messages` never lists a message with any other signature state. |

A link that opens, a path that is known and a transfer that completes are not delivery, and the client reports none of them as delivery. To keep that exact, TEXT is limited to 160 UTF-8 bytes, which always fits one link packet: the proof of that packet is the recipient's own. Longer text would travel as a Reticulum resource.

A message from a sender who has not announced yet is kept in memory, for up to 15 minutes, until the sender's identity is known. `status` counts it as `pending_verification`. It is not listed, because its signature cannot be checked.

## 4. One saved copy, and no second send

Every submitted message is saved once in the profile, in `history.json`, under its message ID, before LXMF gets it. Its state changes in place. A received message is saved once under the sender's ID.

The client never sends a message again. It has no retry command, LXMF's own attempts all carry the same ID, and nothing is sent again after a restart: a message that was pending when the session stopped is saved as unconfirmed.

Sending the same text again is your decision and makes a new message with a new ID:

- While an earlier message with the same text to the same peer is pending or unconfirmed, `send` refuses. That message may have arrived, and a second one could be a duplicate for the recipient. Ask the recipient, or send a different text.
- After a `failed` or `confirmed` one, `send` submits a new message. Its answer lists the earlier IDs in `repeat_of`, so a repeat is always counted apart.

## 5. Recently heard peers and a route refresh

`discover on` makes the client list every LXMF delivery address whose announce Reticulum accepts while the list is on. Listening sends nothing: no announce, no path request and no message. The list is kept in memory only, holds at most 32 addresses, drops an address 600 seconds after it was last heard, and is emptied by `discover off` and at the end of the session. It is off at every start. Turning it off does not remove the paths Reticulum itself has learned.

`peers` answers with the engine's own fields:

```
{"ok": true, "discovery_enabled": true, "discovery_ttl_seconds": 600, "nearby_peers": [{"address": "<32 hex digits>", "display_name": "Transport test client", "age_seconds": 12, "path_state": "known", "hops": 2, "is_path_response": false}], "peer_lookup": null}
```

| Field | Meaning |
|---|---|
| `address` | The full LXMF address. Reticulum checked the announce's signature, and the client checked again that the announced key gives exactly this delivery address. |
| `display_name` | The name in the announce, or null. Anybody can announce any name. It is cut to 48 characters and stripped of control characters, and it is not checked against anything. |
| `age_seconds` | How long ago the address was last heard, by this computer's clock. The newest is listed first. |
| `path_state`, `hops` | What Reticulum's cache says now, as `path PEER` does. `hops` is null unless the path is known. |
| `is_path_response` | True if the last thing heard was a relay's answer to a path request, which repeats an older announce, and not the peer's own new announce. |

A listed address has announced itself. That does not make it a trusted contact, a peer that is near, reachable now, or one that received anything. A `known` path can be an old one: after the relay is replaced, the cached path still names the relay that left.

`refresh PEER` is for that case. It works for any address, listed or not, and needs a connected relay:

1. It refuses while a message for PEER is still pending, because a new path can release it. Nothing is dropped or requested then.
2. If a path to PEER is cached, it asks Reticulum to drop that one path and waits up to 5 seconds until it is really gone. Reticulum removes it a moment later by itself. No other path is touched.
3. If the path does not go, it stops: `status` is `blocked` and no request is sent.
4. Otherwise it checks the connection and the pending messages again and asks for a path once.

The answer and every later `peers` show one `peer_lookup`:

```
{"ok": true, "peer_lookup": {"address": "<32 hex digits>", "status": "waiting", "remaining_seconds": 30, "request_sent": true, "refreshed": true}}
```

| `status` | Meaning |
|---|---|
| `waiting` | The request was made and no path is known yet. The client watches for 30 seconds, without sending anything more. |
| `known` | A path is in the cache now. With `refreshed` true it was learned after the old one went. It is shown until the 30 seconds end, and then `peer_lookup` is null again. |
| `offline` | The relay connection is down at this moment. |
| `expired` | The 30 seconds ended without a path. It stays until the next `refresh`. A path can still arrive later: `path PEER` shows it. |
| `blocked` | The old path could not be seen to go. Nothing was requested. |

`request_sent` says whether this refresh made its one request. A second `refresh` of the same peer within 2 seconds answers with the same `peer_lookup` and does nothing. For another peer within 2 seconds it is refused. While a refresh waits, the client reads no other command, so `stop` and Ctrl+C can take up to 5 seconds.

A refresh never sends, repeats or re-addresses a message, and never announces. `known` is a path, not a peer that is online and not a delivery. The one request is Reticulum's own, with its own proof of work, which can take longer than the 30 seconds.

## 6. Waiting

The proofs of work are Reticulum's own and run at their normal costs, in Python, on one CPU core.

- The first announce of a session needs the destination's stamp. On the Windows test computer two participants learned each other's path 585 s after `announce` in this tool's one full test run. In earlier runs of the relay's own test, with the same libraries, it took from 10 s to 236 s.
- Every new link needs a stamp too, and rns 1.6.2 stops that work after 15 s. LXMF then tries again, up to 5 times per message. In the kept logs of 4 earlier relay test runs on that computer, 10 of 23 link attempts ended at that limit and the other 13 opened. In the relay's three final test runs, 1 of 12 messages ended as failed after all 5 attempts.
- In this tool's one full test run, 3 of 3 sends were confirmed, after 10.8 s, 65.8 s and 46.0 s. None ended as failed or unconfirmed.

These are counts from one computer with test programs on both sides. They are not a failure rate for any other computer, a phone or a radio link. A `send` can stay pending for several minutes, and it can end as `failed`. Then decide yourself whether to send again.

## 7. Private data

The address, message IDs, peers, heard addresses and names, and text appear only in the answers to your commands, on standard output. The `ready` line, error texts and standard error hold none of them. Reticulum's own log is switched off, as in Messenger.

The profile holds the participant's private identity and its messages. It is for tests only. Use synthetic text, keep the folder private and delete it after the test. Never point `create` or `run` at a Messenger profile: `run` refuses any folder that `create` did not make.

## 8. Test

```bat
venv\Scripts\python.exe -IB transport-relay\radio-client\test_radio_client.py
```

The test is in the source tree only, not in the kit. It starts a relay and two participants as separate processes on 127.0.0.1, with disposable identities in a temporary folder, and took 13 minutes in its one full run, most of it proofs of work. Allow 30 minutes. It checks signed text in both directions, the path through the relay's Transport identity, one saved copy per message at each end, a stop and restart with the same address and history, and the end of a one-minute session. If a send ends as `failed`, the test sends one more message with its own text and counts it apart. `Commands` alone runs in seconds: add that word to the command.

`Discovery`, added the same way, is a second run of its own: one participant lists the other after its announce, the relay is stopped and another relay with another Transport identity is started on the same port, the stale path is refreshed, the other participant announces again, and one text is sent before and one after. Each text is sent once.

## Limits

- The standalone two-participant test above runs on one computer over TCP. It is not a radio test and supplies no range, airtime or phone result. The separately linked attended field records exercise this client through a guarded radio host; their claims apply only to their exact artifacts and setup.
- It has run on Windows only. Its Linux paths have not run.
- With a radio in the relay, the client still has exactly one interface, the TCP client. Whether the phone is reached through the radio is shown by the relay's status and by `via`, not by the client alone. A two-radio path is not proof that a hop was necessary.
- The list holds what was heard while it was on. It is not a scan and finds nobody who does not announce. A refresh asks Reticulum for one path. It does not repair a topology, and a replacement relay with another identity on the same computer is not another radio route.
- With a profile that shares another program's Reticulum instance, a refresh is refused. The client's own profiles never do that.
- The client does not fetch from a mailbox or resend. It handles text of up to 160 bytes only.
- On Windows, Python's clock can measure a round trip on one computer as zero, which rns 1.6.2's resource transfer does not handle. The 160-byte limit keeps the client's own sends clear of it. A longer message sent to the client from a program on the same computer can still meet it.
