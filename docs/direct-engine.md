# Direct preview engine boundaries

## Starting Linux USB

The Direct worker checks the reviewed file and the selected board again on each Connect or Reconnect. It passes a private absolute profile path, a display name and the complete reviewed UTF-8 bytes to `messenger.start_linux_usb(storageDir, displayName, approvedConfig)`. Use the same JSON result handling as `start`. Stop on a refusal or a missing method. Never substitute a call to raw custom mode.

The shared engine accepts at most 16 KiB and checks the parsed shape and radio settings using the pinned Reticulum parser. The Linux review remains responsible for the source syntax, canonical bytes, current device selection and user approval. Starting with bytes cannot establish that a user approved them.

Under the profile lock, the engine writes and verifies a private file at `usb/<sha256-of-approved-bytes>/config`. Reticulum reads this file. Editing or deleting the user's `reticulum/config` after the worker's final check cannot change this copy. The TCP directory, editable input, profile identity, LXMF data, message history and version 1 schema keep their existing locations. The earlier four-argument API still supports TCP and the purposefully empty Android bootstrap.

Identical bytes reuse one Reticulum cache. A change, including a new port name, starts a separate cache and may require new route discovery. Previously used directories remain on disk, consume space and may contain sensitive device settings and route data. Protect the whole profile when backing it up. The digest is a directory name, not encryption. There is no automatic deletion or schema migration.

The Linux profile, USB cache directories and new config file are private to the owner. Use trusted parent directories. Cooperating workers honor the profile lock. A process with the same account or a privileged process can change a file between verification and Reticulum opening it. The snapshot pins reviewed settings, not a physical USB endpoint. Port replacement, automatic driver reopen and absent parameter readback remain physical qualification issues. On a changed or uncertain endpoint, stop and review again.

## Delivery and cleanup

One user submission goes to LXMF once. The protocol may try the link or request a path more than once. Acknowledgment does not establish verification, durable receipt in a remote inbox or reading. On reopening a profile an unresolved queued message displays as unconfirmed. No automatic resend occurs. Existing verified inbound text remains ordinary history, including prior mailbox deliveries.

With RNS 1.6.2 a newly preparing link can have zero last-data time. LXMF 0.9.4 would classify that value as stale. For each such pending object, defer cleanup until the first scheduled pass at least 20 monotonic seconds after first observation. Unrelated stale links and propagation state still reach the pinned cleaner. Reconcile a removed direct entry only if the same object still occupies the destination. The outbound processing lock covers that comparison and removal only. No history lock spans the sweep.

Tests use the real pinned cleaner with simulated links and the real outbound scheduler with path discovery intercepted. The USB tests intercept transport creation before any serial or network activity. Repeat these checks if either pinned library changes.
