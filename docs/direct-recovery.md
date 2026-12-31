# Direct delivery after an interruption

## What to expect

A radio can respond to local status checks even when Reticulum has no current route to a recipient. The contact's public identity can remain known after that route disappears. A cached path alone cannot establish that the other person is online.

If Send reports that it requested a path, the draft stays in the editor. Messenger observes the cache for up to 30 seconds. A matching path can change the notice, but only a new tap submits the text. Check the full address again. If a message already entered the queue, check its status and confirm with the recipient before making another attempt. An uncertain handoff can still receive a late receipt.

Wi-Fi reception may stop when Android limits the app in the background. [Android documents network and wake lock restrictions during Doze](https://developer.android.com/training/monitoring-device-state/doze-standby). A foreground service and a CPU wake request cannot guarantee continuous reception. The direct session has no remote mailbox. On return, check the local radio details, verify that your original network and board are still selected and try a **new** short message. The local recovery timer starts when the client detects the loss. Any earlier gap in checks remains a separate measurement.

## Opt-in LXMF mailbox prototype

**Private Android Alpha 31 adds [manual receipt](../android/README.md#retrieve-delayed-messages-in-private-alpha-31)** to the live inbox. Alpha 30 did not package the mailbox modules. Direct sends remain the default and the only send option in this Android build. An independent sender must place the envelope on a separately powered node. Alpha 31 has no saved enrollment, automatic conversion, delayed resend, new battery permission or background retrieval. It can retrieve after wake. It does not run a propagation node.

The private [Linux desktop candidate](../linux/README.md#private-builds-only-check-a-private-mailbox-for-delayed-messages) also offers manual receipt. Both clients request a recipient-wide list. Each page can download and decrypt up to three envelopes from any sender before local filtering. Only verified text from the approved sender can enter the inbox or qualify for a removal request.

### What the prototype does

[check_mailbox](../messenger/mailbox_sync.py) runs one manual fetch in a worker. Its caller supplies the open inbox, recipient delivery address, expected sender delivery address, pinned propagation address, a live approval check and a cancellation event. These inputs represent trusted decisions in the isolated experiment. They do not implement user enrollment. Losing consent, foreground ownership or the connection must invalidate the operation permanently. Each page needs a new decision.

- A known sender, known operator identity and cached route to that exact propagation node are prerequisites. The client opens a dedicated link and verifies its remote identity before identifying the local profile. A request can expose that identity to the operator. The link closes after the check.
- The client lists at most 64 IDs, then requests up to three bodies. An in-memory continuation skips IDs already examined for that profile, sender and node. It carries no authority. Discard it to revisit a skipped item. A larger list requires operator attention. The first version cannot ask the node for a partial listing.
- [Envelope admission](../messenger/mailbox_receive.py) verifies the requested transient ID, local destination, signature and expected sender. It accepts plain UTF-8 text up to 2,048 bytes in an envelope up to 8,192 bytes. Unsupported titles, extra fields, mismatches and unresolved identities leave the copy remote.
- [Inbox storage](../messenger/mailbox_store.py) writes through the existing history format. A separate disk read compares the text, stable message ID, sender, direction, state and deduplication entry. Relisting a verified row does not insert it twice. An older message ID can remain in the duplicate list after its row has rotated out of the inbox. When disk and memory agree, the client skips that item, leaves its remote copy intact and permits a new decision for the next page. If saving this page evicts an earlier row, that row is excluded from the page count and the removal request. The operator address and transient ID live only within the check and its optional continuation. Power-loss durability of the directory update on Windows remains unverified.
- Remote removal defaults to **off**. Explicit cleanup rechecks the stored rows and current approval, then hands off only verified IDs while history rotation is excluded. No response wait holds the inbox lock. The client checks consent again after probing the profile and link. Once handed off, a request cannot be recalled. Even an empty reply cannot prove that the node deleted anything or that no copies exist elsewhere.

The client accepts one operation at a time with a 60-second decision deadline and no automatic retry. The three response limits total 32,608 bytes. Count and item limits also apply after decoding. RNS may allocate temporary resources before application validation. A stalled filesystem operation or teardown can outlast the deadline. These limits do not guarantee a process memory ceiling, a network byte budget or a hard return time.

### Proposed enrollment and sending flow

1. **Set up a mailbox** on a separate settings screen. Check the operator and full LXMF propagation destination through a trusted channel. Display the operator's retention rules, forwarding policy, storage and transfer limits and any cost. Warn that a node can observe delivery addresses, timing and traffic size. A name or a familiar Wi-Fi network is insufficient. Never choose a node from nearby announcements. Initially support one pinned node per profile.
2. **Enroll both ends.** The receiver explicitly opts into collection on that node. Share the receiver's delivery address and chosen propagation address separately from radio credentials. Verify an invitation out of band. Require the sender to confirm the full pair. Before offering this outside a controlled test, require verifiable, current recipient consent tied to that pair, with expiry and revocation. Do not infer consent from a direct message. No new invitation format is approved here.
3. **Send a new text.** Keep the default button direct. A separate **Send via mailbox** action reviews the exact recipient, node, text and data cost. Disable it if the profile, node, route or consent changed, compatibility is unknown, a handoff for that text is unresolved or a previous tap is still pending. Never move a queued, failed or uncertain direct send into the mailbox automatically. A node receipt says **Sent to relay · recipient unconfirmed**. It cannot establish retention, inbox delivery or reading.
4. **Check mailbox** manually with the app visible, a verified local link and the enrolled profile. Show progress, remaining budget and **Cancel**. Do not initiate a scan, firmware change, Wi-Fi approval, background session or automatic announcement. On stop, disconnect, profile change, expiry or revocation, invalidate the request and ignore late callbacks. Leave the direct session usable where safe.
5. **Remove mailbox** revokes local jobs, clears the enrollment and discloses any outstanding copies. When possible, request removal at the node separately and show its status. Never claim that disabling a setting deletes remote or replicated copies.

### Compatibility findings

The [LXMF 0.9.4 description](https://pypi.org/project/lxmf/0.9.4/) documents store-and-forward using propagation nodes, which can synchronize with other nodes. For the first experiment use one separately managed, private host with peer synchronization disabled and verified. No public node or real message. A battery-only modem running the current relay firmware is not a mailbox.

These findings come from the pinned Python implementation and [the current client](../messenger/messenger.py).

| Boundary | Observed behavior | Required control |
| --- | --- | --- |
| Receive admission | `_Inbox.incoming` accepts direct and opportunistic methods. It ignores propagated messages. | Preserve that rule for direct-only profiles. Accept a propagated envelope only through an active, authorized fetch for the intended local identity. The method flag alone is insufficient. |
| Selection | `set_inbound_propagation_node` raises `NotImplementedError`. Retrieval uses the configured outbound propagation destination. | Use one verified destination for both actions. Serialize operations. Bind responses to the current operation, identity, link and node. Do not switch nodes mid-transfer. |
| Transfer receipt | The propagated completion callback can arrive with `LXMessage.SENT`. | Keep separate states for submitting, relay receipt, uncertain handoff, failed, verified local save and cleanup pending. Never reuse the direct delivered state to claim recipient delivery. |
| Fetch budget | `request_messages_from_propagation_node` defaults to all messages. The list and download phases differ. | Always supply a positive count. Bound response bytes, list entries, individual messages, clock time, inflight operations and stored data independently. Reject an unsupported limit before use. |
| Removal | `message_list_response` can send known IDs as already held. `message_get_response` can request removal of returned items before a durable inbox commit. | Control both phases. Never tell a node that an item is held based only on a router cache hit, failed verification or receipt of bytes. |

A local check used the pinned fetch handler, a fake response link and a synthetic row. With the local ingest callback returning false, the handler still included the row in its removal request and marked the transfer complete. The default inbox also ignored a synthetic propagated callback while accepting the direct control. This proves the adapter gap. No actual node was contacted and no remote deletion was tested.

### Constraints for client integration

- Use the existing LXMF envelope, identity, addressing and signature checks. Do not invent a fallback transport. First demonstrate that a supported adapter can control acknowledgment and cleanup at the existing protocol boundary. If it cannot, stop before enabling the feature and review upstream compatibility. No global patching of vendor methods.
- Proposed first lab limits are one concurrent fetch, at most three texts, 64 KiB of aggregate response data, 60 seconds and zero automatic retries. Enforce the existing per-text and profile limits too. These numbers are proposals, independent of the default LXMF limits. Confirm list-only and resource transfer bounds before admitting a node.
- Record the local profile, pinned node, transient ID and validated message ID as distinct fields. Check the destination, source identity, signature, size and text before exposing content. Preserve the existing bounded first-contact verification rule. If verification is pending, leave the remote copy alone.
- Commit the inbox item and its deduplication record before allowing removal. Use a bounded, profile-scoped transaction or recoverable journal. Obtain explicit consent for the new persistent metadata. Do not add sender draft retention. On storage failure, keep the remote copy and report that no local save is confirmed.
- If the app stops after commit and before cleanup, retry only the cleanup on the next explicit fetch after verifying the saved item. A relisted envelope must not create a second card. Compare a previously verified stable ID even when a new transient ID appears. A stale or evicted record alone is insufficient evidence for removal. Never imply all copies have been erased.
- Keep stop, retry, access and timing checks independent from the direct Wi-Fi reconnect code. Do not renew a previous background grant by starting a mailbox operation.

### Reproducing the offline check

Run from the source root with RNS 1.6.2 and LXMF 0.9.4 installed.

```sh
python -IB -m unittest discover -s tests -p "test_mailbox*.py"
python -IBu tests/mailbox/exercise.py --retain-first
python -IBu tests/mailbox/exercise.py --retain-first --long
```

On 23 December 2026, 40 mailbox checks passed. Both isolated exercises passed with the final source. The signed delivery announcements were exchanged privately and validated in the fixture. Node discovery ran over loopback. The test used a destination cost and value of 8 and a propagation cost of 13. The node had automatic peering disabled, no configured peers and a peer limit of zero.

The receiving process exited before a synthetic deposit. The node stored a 43-byte packet in one run and a 2,048-byte resource in the other. The sender exited before the recipient returned. The first manual fetch retained the remote envelope. An explicit second fetch asked for removal after confirming the same local row. Inspection showed the node entry and its file were gone, a subsequent list was empty and the reopened inbox contained one correct row. An earlier resource run timed out waiting for the sender proof before retrieval. Its cause remains unresolved.

### Qualification before release

The [isolated exercise](../tests/mailbox/exercise.py) uses disposable profiles, the upstream LXMF sender and a private node on the same host. Repeat the offline recipient and restart check on separately operated hosts, with an independent unmodified client and normal deployment costs. Test missing keys, wrong recipient, substituted node, expired consent, cancellation, repeated list entries, late direct arrival, disk failure, interrupted writes before and after commit and lost cleanup responses. Inspect the node's retained set separately from client receipts and verify the configured replication boundary.

Then obtain a specific physical traffic and retention approval. Check Android to packaged Debian and RHEL clients in both directions, first awake, then with the receiver asleep and manually collecting after wake. Require exact inbox matches, durable restart, cleanup evidence and zero duplicate submissions. Run the original direct-only flows with enrollment disabled. These are open tests. A successful two-radio direct exchange cannot qualify a mailbox or multihop mesh.
