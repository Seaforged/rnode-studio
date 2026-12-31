# Private mailbox deposit acknowledgments

The Windows and Linux senders use the same single-use approval in
`messenger/mailbox_submit.py`. The sender gives the operator one envelope.
A valid link proof acknowledges that packet. Check the operator store
separately for persistence and the recipient inbox separately for delivery.

## One lost proof

Use pinned RNS 1.6.2 and LXMF 0.9.4 from an isolated test environment.
From the repository root run

```sh
python -IBu tests/mailbox/submit/exercise.py --fast-discovery
python -IBu tests/mailbox/submit/exercise.py --fast-discovery --drop-first-proof
```

Both cases use three loopback processes with disposable identities. Only
discovery uses a lower test cost. The propagation stamp cost stays at 16.
The recipient exits before the sender submits. The second case discards the
first explicit proof matching the deposit hash and link. It requires a second
identical proof, a validated sender receipt, one outgoing deposit, one operator
receive and one durable inbox row after two manual checks.

## Operator support and limits

The backup requires a cooperating private operator. On a new router call
`mailbox_proof.enable_backup_proof(router)` once before
`router.enable_propagation()`. The ordinary upstream daemon and the S20
recipient do not install this option. The lab flag in `participant.py` is for
the disposable operator process only.

The operator waits four seconds after LXMF requests its first proof. It can
issue one further proof of that same packet if the original inbound link is
still active. A delayed link close can cause an extra proof even after the
sender saw the first one. The operator keeps only one timer at a time.
Overlapping deposits still get their normal proof. Resource transfers,
rejected envelopes and closed links get no backup.

The sender reserves 12 seconds inside the original approval before handing
over a packet. If preparation takes too long, it stops before transmitting
the envelope. A failed or missing proof after handoff leaves the attempt
unresolved. Check with the recipient before clearing the warning. A fresh
review alone cannot retry an unresolved deposit.
