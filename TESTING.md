# RNode Studio and Messenger test record

This prerelease is intended for controlled hardware validation. It is not production qualified.

## Alpha 34 delayed Wi-Fi recovery, 23 December 2026

**Hardware verdict pending.** The Galaxy S20 completed the hour on battery. When the controller closed the temporary propagation node, its message was still waiting. The phone had not returned to ADB in time to check the original session or fetch it. This run establishes neither success nor failure of automatic recovery.

### Build and offline checks

The private APK from `1702053b0fdbf12919977020db586ed446fd87ca` has SHA-256 `cd44f801cb7c8a8f54213947f347b0e98909a166b6581109680325935e47d78b`. The package passed lint, alignment, signature, permission, frozen dependency and embedded-source checks. An in-place update on the S20 matched the reviewed APK byte for byte. Saved messages showed six distinct earlier mailbox entries for the test sender under the existing profile. The phone stayed on Optimized.

All 142 shared tests and four Android host groups passed, including 44 Wi-Fi route tests. The old policy failed the new elapsed-time and suspension cases. With explicit consent, if Android prevents an eligible first attempt during the usual two minutes, Messenger reserves **one** extra try on the same approved connection. After 30 minutes it waits for Messenger to return to the foreground. The grant expires 90 minutes after approval even if Android suspended the process. The CPU wake budget remains 30 minutes. Tests covered revocation, stale grants, a maintenance window during the wait and return after an hour. The simulated board saw the identity probes and no automatic message submission.

### Interrupted removal on private loopback

All five shared Python modules matched their copies inside the signed APK. On the PC, `python -IBu tests/mailbox/exercise.py --interrupt-removal --long` used separate local Reticulum processes with a 2,048-byte synthetic message, an offline recipient and a sender that exited before retrieval. The recipient verified the signed ID, sender and text. Breaking the link before and after node removal produced an uncertain outcome on the client both times. Each restart retained exactly one copy with no automatic mailbox request. The final explicit fetch was empty. This exercise used local TCP. Only the next section covers the S20 and physical radios.

### Physical mailbox session

The S20 joined the temporary hotspot on 5653. A private PC node used 4EAE over USB at 915 MHz. The phone and PC exchanged announcements, including the mailbox announcement. The phone displayed the revised consent, and the controller verified both background switches and the running service before leaving Messenger. No firmware update, GPS traffic or forced idle was part of this run.

| Observation | Evidence |
|---|---|
| USB absence | 3,600.00 seconds from detection, 1,562 samples, longest sampling gap 6.95 seconds. |
| Deposit | The PC stored one synthetic message locally at 186.34 seconds. This step exercised storage. It did not test submission by a separate sender over the air. |
| End of interval | One file remained at the node. Zero listings, transfers, removals or rejections. |
| Return window | 566 seconds of the total 4,800-second budget had elapsed before the phone left USB. The remaining USB return window was 265 seconds after reserving time for verification and cleanup. ADB timed out before the app could be checked. Neither the optional manual reconnect nor the fetch ran. |
| Radio cleanup | Controller stopped after 4,475.69 seconds. Both boards were independently verified in standby and the temporary hotspot on 5653 was cleared. |

**Pending phone checks.** The S20 was absent from Windows after the run. Its idle history and service state could not be inspected. Removing the phone's saved temporary Wi-Fi network and restoring the previous notification permission require the USB connection.

## Alpha 33 Wi-Fi diagnostics and mailbox removal, 23 December 2026

Private Android build from `91f61f8bb4c02662982b24afe5bc3a09995f1d36`. APK SHA-256 `2b04771b3110c95e1a835ae826ceb67d08a1cb9345dd733c789e011564e6e6fb`. The S20 in-place installation matched the APK byte for byte. The development signer and permissions matched Alpha 32. The previous five mailbox texts were still visible in Saved messages. The shared suite passed 136 tests and all four Android host groups passed. The package passed lint, alignment, signing, 315 frozen dependency checks and embedded source verification.

### Forced deep Doze and delayed manual retrieval

- Alpha 32 had shown no idle restriction during independently confirmed deep Doze. CPU suspend time and Android idle state are separate measurements. Alpha 33 samples idle state during existing service checks, without a new timer, permission or wake lock. When idle is unobserved, a stale check or a past gap in replies of six seconds or more makes the diagnosis uncertain. JVM checks exercised both an open gap and a fresh link following a 720-second gap, light and deep idle, the older Android API guard and the absence of a new retry grant.
- The S20 stayed on USB and Optimized with Wi-Fi to 5653, a 915 MHz link to 4EAE and a private PC node. All 14 samples over 720.94 seconds showed deep idle, display OFF, the same Messenger process and its foreground service. Android reported the wake lock disabled at 13 samples. Android's history showed deep idle until release around 721 seconds. Messenger's Radio details showed **Deep Doze observed**, zero estimated CPU sleep, zero Wi-Fi block callbacks, one retry and one restoration. This tests the diagnostic under forced idle on USB. The battery tests below measure natural deep idle separately.
- The PC deposited one synthetic message locally at 185 seconds with zero additional transmission bytes at deposit. It retained the copy with zero requests until the user-initiated fetch after wake. One matching sender, full text and Received status appeared in the live inbox. Saved messages matched the pre-transfer sender and text digest after restart. The PC recorded one list, one retrieval, one removal, no rejection and no remaining file or entry.
- The controller released forced idle and confirmed the normal state before waking the phone. The phone forgot the temporary network. Charging information and notifications returned to baseline and both radios verified standby. Elapsed time including cleanup was 1,029 seconds.

### Removal semantics and interruption

An expiry during the last pre-removal check previously reported an attempted removal without calling the link. The corrected code checks the remaining deadline before counting the handoff. An exception inside the request still leaves the result uncertain. Regression tests cover both outcomes.

The isolated RNS 1.6.2 and LXMF 0.9.4 exercise used 43-byte packets and 2,048-byte resources. With `--interrupt-removal`, the test interrupted an identified link before the node handled removal, then after deletion but before its reply. It verified the exact saved row and seen ID on disk before allowing the node to proceed. Both interruptions reported link loss. Only the first retained the remote file. An explicit repeat after restart and a final empty check left one local row. Both retain-first controls also passed.

### Interrupted removal on the S20

The private PC node held one synthetic envelope. The S20 used the same radios and Wi-Fi connection for two separately reviewed requests. Messenger stayed awake. The test stopped only the identified incoming Reticulum link at the node before the first removal handler ran. No Wi-Fi disconnect, radio reset or firmware change was involved.

| Stage | Phone | Independent node evidence |
|---|---|---|
| First fetch | Reported an interruption and one attempted removal with deletion unconfirmed. One visible Received card matched the exact sender and body. | One list, one retrieval, zero deletions. The original entry and file with matching digest were intact. |
| Explicit retry on a new link | Verified one requested item. The same sender and text appeared once in the visible inbox. | Two lists and two retrievals in total, one deletion, zero rejections and no remaining file or entry. |
| Offline restart | The visible Received row matched the digest of the sender and full body recorded before transmission. | The temporary node was closed. |

Radio setup through cleanup took 274 seconds. The phone forgot the temporary network and 5653 Wi-Fi was cleared and off. A separate readback confirmed both firmware identities and standby, Optimized, normal device idle, charging information restored, no Messenger process or CPU lock, and no temporary permissions. The initial offline check correctly stopped with Android Settings in front. Returning to Home allowed the read-only verification.

The two real-radio sessions tested one phone, two local radios and a private propagation node with local deposits. The physical trial covered interruption before deletion. A lost reply after deletion was exercised on loopback only. The next test covers Wi-Fi loss during removal. Power loss, automatic mailbox retrieval and an independent remote sender remain outside these physical results.

### Wi-Fi loss while removal was pending

The same private Alpha 33 APK on the Galaxy S20 used 5653 over Wi-Fi and 4EAE on the PC at 915 MHz. The private propagation node accepted an identified list and retrieval. It paused the first matching removal request before deletion. Android reported Wi-Fi disabled and no IPv4 address on wlan0 while the request was pending. The controller confirmed the loss 1.69 seconds after the node signaled the hold. The node suppressed its response and verified one retained entry and the original file digest. The node recorded no rejection or deletion. This exercise did not cut the link after deletion or retry the request.

The live inbox showed one visible Received row with the exact synthetic sender and text. After restart, the digest of the sender and complete body in offline Saved messages matched the expectation recorded before transmission. The UI reported an interruption without saying whether deletion was confirmed. Change `9f97efc` warns that deletion is unconfirmed when removal was selected and the result is lost. It does not infer an attempt count from consent. The new warning passed the Android host tests and API 35 Java compilation. It still needs a phone check on a subsequent build.

The controller restored the phone’s Wi-Fi setting, forgot the test network, cleared the hotspot and confirmed standby on both radios. The session took 235 seconds. A separate readback verified both firmware identities, standby, the cleared Wi-Fi state on 5653 and the phone’s original permissions.

### One hour on battery with natural idle enabled

The same S20 started on Optimized at 100% with no forced idle. Only the phone left USB. The operator reported a dark screen. Over 3,600 seconds the PC sampled USB absence 1,555 times, with a maximum recorded interval of 3.88 seconds between samples. The node stored one synthetic message locally 182 seconds into the interval, with zero additional radio bytes at deposit. It still held the file and one entry at the end of the hour. It saw zero list, retrieval or removal requests. This verifies retention on the PC. The receiver requires a manual fetch.

The controller waited 520 seconds for the S20 to return. When that window expired it closed the disposable node without a fetch and removed the temporary store. Both boards verified standby and the temporary hotspot was cleared. The radio session including cleanup ran for 4,343 seconds within the 4,800-second limit.

After the late USB connection, Android’s idle history showed light idle at 105 seconds and **natural deep idle at 3,436 seconds** (57 minutes 16 seconds). The last 164 seconds of the one-hour measurement overlapped deep idle. Android recorded the screen turning off at 0.35 seconds and waking at 4,811 seconds. Idle returned to normal at 4,814 seconds. These times are relative to the PC detecting USB absence. The late readback measured 0.12 seconds of clock drift. The extra time before the phone came back was outside the planned battery measurement.

Messenger’s process still existed at the late check, with no running foreground service. The hotspot was already down, so this observation cannot establish what happened to the service during deep idle. This first run could not measure recovery or retrieval after natural deep sleep. The controller closed the test process, removed the matching saved network and restored the temporary notification permission. A final readback verified Optimized, normal idle, no Messenger CPU lock or temporary permissions, cleared Wi-Fi on 5653 and both radios in standby.

### Repeat with manual retrieval after natural deep Doze

**Result.** The manual mailbox worked after natural deep sleep on the Galaxy S20. The original session was offline on return. Reaching the mailbox required a fresh foreground connection to the same radio. This test establishes delayed retrieval with user involvement. It leaves continuous Wi-Fi reception under Optimized and unattended recovery open.

The same Alpha 33 APK, profile, 5653 hotspot and 4EAE receiver were used in a separate 915 MHz session. Android stayed on Optimized. No forced idle or changes to firmware, location settings or the app were involved. Times below are relative to the PC detecting the phone absent from USB.

| Observation | Evidence |
|---|---|
| Battery interval | 3,600.08 seconds, 1,544 checks of USB absence and a maximum sampled gap of 15.88 seconds. The display turned off at 0.66 seconds and woke at 3,728 seconds. |
| Natural Doze | Android recorded light idle at 105.91 seconds and deep idle at 2,176.99 seconds. Deep idle overlapped the last 1,423 seconds of the hour (23 minutes 43 seconds). Android returned to normal at 3,730.05 seconds. The clock difference changed by 0.115 seconds. |
| Private node | Local deposit at 193.52 seconds with zero extra transmitted bytes at deposit. The file and entry remained present through the hour and until the manual fetch. No prior list, retrieval or removal request was observed. |
| Recovery | At USB return the same Messenger process was running, but the foreground service was absent. The original UI reported Offline and an expired retry window with no attempt. Radio details recorded one earlier restoration, a 720-second gap and light idle. The app did not report the later deep-idle interval. Those observations do not establish the exact service stop time or its cause. |
| Foreground reconnect | The closing session warned that standby was unconfirmed. One new foreground connection verified the same board network and profile. The controller refreshed the sender and node announcements. The two transmit and receive byte deltas matched at 236 and 185 bytes. |
| Manual retrieval | Removal started unchecked. The test selected it and checked the exact local recipient, sender and node at review. The request finished in 7.56 seconds. One visible Received row matched the complete synthetic text and sender. The private node independently counted one list, one retrieval, one removal and zero rejections. No entry or file remained on that node. |
| Restart | The offline Saved messages view matched the expected full text and sender digest after Messenger restarted. Six distinct mailbox messages from that sender were visible during the check. |

The 4,132-second radio session stayed within its 4,800-second limit. The controller cleared the hotspot, forgot the temporary network and restored the notification setting. Independent USB readback confirmed unchanged firmware and standby on both boards, Wi-Fi cleared and off on 5653, normal Android idle, Optimized, charging information restored and no running Messenger process, service, CPU hold or temporary permissions. The receiver fetched the envelope over the radios. The sender deposited it locally on the PC. This run provides no evidence of a separate remote sender depositing over the air.

## Manual Android mailbox checks, 23 December 2026

Private Alpha 31 came from `58861c8291e890f38a4a7537f3e2360c72448e10`. APK SHA-256 `77c10c8f272689b7bccb024e995225a6d60ac4dfe774a0095ba143bcc1f9bb8b`. The in-place S20 update retained the disposable profile. Its signer, alignment, 315 frozen dependency entries, embedded sources, permissions and lint checks passed. The shared host suite passed 128 tests. The Android suite passed all four groups including 42 Wi-Fi cases.

Each run used an isolated PC test node, a known synthetic sender and an explicitly selected recipient. The PC inserted a propagated envelope locally. This tests the receiving app and node. It does not exercise a separate remote sender uploading over the air. The S20 checked the three complete addresses. Removal was off by default and selected explicitly. Android reported the removal attempt as unconfirmed. The operator independently inspected the temporary node index and file.

| Connection | Observation | Verdict |
| --- | --- | --- |
| S20 through USB loopback | Earlier incoming and reply cards were present. One local deposit, one list, one served envelope and one removal. The exact text and sender appeared once in the live inbox and in Saved messages after restart. USB forwarding returned to baseline. | Passed |
| Awake S20 over Bluetooth to 5653, 915 MHz to 4EAE | Deposit added zero bytes to radio transmission. After Fetch now, the PC observed one list, one body request and one removal. The expected sender and text appeared once in the live inbox. The node had no remaining entry or file. Both boards returned to standby and temporary Nearby Devices access was removed. | Passed for one text |
| Initial S20 Wi-Fi setup with 5653 and 4EAE | The phone and PC exchanged announcements and the phone received the node announcement. The S20 remained on USB through the 322-second start window. The controller stopped the app, cleared and forgot the hotspot, restored notifications and verified standby. No deposit or fetch occurred. | Start window expired |
| Replacement S20 Wi-Fi run through 5653 at 915 MHz to 4EAE | The node held one message during sleep. After wake the app restored its link and verified one requested message. The PC confirmed a single retrieval and removal. | Delayed fetch passed. Live card comparison incomplete. |

### Alpha 31 Wi-Fi battery repeat on Optimized

- The S20 completed the 960-second unplugged interval with 418 USB absence checks. The largest sampling gap was 5.11 seconds. Android recorded about 982 seconds with the screen off, entered light idle around 106 seconds and returned to normal at wake. No deep idle transition was observed. No forced idle or battery exemption was used.
- At 184 seconds the PC stored one synthetic envelope locally, with zero additional radio transmission bytes at deposit. The node still held its index entry and file at 960 seconds and immediately before the manual fetch. No list, retrieval or cleanup request occurred during the interval.
- The same Messenger process, profile and foreground service survived. Messenger reported one Wi-Fi retry and one restoration, with 11 seconds from detection to recovery. Its own idle status during the gap was unknown. After wake the user interface reported one verified message out of one requested in about seven seconds. The node recorded one list, one served envelope, one cleanup, no rejections and no remaining entry or file.
- The controller flagged `mail-offline` after the result because it could not verify the expected online inbox header. This prevented a live comparison with the original synthetic text. It does not establish a second radio disconnect. Reopening Saved messages offline showed three distinct mailbox texts from the test sender, exactly one marked Received in the fetch minute. The original random body was no longer available to compare. The overall automated run remains incomplete.
- The run including cleanup lasted 1,400 seconds. Hotspot clearing succeeded on the second attempt. The S20 forgot the network, notification access returned to baseline, the app stopped, and both boards verified standby. Raw test logs stay local.

No run tested automatic background retrieval, an external propagation service, a shared mailbox with simultaneous senders or a Linux package on a second machine. A timed-out direct send never becomes a mailbox submission.

### Private Alpha 32 follow-up

Source `a93feab433b8fd38aeb5d221cc37e18e58998854`. APK SHA-256 `e036dc72c16ac77beb82476c08f2a98359c6be5d8070984bee2122c393b8cd07`. The development certificate and permissions match Alpha 31. Lint, alignment, frozen dependency verification, embedded code checks, 134 shared tests and four Android host groups passed. The S20 readback matched the APK digest. The in-place update retained the disposable profile and three distinct earlier mailbox texts from the test sender.

- A short block or loss reported on the approved Wi-Fi network now revokes an in-flight mailbox operation even if the next sample looks normal. The watcher works independently of background retry consent. Android 26–28 can signal loss but lack the newer blocked-status callback. Listener tests used simulated callbacks.
- An isolated process using the pinned libraries exposed local identifiers in an upstream error line when given a damaged envelope. Messenger now discards upstream process diagnostics, including benign RNS messages. The regression verified no output from that case. Android logcat was not inspected.
- After an unconfirmed save, a page stops without cleanup or continuation. If neither the previous nor the replacement history can be reconciled, the session refuses further writes. Check storage and reopen Messenger. Later arrivals in a failed session can be lost.
- An initial short-message run reached the node file check, then failed the exact deposit counter assertion. That run did not capture the counter values. In LXMF 0.9.4 the packet handler increments the receipt counter after adding the envelope. Timing is a possible cause. The repeat records counters and waits for both storage and receipt, still requiring exactly one receipt and one stored item. Three 43-byte repeats and one 2,048-byte repeat passed on loopback with the recipient process offline at deposit. Each retained the first copy, verified the duplicate fetch, removed the copy on request and reloaded one exact row after restart.

These tests do not prove zero control traffic after cancellation. Reticulum can refresh a path after a failed link. The decision deadline does not bound a blocking radio write. Physical disconnect during removal remains open for Alpha 32.

### Alpha 32 natural sleep on battery

- The S20 used Wi-Fi to 5653 and a private PC mailbox behind 4EAE at 915 MHz. Messenger stayed on Optimized. The phone was off USB for the full 960-second interval, with 407 absence checks and a largest sampling gap of 6.75 seconds. Android recorded about 972 seconds with the screen off, light idle starting at 106 seconds, a maintenance interval, and light idle again. No deep idle transition was recorded.
- At 185 seconds the PC deposited one synthetic message locally with zero extra radio bytes at deposit. One file and one index entry remained at 960 seconds and before the manual fetch. The node had received no list, retrieval or removal request.
- The original process, profile and foreground service survived. Messenger reported one Wi-Fi retry and one restoration and showed Online after wake. Its idle diagnostic said the sleep state was unknown. The light idle evidence came from Android.
- After manual fetch, Messenger reported one verified message. The PC independently observed one list, one retrieval, one removal, zero rejections and no remaining file or index entry. The first visible inbox section did not show the new text. A controller swipe opened the Android notification shade and the focus check stopped the live comparison. Cleanup used a fallback app stop. The controller recorded an incomplete run with successful cleanup in 1,282 seconds.
- **Exact saved copy passed.** Before transmission the controller recorded a digest over the expected sender bytes and full synthetic text. After restart, the read-only Saved messages row matched that digest and had Received status. The live card comparison for this interval remains unverified. The S20 forgot the test hotspot, 5653 Wi-Fi was cleared and off, temporary notification access ended and both boards verified standby.

### Alpha 32 forced deep Doze on USB

- The same S20 remained on USB and Optimized with charging information temporarily off. Android recorded one deep-idle interval ending at 721 seconds. All 14 samples over 720.91 seconds showed a fully off display, deep IDLE and the same app process. Android marked the Messenger wake lock disabled in 13 samples. The controller released forced idle and verified normal mode before waking the display.
- The node stored a different message at 183 seconds with zero additional radio bytes at deposit. It retained the file and index entry with zero requests through Doze and until manual fetch after unlock. The app showed the same profile, an online connection and one Wi-Fi restoration.
- **Exact live and saved copies passed.** The controller navigated to the latest inbox entry before any header swipe. One visible Received card matched the expected sender and complete text. A separate offline read after restart matched the pre-transfer digest. The PC observed one list, one retrieval, one removal, zero rejections and no remaining file or index entry.
- **Diagnostic limitation.** Messenger showed “No idle restriction recorded” during the post-wake check even though Android confirmed deep idle. The app samples restrictions on retry checks. Its lack of a recorded restriction cannot establish uninterrupted background connectivity.
- The session and cleanup took 1,171 seconds. The temporary node closed, 5653 Wi-Fi was cleared and off, the S20 forgot the network, and charging information and notification access returned to baseline. An independent check confirmed both boards in standby, no active Messenger service or CPU lock, no forced idle and no battery exemption.

Both Alpha 32 sessions tested a private node holding a message while the phone slept and a user-initiated fetch after wake. Automatic fetch, delivery to the phone during sleep and natural deep Doze on battery remain unverified.

## Optimized Wi-Fi recovery

### Private Android Alpha 30

Source `c69e36370e6b4caad8b4b5307c19f04f5ddb210a`. APK SHA-256 `678c85474eae8cfcad23e05d3fc74005bd977374af4309ee06318a0df2686068`. Built from a separate clean export. The development signer, permission set, 315 frozen dependency entries, package contents, alignment and lint checks passed. The S20 accepted the in-place update. The saved pre-sleep and post-wake texts and the acknowledged phone reply from Alpha 29 were present. Its failed text was still absent. Canceling the Wi-Fi approval returned to setup. Messenger stopped with no temporary permissions or power exemption.

- After an ambiguous handoff, a history row can say unconfirmed while LXMF still has live work. Discovery now checks both the outbound and deferred queues under nonblocking locks. A queued item for this recipient prevents a lookup. A busy router declines the action without changing history.
- The late Wi-Fi attempt now uses the grant-bound eligibility check through adoption. It preserves the original grant when Android blocks the initial late eligibility query before an eligible dial. No new grant, replacement network approval, retry after an ambiguous send or extended opt-in lifetime was added.
- Radio details reports the age of the latest successful local recovery and duration since loss **detection**. The time the phone could not check the radio is separate. Neither number measures lost messages.
- 75 shared tests and four Android groups passed, including 42 Wi-Fi and transport checks. A separate host run using the APK's Python sources, host-native modules, reduced stamps and simulated radios reproduced the timeout, retained identity and lost path. A standalone lookup recovered the route in 0.67 s in that run. Both fresh text directions matched, no prior message was replayed, and both simulated radios ended in standby. This used a simulated elapsed-time jump.
- An isolated Studio archive passed 31 synthetic tests covering map age, location consent, screen pixels, stale replies, disconnect and privacy. New native USB and phone layout checks are still required.

#### Physical results on 23 December 2026

The Galaxy S20 ran the APK above and used 5653. The PC used 4EAE and the matching shared engine from the same source. Both runs used synthetic traffic at 915 MHz. The Wi-Fi trial took 1,287 seconds including setup and cleanup. The awake Bluetooth trial took 162 seconds.

| Check | Result | Evidence |
| --- | --- | --- |
| Wi-Fi before sleep | Pass | The phone acknowledged the control in 3.22 s. Live and saved cards matched. |
| Wi-Fi on Optimized battery | Fail | USB was absent for the 960 s interval. Android recorded display off at +0.91 s, light idle at +106 s, and disablement of Messenger's session wake lock at +107.64 s. The first send entered the queue at +135.70 s with a known path and failed at +228.26 s. The phone had no matching card live or saved after wake. |
| Subsequent attempts | Correct refusal | At +480.78 s the identity still matched, the route had expired, and the PC refused submission and requested a path. The controller skipped the third submission. Only one sleeping text entered the queue. |
| Local Wi-Fi recovery | Pass after wake | The original app process, service and profile survived. The phone reported one local recovery 11 s after detection, an estimated 860 s of CPU sleep, and an unused late retry. The display woke at +974.51 s. No replacement network was approved. |
| Reticulum route and fresh text | Pass with explicit lookup | The PC still lacked a path. A single lookup recovered it in 1.22 s without resubmission. The fresh text was acknowledged in 2.44 s. The new text and phone reply matched in the live exchange and saved history. |
| Awake Bluetooth recovery | Pass | After one 5653 reboot, the original S20 process showed an offline sample, then one restored link observed at +22.44 s. The app measured 13 s from detection. The route was already cached. The fresh text was acknowledged in 2.42 s, and the reply and saved copies matched. This run did not test sleeping Bluetooth. |

The Bluetooth reply snapshot counted 1,016 received bytes, including 90 filtered bytes. The 926 accepted bytes matched the PC's transmitted payload count. On Wi-Fi the corresponding counts were 1,728 received, 144 filtered and 1,584 accepted against 2,545 PC bytes. These are protocol counters across the whole session, including the Wi-Fi interruption. They cannot establish a message delivery rate.

After each run both boards passed independent USB standby checks. The temporary hotspot was cleared and forgotten, 5653 wireless settings returned to Off, Messenger stayed on Optimized, and its temporary permissions, foreground service and CPU hold were removed. No firmware, GPS or public distribution change occurred.

The Android logs show that a wake request did not preserve CPU access. The sample does not establish exactly where the sleeping packet was lost. The installed UI reported no observed idle restriction during this gap. The later source change `5f87e3d` distinguishes unknown status during sleep from a positively sampled restriction. An isolated export passed Alpha Java compilation and Android lint with no lint findings. Compilation reported deprecated API use and SDK XML version skew. No replacement APK was installed. This wording has not been tested on the phone.

#### Separate experimental mailbox

The receive prototype in `b02f393` passed isolated [packet and resource retrieval](docs/direct-recovery.md#reproducing-the-offline-check) with the recipient offline during deposit. It was absent from the APK and from both radio trials. No enrollment or outbound mailbox UI is available yet. The updated host suite passed 115 shared tests including 40 mailbox tests and all four Android groups.

### Private Android Alpha 29

Source `38ca68b5e0424a68d7e30e2cea56f5a66efc0245`. APK SHA-256 `803f5e9256c5b699539ba4da552e05ba4b7882c688aba15b41fd5fb783ab38a8`. The S20 retained its test profile on upgrade. The packaged Python loopback exercise recovered a missing path with a standalone lookup, followed by a verified new inbound and reply. The physical result below uses the normal stamp and two direct RNodes, one on Wi-Fi with the S20 and one on USB with a Windows peer using the same shared engine.

**Physical result — recovery passed, unattended delivery failed.** One 915 MHz Wi-Fi session lasted 1,294 s including setup and cleanup. Optimized battery settings, natural sleep, no forced idle. The phone was off USB for the complete 960 s interval. The controller sampled USB absence 410 times with a maximum gap of 4.59 s. The observed display-off interval covered the scheduled sends. No firmware or GPS changes.

| Stage | Evidence |
| --- | --- |
| Before sleep | A fresh PC text had a protocol acknowledgment in 3.83 s, a matching live phone card and a matching saved card. |
| Power history | Light idle began about 106 s after disconnect. The OS logged Messenger's partial wake lock disabled at 120.49 s and enabled again near wake at 970.30 s. The app estimated 841 s of CPU sleep. Its access monitor observed zero Wi-Fi block callbacks and no idle restriction while it ran. The OS records are independent of those samples. No deep-idle claim. |
| First battery send | At 136.64 s the peer identity matched and its route was cached. One submitted text failed at 224.58 s. No acknowledgment or matching phone card appeared in live or saved history. |
| Second and third opportunities | At 480.3 s the identity still matched but the path was absent. Send requested discovery and declined the second text without adding a message. The controller skipped the third. The path was still absent at 960 s. The result is **zero of one submitted**. |
| Local recovery | On return the same app process, profile, service and approved network were present. The radio reported one restoration, one ordinary attempt and no late wake attempt. The displayed gap was about 14 minutes. Alpha 29 did not timestamp adoption. |
| Reticulum recovery | The sender still had the identity and no route after the local link was back. One explicit lookup reported a path after 1.2 s, leaving the message count unchanged. A distinct new inbound text was acknowledged in 2.84 s and matched live and saved history. The phone's reply reached the PC and was acknowledged in the phone's live and saved views. |
| Byte accounting | In the post-reply comparison the PC had written 2,565 payload bytes and the phone reported 1,730 received. The phone classified 1,604 as accepted and 126 as filtered in seven short frames, with zero unclassified. Its accepted count increased by 773 after wake, matching the PC's 773 new bytes. In the reverse direction each reported 1,129 at the same snapshot. An aggregate difference cannot localize a drop to the modem, RF, Wi-Fi, OS or application. |
| Cleanup | Temporary hotspot cleared and forgotten, notification permission restored, no process, service, CPU hold, forced idle or pending recovery marker. Both radios independently verified in standby. The controller correctly returned an incomplete overall result. |

**Interpretation.** The light-idle and wake-lock events preceded the failure. They do not establish the precise drop point. A local reconnect by itself did not restore the sender's route. Explicit discovery restored a path for fresh traffic without replay. There was no mailbox. See [direct recovery and delayed-delivery design](docs/direct-recovery.md) for the proposed, separately authorized feature.

### Private Android Alpha 28

Source `abba02ae5c62c1a3ba82a58905638900e0a69f0d`. The S20 was updated in place with private APK SHA-256 `124158452c2b964dfd9bc662e9dcdef47464cbbb2d3505919e6bbe809965a3bc`. The signing certificate and permission list matched the previous build. Both versions use the same profile. The offline check found the previously delivered text. The failed text remained absent. Cancel on the network approval dialog returned to setup without a radio session.

**What changed.** [Android's power state API](https://developer.android.com/reference/android/os/PowerManager#isDeviceLightIdleMode()) reports active idle restrictions separately from network callback events. During background Wi-Fi retries the client now checks deep idle, and light idle on Android 13 and newer, unless the app is power allowlisted. An explicit network block still applies to an allowlisted app. When a restriction clears, the original grant, network, board, session and time checks still apply. This neither prevents suspension nor adds a delivery queue.

The previous diagnostic could say a wake retry was used even when a busy session prevented any attempt. Radio details now counts entry into the adapter, including failures during binding, separately from reserving the 12-second window. A reconnect exception identifies the stage without exposing raw exception text.

**Offline verification.** The shared suite passed 71 tests and all four Android groups passed, including 31 routing cases. The pre-fix cases reproduced both unguarded idle retries and a false wake-attempt indication. A simulated maintenance interval followed by a second idle period preserved the original grant and reopened the same board once. This case used a fake Android clock and a loopback socket. Signed package metadata, lint, the embedded code checks and all 315 pinned dependency files passed.

**Extracted APK.** Two independent Reticulum processes on Windows used the packaged Python modules, host native dependencies, simulated radios and loopback sockets. At the default stamp cost an acknowledged inbound message left one Reticulum link open. Recovery waited another 7.01 seconds for that link to close and then restored the same peer path. A second check simulated a missed 130-second window. Both passed direct and 2,048-byte exchanges in each direction, emitted no extra message or DATA frames during recovery and reached standby. These checks do not reproduce Samsung power management.

**First S20 session, 22 December 2026.** On Optimized, 5653 and 4EAE exchanged announcements in both directions on 915 MHz, with 231 and 236 bytes received respectively. The Android service was active, background retries granted and the CPU wake lock held. The S20 remained on USB for the entire 335-second unplug window. No battery interval started and no synthetic text was submitted. The controller used fallback shutdown. Clearing the temporary hotspot was confirmed on the second check. Both radios passed independent standby checks, the phone forgot the hotspot, and notifications, service and wake lock were restored to their starting state. The controller finished in 534.59 seconds. This is an incomplete battery trial.

**Replacement S20 session, 23 December 2026.** Background delivery failed. Recovery and a fresh reply after wake passed. The unmodified private Alpha 28 used the existing profile on Optimized, temporary notification access and a temporary private RNode Wi-Fi hotspot. Two RNodes stayed on USB at 915 MHz. No forced idle, GPS or firmware changes. Both peers exchanged announcements before the battery interval. The service, background retries and CPU wake lock were active when the S20 left USB.

| Seconds after USB loss | Evidence |
| ---: | --- |
| 0.85–1.45 | Android went to sleep and recorded screen off. |
| 106.51 | Light idle began. No deep idle transition was observed. |
| 113.87 | Samsung recorded a Messenger power event and the system disabled the session CPU wake lock. |
| 135.75–203.14 | The first synthetic text was accepted by the PC sender, queued and marked failed. No acknowledgment arrived. |
| 482.06 | The PC requested a Reticulum path and refused the second submission. The controller skips later submissions after a refusal, so it never sent a third text. |
| 833.89 | The PC recorded a 231-byte receive frame. Length alone cannot identify the source or prove a reconnect. |
| 960.00 | End of the full battery interval. The controller sampled USB absence 429 times, with a maximum 2.75-second gap. One text submitted, zero acknowledged. |
| 1042.31–1042.70 | The screen came on, light maintenance began and Android re-enabled the session lock. |

**Recovery.** The original process, service and profile survived. At the first foreground check the link was Online. Radio details reported one attempt, one restoration, zero Wi-Fi block callbacks, no observed idle restriction, an unused wake retry and an estimated sleep gap of 921.874 seconds. The OS evidence shows a restriction during that gap. The app can only observe restrictions when scheduled. The timing does not establish which layer lost the text or whether reconnection occurred while the screen was dark.

**Delivery.** Neither the live inbox nor the separate offline Saved messages check found the failed text. The phone used an earlier verified card for the same peer to send a different synthetic reply. The PC received it and the phone showed an acknowledgment after 5.33 seconds, including polling. Saved messages confirmed the outgoing reply and acknowledgment. This establishes communication after wake. It does not show recovery of an undelivered message.

**Cleanup.** The controller recorded an overall failure with successful cleanup in 1,484.22 seconds, within the 35-minute cap. The phone forgot the hotspot and the board's Wi-Fi was cleared and Off. Both radios passed independent identity and standby checks. The original APK digest, Optimized policy, permissions, normal idle state, stopped service and released CPU lock were verified. No temporary restore markers remained.

**Remaining hardware check.** After recovery, verify a fresh inbound text as well as a reply. Measure remote path readiness separately from the local radio link. Retest the combined source on both transports. Do not infer reliable unattended reception, forced deep Doze performance or a guaranteed delivery queue from this run.

### Private Android Alpha 26

Built from `bfd319831c2283113c63c0b8779a93dc386c1ea6`. The APK SHA-256 was `240e74653ba04f0c3efd34b93d3f1d729010095dfb74f4345f0939bb92d5d00a`. The app observes Android access blocks on the approved Wi-Fi network. The background retry dialog discloses one extra attempt if Android delays the first opportunity beyond two minutes. It needs the original grant and network, expires 30 minutes after opt-in, and checks the board again. No CPU budget is renewed. A replacement network still requires approval.

**S20 hardware.** The installed APK matched the build after an in-place update from Alpha 25. The existing test profile and a previously acknowledged reply were visible in Saved messages. The earlier failed inbound text was absent. The Wi-Fi approval dialog opened and cancelled without starting the radio. In a separate Optimized session the radio peers exchanged announcements, the foreground service started and background retries were granted. The phone remained on USB through the 332-second unplug window. Zero battery texts were submitted. The controller used its fallback stop. Both radios were subsequently verified in standby, the temporary hotspot removed and forgotten, temporary notification permission restored and the service and CPU lock absent. This is an incomplete battery trial.

**Host checks.** The shared suite passed 68 tests and all four Android groups passed, including 27 routing and heartbeat cases. In two separate Reticulum processes on Windows, the Python code extracted from this APK ran with host native dependencies, simulated KISS boards and loopback TCP. With a 130-second elapsed-clock jump after an idle disconnect, the adapter verified and reopened the original link once with no extra message or DATA frame. Bidirectional direct and 2,048-byte messages passed with reduced and default stamp costs. The first run counted the deliberate loopback socket abort as a server error. After restricting that exception to the deliberately closed socket, both runs passed including standby and leave.

**Failure after a receipt.** With a verified inbound message immediately before the simulated loss, Alpha 26 instead reported a busy session on its first poll at eight seconds and detached without trying. Acknowledging a message can leave a Reticulum link active. This reproduces a failure on the host. The original S20 logs do not establish that this was the cause of the Alpha 25 failure.

### Private Android Alpha 27

The private APK built from `83020e564800909d5a94fd408258bcef25eae068` has SHA-256 `08ee744613047d98c7a3442dd829b9356ac273325d22febd3ba9719293a98666`. The development signing certificate and requested permissions matched Alpha 26. Lint, APK metadata, embedded engine checks and all 315 pinned dependency files passed verification.

This version waits for quiescent inbound Reticulum links owned by the local inbox to close. It never forces closure. The next eligible poll repeats the full idle check within the existing time limit. Active transfers, pending sends, outgoing links, unknown link states and storage failures still block recovery. Bluetooth retains its previous behavior.

With the same reduced stamp cost and timing, the Python code extracted from the Alpha 27 APK waited another 7.04 seconds after the first poll, then reopened once and passed fresh bidirectional direct and 2,048-byte deliveries. No earlier text or DATA was replayed. At the default stamp cost the additional wait was 7.07 seconds and the exchange passed again. The separate 130-second missed-window case also passed. These runs used host native dependencies. Android scheduling, real network callbacks and physical RF were outside those tests. The shared suite passed 71 tests. All four Android groups passed.

**Galaxy S20 on Optimized, 22 December 2026.** The installed APK matched the private build. The phone used Wi-Fi to 5653 and a PC used 4EAE over USB at 915 MHz. Both peers exchanged announcements. The service and CPU lock were present at the start. The phone completed 960 seconds on battery. Times below are seconds after USB removal.

| Time | Observation |
| --- | --- |
| 85.69–87.98 | First text submitted and acknowledged. Android still reported the screen on. |
| 106.57 | Screen off. It stayed off through the end of the interval, waking at about 979 seconds. |
| 211.75–579.76 | Light idle. At 226.69 Samsung logged Messenger power restrictions and the system disabled the session wake lock. |
| 481.67–569.89 | Second text queued, then failed. The offline Saved messages check found the first text only. |
| 579.76–584.79 | Light maintenance. The system re-enabled the lock. It disabled it again at 591.54 seconds after light idle resumed. |
| 930.76 | PC requested a path and refused the third submission. Only two texts were ever submitted. |

No deep idle transition was observed. The same app process survived, but the service was inactive and the session had ended. Messenger showed Offline and “Reconnect failed.” Radio details showed zero restorations, zero callback blocks and an unused wake retry. There was no eligible reply. The first stop check failed, the fallback confirmed closure and the overall test failed. Both boards were independently verified in standby. The temporary hotspot was cleared and forgotten, permissions restored and the phone remained on Optimized. The 35-minute cap was respected.

**Limit.** This run confirms a missed message during light idle and a failed recovery. It cannot establish which operation raised the recovery exception or prove that Android alone caused the failure. A successful retry would restore the local link. A remote message missed during suspension still requires independent delivery evidence. See [Android idle modes and maintenance windows](https://developer.android.com/reference/android/os/PowerManager#isDeviceLightIdleMode()).

### Linux source checks

The Linux handoff from the same pre-integration base matched its 157-entry manifest. Its selection and delayed-message changes passed both Linux suites. An additional Tk regression reproduced stale unread markers after history eviction. The client now prunes markers against the retained rows and peers. Both Linux suites passed again with 48 passing checks in total. These were source tests in an isolated Linux environment. They did not exercise a new DEB or RPM.

## Alpha 25 private clients, 22 December 2026

The Android APK, DEB and RPM were built from `fccbda5ff513197c8b65c3289cf3528a713e1df6`. The CC A and B handoffs matched the same base export and their manifests, covering 101 and 19 files respectively. These private artifacts were not published.

| File | SHA-256 |
| --- | --- |
| `RNode-Messenger-0.1.0-alpha25.apk` | `683e5547880971f13e5e53c0cf0a053e632d44f083fd7d1cd8524bee99296fa8` |
| `rnode-messenger_0.1.0.alpha25-1_all.deb` | `ce4c474b82d75243f028e1deae4040145116f9fadafe6b8cda3b61512f3e1de2` |
| `rnode-messenger-0.1.0.alpha25-1.noarch.rpm` | `e16d7539d933884c78813d49f1c3d9ed43ef0321f2107bd93936f7079931b12e` |

**Android software checks.** A direct Wi-Fi connection is bound to the approved Android network. Rejoining after a network change requires another foreground approval. The app rechecks the route before dispatch and limits Wi-Fi socket setup to the remaining reconnect window. The inbox warns about accumulated CPU sleep and offers a shortcut to the app's own settings. No battery setting is changed by Messenger. Android host checks, including 11 loopback routing cases, and 67 shared unit tests passed. Lint, signing continuity, dependency verification and embedded engine checks passed.

**Galaxy S20 Wi-Fi rejoin passed while awake.** The in-place update from private Alpha 24 matched the Alpha 25 APK above by SHA-256 and all 39,883,494 bytes. The phone retained all four cards checked from the prior Wi-Fi battery trial. Cancelling the initial Wi-Fi prompt returned to setup. The Android 13 handset stayed on USB with Messenger set to Optimized. Radio 5653 served a temporary Wi-Fi hotspot. The Windows peer used 4EAE over USB. One 915 MHz session used synthetic text and a prepared contact.

| Check | Physical observation |
| --- | --- |
| Initial connection | The offered local IPv4 address matched the test network. The radio came online with zero application TX bytes and zero announce writes. |
| Forget the temporary network | The S20 showed Offline by 5.30 s after starting the interruption. USB confirmed standby on 5653. |
| Rejoin the same hotspot | Messenger waited for approval. Cancel left it offline. Both offers displayed the expected address. |
| Approve the new connection | The existing process and profile recovered 3.48 s after the approval event, 67.47 s after the interruption began. No manual restart was needed. TX and announce writes remained zero at the idle check. |
| Exchange text after explicit announcements | Both directions were acknowledged, with exactly two new records on the PC. The phone showed the incoming text and acknowledged reply both live and in Saved messages after exit. |

At reply acknowledgment the phone's 926 received bytes and 659 transmitted bytes matched the PC counters in the opposite directions. The PC recorded another 99-byte inbound frame about 10.6 s later during shutdown. The final PC RX total was 758 bytes. No simultaneous phone counter was taken for that later frame and its contents were not recorded. The two new history rows contained one request and one reply. The offline verifier initially expected three requests from the earlier battery test and required Home while Android Settings was still visible. The corrected one-request check ran from Home with the original logs, without repeating RF.

The session ended after 261.23 s within its 900 s limit. Both radios passed a separate standby check. The temporary network was forgotten and 5653's Wi-Fi storage was cleared and switched off. The phone retained Alpha 25 and its disposable profile. It returned to Home without a running session, CPU hold or temporary permissions. No firmware or GPS changes were made.

**Wi-Fi limits.** This demonstrates visible consent and recovery on a single phone and network. The rejoin check did not trace socket binding at kernel level or exercise a competing route, a different board, the sleep warning or the settings shortcut.

**Alpha 25 phone checks on 22 December 2026** used the same S20 and private APK, with both radios on USB at 915 MHz. An initial Bluetooth setup stopped before announcing when the controller could not identify a single enabled Announce control. It completed cleanup before the next test.

**A queued Bluetooth send was left unconfirmed.** The S20 used the private Alpha 25 APK above with 5653 over paired Bluetooth. The PC sent a single announcement on 4EAE and verified it in standby before the S20 submitted one synthetic message. The phone showed the intended recipient and Queued. The controller restarted 5653 once, 0.45 s after observing the queued card. The phone showed Offline 8.53 s after the restart. By 15.68 s it had refused recovery because the session was busy. The phone's TX counter remained at 86 bytes across the queued, offline and terminal samples. The PC history stayed unchanged. Both radios returned to standby and temporary Nearby Devices access was revoked. After a fresh launch, the offline view contained a single matching visible card for the correct peer marked Delivery unconfirmed. This exercises the LXMF queue with the recipient offline. It does not establish interruption during physical packet transmission or the outcome of a lost acknowledgment after peer receipt.

**Bluetooth recovery and one-way delivery passed on battery.** The S20 had background operation and retries enabled. Its CPU wake lock was held before unplugging. The PC restarted 5653 once, 25.66 s after detecting USB removal. All three synthetic messages received protocol acknowledgments during the 961.31 s interval. The PC sampled USB absence 419 times with a maximum gap of 4.61 s.

| Message | Submitted after USB removal | Acknowledgment observed | Delay including polling |
| --- | ---: | ---: | ---: |
| First | 85.19 s | 88.03 s | 2.84 s |
| Middle | 481.44 s | 482.83 s | 1.39 s |
| Last | 930.53 s | 933.34 s | 2.81 s |

**All three messages arrived during screen-off intervals.** Android recorded screen off at about 0.84 s and a wake from about 225 to 231 s. It recorded no further wake during the trial. GATT logs showed a new connection attempt about 14.4 s after the reboot. The first acknowledgment establishes delivery by 62.37 s after the reboot, before the brief wake. The exact reconnect time and continuous screen-off operation for 16 minutes remain unverified.

**The controller timed out waiting for the phone.** The S20 did not return over USB within 265 s. The PC closed its session and verified 4EAE in standby. The controller ended after 1,354.48 s. Separate USB probes of 5653 timed out. After the phone returned, its foreground service was still active and its CPU wake lock had expired or been released. Cleanup required a force-stop. Nearby Devices and notification permissions returned to their prior states, Bluetooth on 5653 was switched off and both radios passed standby checks. After reopening Messenger offline, Saved messages contained all three matching received texts from the expected peer. The live inbox, continuity of the app process and a reply from the phone were not verified.

**Wi-Fi recovery on loopback.** With a simulated Android host and modem, both the original and diagnostic clients recovered from a dropped TCP socket on the same approved network. Each used two bound connections, repeated the identity and configuration checks, sent no DATA frames and confirmed standby. The diagnostic client paused one interval of local heartbeat writes. The test closed the socket from the simulated modem. This does not establish idle expiry on a real board or Wi-Fi recovery while the phone sleeps.

### Alpha 25 Wi-Fi socket recovery on battery, 22 December 2026

**The S20 recovered on the same approved hotspot with its screen off.** This physical trial used a temporary diagnostic APK with SHA-256 `34779ec87288d1faeef00b9678cf9ddac1ec71969b5006b6bc7e265726375e82`. The only changed app source file was `radio_runtime.py`. It paused local Wi-Fi DETECT writes once and recorded timing. Normal reads, data writes and recovery logic stayed in place. Messenger used Unrestricted battery mode, the background service and automatic retries. The S20 connected to 5653's private hotspot. The PC used 4EAE. Both radios stayed on USB at 915 MHz.

A USB status query timed out before hotspot setup. The controller verified standby and cleared the temporary permission before retrying within the same time limit. The single radio session and that setup attempt took 1,533.40 s in total.

**Recovery evidence.** Android recorded the screen off from about 4.94 s until 1,155.44 s after USB removal. It recorded no charging during the message checks. The diagnostic client recorded 22.620 s from its first dark sample to the skipped heartbeat. It observed EOF 4.565 s later and reported recovery another 11.948 s later, before the first text. These intervals use embedded elapsed times. The recovery event marks the first successful status observation. The exact socket-open time was not measured. The timing is consistent with 5653's 6.5 s client idle limit and the normal two-second heartbeat. There was no board-side record of the socket close reason. On return, Messenger showed Reconnected with the same process, profile and running service. The CPU wake lock was held at both USB checks and released on returning to Messenger.

| Message | Submitted after USB removal | Acknowledgment observed | Delay including polling |
| --- | ---: | ---: | ---: |
| First | 85.11 s | 88.11 s | 3.00 s |
| Middle | 480.17 s | 481.56 s | 1.39 s |
| Last | 931.12 s | 933.91 s | 2.78 s |

The PC recorded 426 USB-absence samples across 961.53 s. All three texts matched the live inbox. After wake, the S20 sent a reply that arrived at the PC and received an acknowledgment. Four new records appeared in the PC history.

**Byte accounting.** Phone TX/RX matched PC RX/TX at the inbox check (812/1,740 bytes) and reply acknowledgment (1,007/1,855 bytes). Another 99-byte inbound frame reached the PC 10.68 s after the reply acknowledgment. The final PC RX/TX totals of 1,106/1,855 matched the changes in 5653's TX/RX counters across the run. The phone had no simultaneous snapshot for that final frame. The frame's contents were not recorded.

**Cleanup and scope.** The phone forgot the hotspot. The board's Wi-Fi credentials were cleared and Wi-Fi switched off. Both boards passed standby checks. Messenger returned to Optimized with temporary notification access removed. The original Alpha 25 APK was restored in place and verified against the APK hash in the Alpha 25 file table. Saved messages in that original APK showed all three received texts and the acknowledged reply offline. A final check found no active session, wake lock or battery exemption.

This verifies one induced socket loss on one S20 while the existing network remained approved. It does not establish the same battery result with Optimized settings, an unmodified APK, Android deep idle or a different Wi-Fi connection. A new Android network still requires foreground approval.

### Original Alpha 25 Wi-Fi with Optimized battery settings, 22 December 2026

**Background delivery failed on the S20.** The original APK in the Alpha 25 table was verified on the handset. Samsung's app settings showed Optimized and the app had no device-idle exemption. The S20 used 5653's private hotspot. The PC used 4EAE. Both radios were USB powered at 915 MHz. Each session used synthetic messages, fresh announcements, the opt-in foreground service and background retries. No heartbeat modification, firmware update or GPS sharing was involved.

**Natural battery trial.** The controller sampled USB absence 443 times over 960 seconds. Android recorded light idle at about 106 s and 497 s. There was no deep-idle event in this interval. The display woke briefly from about 347 to 390 s. The trial therefore covers two screen-off periods. The PC attempted three distinct texts.

| Time since USB removal | PC result | Phone check after the session |
| --- | --- | --- |
| 87.25 s | Acknowledged at 90.33 s | Matching received card in Saved messages |
| 480.69 s | Queued, then failed at 561.80 s | No matching card found in the inspected history |
| 930.38 s | Reticulum requested a path. The client declined the send before handing off the text. | No text submitted |

At 121.00 s, Samsung's FreecessController logged activity for Messenger and Android marked the app's partial wake lock disabled. The lock was enabled again near 351.73 s. The original app process and profile were still present when USB returned, but the foreground service had ended and the app showed Offline with a sleep warning. The controller did not resubmit the failed text. The timing links the failure to an interval of power restrictions. It does not establish the exact socket close reason or service stop time.

**Radio counters.** The PC recorded 662 bytes received, including eleven 18-byte frames. The increase in 5653's TX counter was 464 bytes. The 198-byte difference equals those short frames. Their source and contents were not established. They cannot be credited as messages or receipts from the S20.

**Forced Doze on USB.** Android's [developer test procedure](https://developer.android.com/training/monitoring-device-state/doze-standby) was used to force and release deep idle. The first attempt recorded 366.9 s of deep idle with the panel off. The app's service and Wi-Fi association were present at the 118 s check, with the wake lock disabled. The text submitted at 62.30 s failed at 131.84 s. The next send was refused and the controller stopped early. Cleanup released the system idle override, force-stopped Messenger, restored the charging display and notification setting, removed the hotspot and verified both boards in standby. A later offline check found no matching received card.

**Full 12-minute repeat.** The controller continued observing after the first refused send. All 14 Android samples showed deep IDLE, the display OFF and the same process with a foreground service. Android marked the session wake lock disabled 10.05 s into Doze and enabled it again on release. The first message was submitted at 62.97 s and marked failed at 132.77 s. At 365.05 s the PC requested a path instead of submitting another message. No further send was attempted in Doze. The first text was still marked failed 46 s after release while the screen remained off.

**Recovery after wake passed.** On reopening Messenger, the original process showed Online and Reconnected without manual reconnection. The missing text was absent from the live inbox and the inspected offline history. A new synthetic reply sent to the verified PC address arrived and was acknowledged. Its acknowledgment persisted in Saved messages. This proves the link was usable after wake. The exact instant of reconnection is unknown.

**Counter evidence.** The PC sent 1,053 bytes and received 905. The changes in 5653's RX/TX counters were 469/905. The 584-byte receive gap matches the sum of the seven PC transmissions during Doze (one 86-byte frame and six 83-byte frames). At reply acknowledgment the S20 also reported 469 received bytes, all classified. The difference does not establish that the Android counter missed bytes. The app reported an estimated CPU sleep time of zero despite the interruption. Elapsed time minus CPU uptime cannot measure a process freeze while the phone's CPU remains awake.

**Release limitation.** With Optimized battery settings, users must not rely on continuous Wi-Fi reception while the screen is off. A foreground service and a requested wake lock did not prevent interruption. The earlier Unrestricted result used a diagnostic APK. Neither that test nor this USB stress test establishes reliable long-duration delivery on other phones.

**Final state.** The S20 retained the original Alpha 25 APK and profile with Optimized battery settings. Forced idle was off, deep and light idle were ACTIVE, and Show charging information was restored. Temporary notification access, the foreground session and CPU wake lock were absent. The phone forgot the test networks, 5653's Wi-Fi storage was cleared and switched off, and both radios passed independent standby checks.

### Alpha 25 Linux and shared client checks

**Linux software checks.** The compact recovery view preserves the latest message and its state. Two additional regressions reproduced in real Tk with a stand-in worker. An in-flight poll could update the address index while a disabled list ignored its row updates. After a failed send or worker exit the displayed peer could then select someone else. Clearing an interrupted draft could also mark replacement text as a possible duplicate. Both were corrected and retested. The frozen packages built twice with matching hashes and 149 checked files each. Isolated Debian 12 and AlmaLinux 9.9 guest roots passed install, startup, 36 state checks, 10 Tk checks and removal. The same bytes passed package upgrades from Alpha 6. The Debian guest warned that it could not change ownership of its apt terminal log. Two real loopback clients exercised first contact, delivery in both directions and explicit resend after an interruption. No physical Linux-to-radio session or second Android device was used. Linux packages are unsigned and the APK is development-signed.

**Interrupted sends on restart.** The combined shared suite passed 68 tests after adding a process-exit check in `de9ca30`. A child process wrote a real private history file and exited either immediately before handing a message to LXMF or after the pinned router had placed it in its pending queue. In each case the parent reacquired the profile lock and found one queued record on disk. Startup and the following status read both showed that record as unconfirmed. Neither invoked Send or handed the message back to the router. This covers process loss with the transport isolated. It does not establish delivery to a peer or durability after a power failure. The check changed no client code.

## Android Alpha 24 on battery, 22 December 2026

The Android 13 Galaxy S20 received an in-place update from Alpha 23 to the private build from `d7ce06b59afbbc968238473f30c6d3c32b38bdec`. The installed APK matched all 39,883,470 bytes by SHA-256 `ed844034c77e93fcc8a9d06161b59b0dc29103ba61ba2316892d83e37555f726`. The development signer matched the reference Alpha 4 APK. Android lint, the embedded engine check, 315 frozen dependency files, the Android host suites and 67 shared unit tests passed. The public APK was not upgraded in this trial.

**Change under test.** Keep running in the background requests a partial CPU wake lock after leaving a promoted direct session. Automatic background reconnection still needs separate consent. Returning releases the lock. Repeated pauses share a 30-minute budget. A late Bluetooth retry now passes the original elapsed deadline into GATT setup. Deterministic tests exercised delayed promotion, loss of permission, refusal, opt-out, expiry, service replacement, cancellation and late callbacks. They do not simulate Android's actual power policy.

**Physical setup.** Only the phone ran on battery. It used 5653 over the local connection. The Windows reference peer used 4EAE over USB. Both radios stayed USB-powered at 915 MHz. The trials used a known synthetic contact, prepared stamps and no GPS. Times start at observed USB removal. Acknowledgment delays include polling. Saved message checks use the disposable profile after the radio session has stopped.

| Trial | Send times after removal (s) | Acknowledgment delays (s) | On-device verification |
| --- | --- | --- | --- |
| Bluetooth with retries enabled | 85.09, 480.56, 931.64 | 2.80, 1.42, 3.11 | All three received cards in the live inbox and Saved messages. A single return reply reached the PC and had an acknowledgment in both S20 views. |
| Wi-Fi, Optimized, retries off while away | 85.99, 481.67 | 2.53, none | First card matched both views. The second submission failed and its text was absent in both checks. The controller stopped before the third text or reply. |
| Wi-Fi, Unrestricted, retries off while away | 85.01, 480.26, 932.22 | 2.78, 1.39, 2.77 | All three incoming messages and the single acknowledged return reply matched in both views. The PC received the reply once. |

**Bluetooth passed this run.** The PC rebooted 5653 at +25.59 s. The phone recorded a GATT close 5.04 s after the reboot, a new connect at 15.81 s and an MTU callback at 16.16 s. The measured interval was 960.05 seconds. Android reported screen off at +0.87 s and screen on at +994.43 s. All three acknowledgments preceded wake. The foreground service and process survived and the app showed Reconnected. The app estimated zero seconds of CPU sleep. At the last snapshot its 2,485 RX bytes included 1,855 accepted bytes matching peer TX, 630 filtered bytes across 35 short frames and zero unclassified bytes.

**Wi-Fi failed under Optimized.** Android reported screen off at +0.43 s and screen on at +805.05 s. The controller ended the message trial at +561.42 s. At +105.51 s the S20 entered light idle. Samsung Freecess identified Messenger as frozen and Android disabled the app's partial wake lock at +120.54 s. The lock was re-enabled at +805.46 s. The service and process survived. The app estimated 678.11 s of CPU sleep. Its 919 RX bytes comprised 811 accepted and 108 filtered bytes, while the PC had written 1,534 bytes. Messenger reported Reconnected after reopening.

**Wi-Fi delivery passed under Unrestricted.** The comparison kept the same APK, profile, hardware, Wi-Fi retry setting and message schedule. The only intended policy change was the per-app Battery option for Messenger. The 960.30 s battery trial included 945.89 s between the screen toggle events at +0.22 and +946.11 s. The final acknowledgment was at +934.98 s. Android entered light idle at +105.29 s. The system log contained no matching lock disable during this run. The same process and service survived. The app estimated 1 ms of CPU sleep and showed Online without a reconnect. At the final snapshot all 1,855 received bytes were accepted, matching peer TX. The PC received 1,027 bytes, matching phone TX. The saved history check ran offline after shutdown and restoration.

**Interpretation and limits.** The results point to Samsung's per-app power policy as a contributor on this handset. A suspended CPU could interrupt the local heartbeat. The logs do not establish the exact instant or cause of a link loss. Neither Wi-Fi trial forced a disconnect or enabled retries while away. Wi-Fi recovery during sleep remains unverified. One run per condition cannot establish a general fix, battery cost, delivery after the 30-minute budget or overnight reliability.

All three trials ended inside their 35-minute limits with both boards verified in standby. Temporary hotspots were cleared, turned off and forgotten. Temporary permissions and charging display settings were restored. Messenger's Battery setting was back on Optimized in Android settings and the temporary device idle exemption was absent. No session service or CPU hold remained. The phone retained the private Alpha 24 APK and disposable profile. No firmware changed.

## Android Alpha 23 on battery, 22 December 2026

**Extended delivery failed qualification on both transports.** The private Android 13 Galaxy S20 installation matched the signed 39,883,438-byte APK from `2b2d99e109bf516801f6caab79468bf70d09b69a`, SHA-256 `01787834704a0303fae543487a79ac45a9d4b74d52806168f70c93cbfa8d5ef2`. It replaced Alpha 22 in place. The phone used 5653 and a Windows reference peer used 4EAE. Both boards stayed on USB at 915 MHz. Only the phone ran on battery. The trial used known synthetic identities, a prepared stamp and no GPS. This does not qualify packaged Linux interoperation or migration from the public APK.

| Trial with a submission | Seconds after USB removal | PC delivery outcome | Offline check on S20 |
| --- | ---: | --- | --- |
| Bluetooth, first reboot | 86.80 | Acknowledged after 2.81 s | Received card matched |
| Bluetooth, second reboot | 85.59 | Failed | No matching new card |
| Wi-Fi, first text | 85.12 | Acknowledged after 2.78 s | Received card matched |
| Wi-Fi, midpoint text | 481.08 | Failed | No matching new card |

The PC submitted each text once. Protocol traffic and internal retries are separate. The delays include observer polling. Times use the PC's USB loss observation as zero. The Android screen transitions bracket all four sends and both acknowledgments. The two successful messages were checked again after stopping Messenger. The failure checks found the previous success at the top of the saved history and no failed text there. No session reached the third scheduled message or the return-reply step. This small sample cannot estimate a population delivery rate.

**Bluetooth.** Background retries were explicitly enabled. The first trial showed a new Android GATT connect 33.03 seconds after the 5653 reboot. USB returned about 177 seconds into the interval. The service was still active on return. A separate setup failed before reboot when the service switch stayed off. In the last trial the original GATT connection closed at +5.18 seconds relative to the reboot. Connect occurred at +123.93, the MTU callback at +124.31 and close at +125.40. The same Messenger process returned offline with no service. The app warned about standby. Independent USB readback confirmed standby.

**Interpretation.** The final GATT attempt began about 118.8 seconds after the original close. This is consistent with very little time remaining in the engine's 120-second retry window. The trace does not establish the exact internal deadline, cause of the delay, or reason the attempt ended. A new host test exercises expiry while reading the board fingerprint and during radio activation. It verifies cleanup without a message write. It does not correct or reproduce Android scheduling.

**Wi-Fi.** One setup reopened the notification page instead of the Wi-Fi list. Returning from that page restored the list. In two separate interruptions Android Settings rejoined the lab hotspot and Messenger recovered without another Start in the same process and profile. Total times were 49.20 and 52.80 seconds, including 5.44 and 5.66 seconds after resuming Messenger. One setup then stopped at the blocked notification channel. The next ended with the phone still on USB. Neither exchanged application text. These results establish foreground recovery after network rejoin.

The separate battery run used Keep running with background retries off. Android reported screen off at +1.99 seconds and the first wake at +580.98 seconds. The midpoint failure ended scoring at +560.44 seconds. The same process and foreground service were present on return. Messenger showed Reconnected and one of two matching cards. The snapshot showed 1,477 received payload bytes, consisting of 811 accepted and 666 filtered bytes. All 37 short frames had signal reports. The PC emitted 1,534 payload bytes overall and had emitted 811 by the first acknowledgment. Neither the frame totals nor the later Reconnected label identify where the second message was lost.

**Service and cleanup.** Android runtime permission was granted while the specific session channel was blocked during setup. Its cause was not established. After restoring the channel and completing the battery interval, the controlled Wi-Fi channel test disabled only that category while Messenger was behind Settings. The foreground service was absent after 2.30 seconds with the process and permission intact. Restoring the enabled, silent category did not restart the service. The UI showed a warning, Keep running off and the session online. Deliberately enabling Keep running again left background retries off. Stop ended the service. The equivalent check with retries already enabled remains open.

All seven sessions closed within their individual limits. Cleanup included fallback app stops on two early endings. Final readback verified both expected images, both radios in standby, the temporary hotspot removed from the S20, 5653 Wi-Fi storage cleared and Off, the original permission settings restored and no Messenger process or service running. No firmware was changed.

## Linux Alpha 23 reconnect and package verification, 22 December 2026

**Private packages from `0f569d8`.** Reconnect after a worker exit requires a deliberate action. The inbox retains the draft and warns before a possible duplicate. A custom configuration is checked after confirmation and again in the worker. Reticulum subsequently opens the file separately. A draft edited under different identities stays blocked even if the first identity returns. The operator can copy and clear it.

| Artifact | SHA-256 |
| --- | --- |
| DEB | `7f90202d890773864f100123d04e396d675317a8e6c24383263f002ae17997f0` |
| RPM | `d948fc3e803ae1d8a82d292420e78e3dc766b5aa67d30ca96521f1542a4faf0e` |

Two offline builds produced identical bytes in each format. The payload checks verified 149 files per format. A clean installation in each disposable Debian 12 and AlmaLinux 9.9 environment passed startup, 36 state checks, seven Tk desktop checks and removal. Separate installs upgraded from Alpha 6 to `0.1.0~alpha23-1`, checked the launcher and installed application sources, then removed the packages. Both starting binaries matched GitHub's Alpha 6 asset digests. The initial offline APT upgrade could not resolve a local filename. Using the absolute package path succeeded.

**Limits.** The environments ran under WSL with Xvfb and isolated loopback. No live RNode, native RHEL or existing user profile migration was exercised. The 760×540 mixed-identity case used real Tk and simulated identity changes. The earlier 800×600 simulated capture shows that long recovery warnings can hide the conversation. The real process-exit check stopped the engine before acceptance. The case where LXMF accepted a send before the worker died still needs a real engine check. Both packages are unsigned.

## Android Alpha 22 physical recovery, 22 December 2026

**Both transports recovered and delivered messages in the background. Continuous screen-off operation remains open.** The installed APK matched the private Alpha 22 build from `19748fc` documented below. A Galaxy S20 on Android 13 used 5653. The Windows PC used 4EAE over USB. All three devices stayed on USB. Each 915 MHz session used the existing synthetic profile, two-way Reticulum control traffic, three distinct PC texts and one phone reply. Each completed within its 25-minute limit, including setup and cleanup.

| S20 link | Background interval | First acknowledgment | Middle acknowledgment | Last acknowledgment | Live inbox | Reply |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Bluetooth LE | 909.95 s | 4.05 s, ON | 1.67 s, OFF | 3.55 s, OFF | 3/3 | Received and acknowledged |
| Wi-Fi | 906.25 s | 3.70 s, OFF | 1.98 s, ON | 2.22 s, ON | 3/3 | Received and acknowledged |

Times measure the controller's observation of delivery after submission, including polling. ON and OFF refer to Android's display state at submission and acknowledgment. The PC dispatched the last texts 889.12 and 890.95 seconds into the respective background intervals. For each transport, the original Messenger process returned with the same profile, showed Reconnected and displayed all three matching Received cards. After the app stopped, a fresh offline launch showed the four Bluetooth records. A second launch after Wi-Fi showed all eight new records, including the two acknowledged replies. The offline view started no Messenger service.

**Bluetooth.** Two preliminary sessions exchanged announcements but ended on early wakes before any reboot or text. The controller stopped the app and verified cleanup both times. In the completed trial, background recovery was enabled and 5653 was rebooted once with the display OFF. Relative to that reboot, the phone logged GATT close at about 5.04 seconds, connect at 13.62 seconds and an MTU callback at 14.32 seconds. These events and the later message exchange support recovery. They do not establish the exact time at which the modem was ready. The display woke before the first text.

**Wi-Fi.** Removing the test network caused Messenger to show Offline with retries pending. USB confirmed 5653 had entered standby. The controller rejoined the same temporary hotspot through Android Settings. Messenger reconnected 5.48 seconds after returning to the app, 50.16 seconds from the start of the interruption, with no second Start radio command. Background running was enabled for the following delivery interval. Background retries stayed off. Automatic network selection and recovery during Wi-Fi sleep were not tested.

**Sleep limits.** Android reported separate sleep-to-wake intervals of 23.68, 491.94 and 239.76 seconds on Bluetooth and 242.75, 24.82 and 22.92 seconds on Wi-Fi. They include display transitions. Power-button wake events split both trials. The controller requested sleep again from Home and kept monitoring the same process. USB power and regular ADB sampling limit conclusions about unplugged standby and deep idle.

**Byte accounting.** The final Radio details samples after the replies showed 1,855 accepted bytes on Bluetooth and 1,835 on Wi-Fi, exactly matching the PC's recorded transmitted bytes. The S20 also counted 104 and 65 short frames respectively, all with modem signal reports. Their byte totals matched the filtered bytes (1,872 and 1,170), with zero unclassified bytes. Wi-Fi RX rose from 2,987 to 3,005 bytes in the 3.15 seconds between the acknowledgment and details samples. In the opposite direction the PC saw 36 and 54 extra bytes in two and three 18-byte frames. Their source was not established. Raw byte totals are not delivery counts.

**Cleanup.** Both boards returned to verified standby, 5653 had Bluetooth off and Wi-Fi cleared and Off, and the S20 forgot the temporary network. The controller verified that Messenger and its service stopped and restored notification and Nearby Devices permissions and the charging display. No firmware changes or GPS reports were part of these tests. The separate Android service integration was absent from this APK.

## Android Alpha 22 saved messages, 22 December 2026

**Private build.** Android source `19748fc10e5a25c3cee62b68d65534296560e478`, APK SHA-256 `29689928e53de0c3e6c482fd5d01bf821427ba908fddc8af2687bbd767e958ef`. The Galaxy S20 on Android 13 received an in-place update from Alpha 21. The installed bytes matched the signed build. The signing certificate, Android permission set, radio runtime and 315 frozen dependency files matched the previous build. APK inspection, alignment, lint and embedded Python checks passed.

**Physical phone.** With Messenger closed and both test permissions off, we launched the app and opened Saved messages directly from setup. Both texts from the Alpha 21 battery run appeared once each with the expected sender and Received state, in portrait and landscape. An older message stayed visible across rotation. Back to setup and Android Back returned to setup. Separate checks starting from the paired Bluetooth and Wi-Fi forms preserved each selection and its visible fields. No connection, announce, send or pairing was requested. The system service listing showed no Messenger service during the checks. The first probe misread an empty service search as a shell error. The completed checks used the full service listing. The app was closed and the original rotation, permissions and empty USB forwarding list were verified.

**Local checks.** All 64 shared tests and the three Android host suites passed. They cover a missing, locked or malformed profile, loading a restored profile without creating a lock file, preserving saved bytes, labeling interrupted sends unconfirmed and starting the engine after a read. Two fresh PC loopback peers exchanged direct text, a reply and a large message, then reopened history with the same identity. Simulated Bluetooth and Wi-Fi adapters exchanged direct and 2,048-byte resource messages and passed the simulated Wi-Fi loss and standby checks.

**Limits.** This build predates the concurrent Linux recovery and Android service changes. This was an offline UI check on one handset. It did not repeat the Alpha 21 over-air battery recovery trial, validate live Wi-Fi during sleep or establish operation after a prolonged idle period.

## Android Alpha 21 battery recovery, 22 December 2026

**Bluetooth recovery and message delivery passed on one Galaxy S20.** The installed APK matched the private Alpha 21 build below. The phone used an existing paired session on 5653 with background running and retries explicitly enabled. A Windows Reticulum peer used 4EAE over USB at 915 MHz. Only the phone ran on battery. The 16-minute limit included setup, cable changes and cleanup. The measured unplugged interval lasted 296.03 seconds with 212 USB absence samples.

| Event | Seconds after the PC detected USB removal |
| --- | ---: |
| Android recorded screen off | 0.93 |
| Controller rebooted 5653 once | 21.14 |
| First text submitted / delivery observed | 78.80 / 81.72 |
| Second text submitted / delivery observed | 236.14 / 237.58 |
| Battery observation ended | 296.03 |
| Android recorded screen on | 297.49 |

Android battery and display events bracketed both deliveries. The app's Bluetooth log showed the old connection closing about 5.48 seconds after the reboot, a new connection attempt at 32.58 seconds and successful MTU configuration at 33.24 seconds. These timings use the phone clock aligned to the PC before unplugging. They do not establish exactly when the modem became ready or which local probe failure path ran.

**The live inbox check was interrupted.** The service was still active when USB returned. USB debugging dropped during the display check. The controller recorded incomplete cleanup and Android recorded a permission-change exit during permission restoration. We verified both saved PC rows as delivered. A fresh Messenger process on the same test profile, using its existing loopback setting with no listener or forwarding, showed both exact messages once each as Received from the expected sender. This confirms persistence. Same-process inbox continuity remains unverified.

**Cleanup verified separately.** The follow-up verified both boards in standby, 5653 Bluetooth off and Wi-Fi storage clear, both temporary Android permissions removed, original display settings intact and Messenger stopped. No firmware changed. This short run does not establish sustained idle reliability, Wi-Fi recovery during sleep or safe delivery across a power loss during a send.

## Android Alpha 21, 20 December 2026

**Private build.** APK from `2c99c666eab235dd47a887bebd0fb818716a5175`, SHA-256 `68f588433045a77a77ce4f47efd4925a5634609a9012ed5f41a462f1f4d8b0f8`. The two new host regressions failed against the previous Bluetooth implementation and passed after the fix. The first reproduced a late negative local DETECT result followed by a separate disconnect. The second reproduced a disconnect during a DATA write that the Bluetooth layer marked recoverable. The existing Python send path already treated a failed DATA write as terminal.

The new Bluetooth code gives the disconnect callback a separate 750 ms observation window after a rejected DETECT within the existing 12-second frame cap. Rejection alone still ends the session. The retry status distinguishes an expired window with zero attempts from failed adapter attempts. All 58 Python tests and all three Android host suites passed. The APK passed lint, certificate, alignment and embedded-content checks. These tests reproduce a plausible timing failure. They do not establish the exact callback ordering on the S20.

The Galaxy S20 received the update in place and the installed APK matched the build byte for byte. Both 915 MHz setup sessions exchanged Reticulum announcements over 5653 and 4EAE and enabled the background service. Windows still saw the phone on USB when the 125 s and 142 s unplug windows expired. Neither session rebooted 5653 or submitted a test message. Both ended with the boards in standby and the temporary Nearby Devices and notification permissions restored. These sessions provide no battery recovery result.

## Android Alpha 20 on the Galaxy S20, 20 December 2026

**Private build.** Android sources at `7b7ac316f446b5b286132682f14fbb902a6fe466` produced an APK with SHA-256 `53a6a81c96ebbd11f37ef1d696dd46909580cf4a590c4e9b55af54a1a782b2ec`. The S20 installation matched it byte for byte and retained the existing synthetic profile. The APK passed signature, alignment, dependency, embedded-code, JVM and lint checks. All 57 Python tests passed. A Windows peer and two USB-powered Heltec V4 boards used the same 915 MHz bench profile. No changes were made to radio firmware.

**Bluetooth recovery with a sleeping, USB-powered phone.** We chose Allow reconnect, enabled Keep running in the background, confirmed the foreground service and separately granted background retries. With Messenger behind Home and the display OFF, we rebooted the phone's Bluetooth board once. The app's Bluetooth log showed a close at 5.00 seconds and another connect call at 15.61 seconds from reset. This timestamp measures the start of a connection attempt. A PC message submitted at 46.14 seconds was acknowledged at 50.30 seconds, before wake. Power samples continued to show OFF with unchanged wake and sleep timestamps. After manual unlock the same Messenger process showed Reconnected and one matching received card from the expected address. The controller stopped Messenger, restored both temporary permissions and charging display settings and verified both boards in standby.

**Bluetooth recovery with the phone on battery failed.** With both options enabled, we unplugged only the S20, locked it and rebooted the Bluetooth board 21.16 seconds after USB disappeared. The PC submitted one synthetic message at 78.48 seconds. The first acknowledgment never arrived during the 295.25-second observation, so the controller withheld the second message. Phone screen events bracketed the run. The S20 was still off USB at the cleanup deadline. The PC placed both boards in standby and disabled test Bluetooth. When USB returned we found the process and service still running. The inbox reported a rejected Bluetooth write. The app log placed local cancellation and a connection-state callback in the same millisecond about 5.48 seconds after reboot, followed by close and no recorded reconnect. This does not prove which callback reached the app first or whether Android suspended execution. We stopped Messenger, revoked both temporary permissions and independently verified both radios in standby.

**Interrupted outbound queue passed with both options enabled.** The peer announced and entered verified standby. Messenger accepted a single new text and showed Queued. We rebooted the phone's radio. The app showed Offline at 8.67 seconds, blocked recovery of the busy session and marked the text Unconfirmed. The TX counter held at 86 bytes from the queued observation through the terminal warning. The peer's history stayed unchanged. The test checked the LXMF queue and did not establish what happens if power fails halfway through a modem transmission.

**Remaining limits.** One handset, two radios and short trials. No evidence of overnight operation, recovery after process eviction, Wi-Fi recovery during sleep or sustained delivery across an unattended mesh.

## Android Alpha 19 follow-up on the Galaxy S20, 20 December 2026

The trials used the same verified Alpha 19 APK below, an existing synthetic contact, a Bluetooth board and a USB peer at 915 MHz. Both boards stayed on USB. These were separate trials.

* **Interrupted idle link with display off.** After a board reboot, the app's Bluetooth log showed a closed connection after 5.03 seconds and no new connection attempt during the 39.06-second OFF observation. The same process recovered the original board and profile 5.78 seconds after we reopened Messenger. Both directions passed a fresh announcement check. The Alpha 19 retry policy required the foreground.
* **Phone on battery, existing link.** We pressed Home and physically unplugged the S20. The controller sampled USB absence 204 times over 296.69 seconds. A PC message at 60.69 seconds was acknowledged at 64.91 seconds. A second submission at 236.38 seconds was acknowledged at 238.03 seconds. Android screen-off and screen-on events bracketed both exchanges. After reconnection the same process showed both matching received messages exactly once. The PC sent 1,006 bytes, matching the phone's accepted count. Another 180 bytes came from ten filtered 18-byte frames with modem signal reports. Their origin is unknown. This test does not measure battery drain or prolonged idle behavior.
* **Interrupted outbound queue.** The peer announced and entered verified standby. We submitted once, observed Queued, then rebooted the Bluetooth board. Messenger showed Offline after 8.91 seconds, refused to reconnect a busy session and marked the row Unconfirmed. Local TX read 0 at Queued, then 86 bytes at both the first offline observation and the blocked-retry warning. The peer's history stayed unchanged. Messenger warned that it could not confirm standby. Independent USB checks confirmed both boards in standby. The timing does not prove interruption inside the modem FIFO or after a full payload transmission.

The initial battery attempt ended before unplugging. The initial queue setup lost the phone's USB connection before submission. We stopped the app and verified permissions and both standby states before the replacement runs. Neither incomplete attempt counted as a pass.

## Linux Alpha 20 worker recovery, 20 December 2026

Two independent builds from `605e02c99eb1b76b969751de5db9f1b6a06713d9` produced identical packages for each format. Both passed verification of 149 files, installation, launch, 27 state checks, six desktop scenarios and removal. The tests used isolated Debian 12 with Python 3.11.2 and AlmaLinux 9.9 with Python 3.9.25 under WSL, a virtual display and local synthetic traffic.

| Format | SHA-256 |
| --- | --- |
| DEB | `17b1fa4dc5d3bb0e146ad548295fdb36bc2d57ec90b64d6175d4e243c75b55ec` |
| RPM | `88f6cbe0224fd34ba5c3bcead0746f69bcd36598f8db1edc781cf96ff43ca962` |

The integrated 800 × 600 UI captures show setup retry, a retained draft with Send disabled after worker loss and successful manual reconnection. A forced worker exit left eleven semaphore objects pending until Python shutdown. A separate repeat with isolated shared memory found zero afterward. The Debian package manager logged an ownership warning in the isolated environment. Native RHEL and a physical Linux radio remain unverified for this build.

## Android Alpha 19 on the Galaxy S20, 20 December 2026

The installed APK matched commit `09a06c3f75a15e6cc7f3de243e823dab26ebfe41`, SHA-256 `fe3170f7d6e19a334c75d12aff59e7973e37b91d78b36cc58b754c46ed89bcdd`. No firmware changes. Tests used a USB-powered Galaxy S20, an existing synthetic contact and two Heltec V4 boards at 915 MHz. The phone controlled one board. A Windows test peer using the Reticulum and LXMF libraries controlled the other via USB.

**Bluetooth LE.** After the board reboot, the app showed an idle retry after 8.55 seconds. It reconnected to the same board in 19.42 seconds without a second Start action. The Bluetooth state callback preceded local cancellation in this trial. The earlier two trials showed the reverse order. The logs establish that difference, but cannot identify the internal failure that ended the earlier sessions.

A PC message was acknowledged 3.17 seconds after submission while the phone was on Home with its display OFF. The measured OFF interval was 50.14 seconds. After manual unlock Messenger showed one matching incoming card and the reply was acknowledged. There were exactly two new history records. The phone accepted 926 bytes, matching PC output, and counted one additional 18-byte filtered frame with modem signal metadata. The modem and app both reported 944 bytes received. The origin of the filtered frame is unknown. The PC received all 659 bytes counted by the phone as transmitted.

**Wi-Fi.** Android Settings rejoined the temporary hotspot. Messenger resumed the session in 5.53 seconds from returning to the foreground, 50.19 seconds after initiating the interruption. No second Start action was needed. The PC observed an acknowledgment 3.00 seconds after sending while the display was OFF. The measured OFF interval was 48.61 seconds. After manual unlock the inbox contained one matching message and the reply was acknowledged. The history gained exactly two records.

At the reply check the app had accepted 926 bytes and sent 659 bytes, matching the PC in both directions. The PC received another 99-byte frame after the app snapshot during shutdown. The board's cumulative TX rose from 659 at the end of the preceding test to 1,417, a difference of 758 bytes. This matched the PC's final receive total. Cumulative RX increased by 926 bytes. The logs record frame sizes only. They do not identify the last frame's purpose.

**Scope and cleanup.** One successful trial per transport. Both recoveries were foreground retries after an idle interruption. Screen-off messaging was measured on the recovered connections with the phone on USB power. Neither trial establishes reconnection while asleep, uninterrupted overnight service, battery-only endurance, recovery of in-flight sends, or survival of process eviction. New contact discovery remains untested on this build. The controller used app UI checks, phone power readings, local protocol acknowledgments, matching message records and radio counters. It verified that the app had stopped, both boards were in standby, the temporary Wi-Fi network had been removed from phone and board, board Wi-Fi and Bluetooth were off and the phone's temporary permission and charging display change had been reversed.

**Software checks.** All 56 Python tests passed. The Android host checks exercised callback ordering, local heartbeat failure, overflow, failed DATA writes and idle recovery. The private APK passed lint, alignment, signature and embedded-code checks. Separate loopback tests with simulated modems passed recovery followed by bidirectional messages and 2,048-byte transfers. No firmware or public release changed.

## Android Alpha 18 on the Galaxy S20, 20 December 2026

Installed the private build from `2fccf42` and verified the installed bytes. Bluetooth reached Online but failed automatic recovery 8.71 seconds after restarting the board. Allowing a timed-out write of the exact local DETECT request to qualify for idle recovery was insufficient. The Bluetooth cancellation again preceded the connection-state callback. No message was submitted during that Bluetooth trial.

After Android Settings rejoined the temporary network, Wi-Fi recovered in 5.48 seconds from resume and 50.59 seconds overall. Announcements crossed in both directions. Android initially reported OFF after disabling charging information, but the next power check failed before message submission. A separate 30-second phone check showed stable OFF readings from 2.75 through 30.26 seconds. Both trials ended with verified standby and temporary network and permission cleanup.

## Android Alpha 17 on the Galaxy S20, 20 December 2026

The in-place update from Alpha 15 preserved the synthetic profile. The installed base APK matched the signed Alpha 17 file, SHA-256 `8617eaca3331cceca13d57fe997b916a0ee0ff88462d186443a7c4c7b90f653a`. One later ADB read failed the comparison. The digest computed on the phone, a separate byte comparison and a repeat check all matched. The cause of the failed read is unknown.

**Bluetooth recovery failed.** The paired board connected, the user-authorized retry option was active, and the app showed zero sent bytes and zero announcement writes. After a USB reboot of the board, the app requested a manual restart after 8.61 seconds. The app-specific Bluetooth log showed cancellation, close and unregistration before a connection-state callback. A stalled local heartbeat is consistent with the timing. The log did not identify the failed write. The trial ended before any message or sleep check.

**Wi-Fi foreground recovery passed once.** The first USB readiness check timed out before hotspot setup. The repeat verified standby. Removing the temporary network led to an offline indication after 5.31 seconds. USB confirmed standby. The controller rejoined the same hotspot in Android Settings and reopened Messenger. Messenger reconnected in 5.55 seconds from resume, 49.61 seconds from initiating the interruption. It kept the original process and profile without another Start action. Idle TX and announce counts stayed at zero. The PC received a 231-byte phone announcement, and the phone received a 236-byte PC announcement.

**Screen-off delivery remains unverified.** With Always On Display disabled and USB charging, Android reported DOZE and DOZE_SUSPEND. The controller required OFF within 22 seconds, so it sent no background message. After the manual unlock it stopped Messenger using the fallback stop. Cleanup removed the temporary hotspot and its saved network, restored the phone permission and verified both radios in standby with board Wi-Fi cleared and off. No firmware changed.

**Separate simulation.** With synthetic identities and loopback transports, both Python adapters recovered from idle loss after a foreground transition. Both directions delivered with the recipient making no status calls until the sender had an acknowledgment. Two-way 2,048-byte transfers and standby passed. This used simulated Bluetooth and Wi-Fi bridges and did not exercise Android power management.

## Messenger Alpha 17 integration, 19 December 2026

Built all three private packages from `0cb9d0a41be006a0f25e8904c5ca98d088089a32`. The Android and Linux packages contain the same shared engine. No firmware changed.

**Shared engine.** All 54 Python unit tests passed. With a previously learned path and an offline interface, a real local Reticulum connection refused Send and Announce without a new history entry. Tests also covered loss during persistence, failed rollback, late acknowledgements, simulated adapters, bidirectional text, 2,048-byte transfers and profile restart. Loss before the interface detects it or after LXMF accepts a message can still leave the outcome uncertain.

**Android.** The signed APK passed host checks, lint, alignment, certificate and embedded-code checks. The JVM suite exercised 36 MessengerHost checks including actions waiting behind an offline or unsuccessful status poll, changed radio sessions, draft retention and interruption during bonded reconnection. These checks did not exercise the actual Android dialogs, hardware or screen-off delivery.

**Linux.** Repeated builds produced identical DEB and RPM bytes. The payload checker verified 149 files per package. We installed and removed the packages inside disposable Debian 12 (Python 3.11.2) and AlmaLinux 9.9 (Python 3.9.25) filesystems in an isolated WSL environment. Each passed 23 state tests and four Tk scenarios with real loopback connections under a virtual X display. The scenarios included bidirectional messages between two clients, a 2,048-byte reply, failed history saves and stalled shutdown. Debian's package manager warned about the owner of its own terminal log inside the namespace. Package content and permission checks passed. Native Red Hat Enterprise Linux, a full desktop window manager and physical Linux radios remain unverified.

**Separate window check.** Synthetic rows and a real Tk window confirmed that Escape and Enter on Keep open preserved the draft and recipient. With the worker paused and the graceful timeout shortened for this check, the window remained responsive. It preserved editable text and showed an unconfirmed stop after forced termination.

## Android Alpha 15 on the Galaxy S20, 19 December 2026

**Foreground Wi-Fi recovery passed once.** The installed package matched the private build at `7db5e53` (SHA-256 `af231ef917e7332b252d2e05a96bc861ceeb69417b233099287e86b8ab9e8112`). The Windows controller removed the temporary network from the S20 during an idle direct session. The offline indicator appeared 5.31 seconds after the removal request. A USB read confirmed the board had entered standby. The controller rejoined the same hotspot through Android Settings and brought Messenger back to the foreground. After 5.50 seconds Messenger showed **Online** and **Reconnected** without another tap on Start. Total time from initiating loss was 48.94 seconds. The process and profile stayed the same. Android network selection was a separate step.

The phone showed zero transmitted data bytes and zero announce writes during the idle check. The PC then received the phone's requested announcement on the 915 MHz link. The phone already counted 18 received bytes before the PC started its radio. The origin of the additional traffic remains unresolved. This idle trial does not establish automatic recovery of a pending delivery.

**Screen-off delivery remains open.** Android did not report a confirmed OFF panel during the eight-second setup window. The phone reported the keyguard after wake through the 90-second deadline. The controller stopped Messenger and sent no background test message. The PC verified both radios in standby, removed the temporary network and verified Wi-Fi cleared and off on the board. No firmware changes.

## Android Alpha 13 and 14 on the Galaxy S20, 19 December 2026

Both private updates preserved the test profile. We verified the installed packages against the builds at `cca3a25` and `3840392` and checked the signing certificate. The phone used the temporary access point on a V4 running the recovery image. The Windows peer used a second board on stock 1.86 over USB. Both exchanges used synthetic messages on a direct 915 MHz link and a previously established contact.

**Lost connection.** In each run the peer announced and entered standby before the phone queued a message. We removed the Wi-Fi network. The phone showed **Delivery unconfirmed** before Stop, and USB independently verified standby. After rejoining the same hotspot and manually reopening Messenger, the exact same message still showed **Delivery unconfirmed**. Messenger recorded zero outgoing DATA bytes and zero announcement writes during the 12-second idle check. The PC history contained no repeat of that message through the end of the exchange.

**Delivery.** After we pressed Home on the S20, the PC sent new text and received the LXMF acknowledgement while Messenger remained in the background. The phone stayed awake and the app kept its process. On resume the message appeared once with the correct sender. The PC verified the signed response and Android showed its acknowledgement. Neither screen-off delivery nor automatic reconnection was tested.

| Direct Wi-Fi test | Alpha 13 | Alpha 14 |
| --- | ---: | ---: |
| Wi-Fi loss first visible | 4.12 s | 5.17 s |
| Time behind Home | 51.42 s | 48.41 s |
| PC send to LXMF acknowledgement | 3.01 s | 6.11 s |
| PC sent / S20 accepted | 926 / 926 B | 926 / 926 B |
| Filtered on S20 | 54 B | 0 B |
| RX before the PC radio started | 54 B | 0 B |
| Phone RX / later modem RX | 980 / 980 B | 926 / 962 B |
| Phone TX at snapshot | 659 B | 659 B |
| Modem TX / PC RX at close | 758 / 758 B | 659 / 659 B |

Acknowledgement timing starts at the PC send request. On Alpha 14 the first subsequent USB DATA write was recorded 3.78 seconds later. The timing includes host processing and scheduling. Two observations cannot establish a performance regression or a radio distance.

**RX accounting.** The Alpha 13 run received three 18-byte frames before we brought the PC radio online. The rest of the phone's RX lengths matched the PC sends. Both builds recorded zero unclassified bytes at the details snapshot. The modem RX and TX values show counter changes from the post-interruption standby check until shutdown. They span a longer interval than the phone snapshot. On Alpha 13 the PC recorded another 99 B after the snapshot. On Alpha 14 the six received lengths matched the PC output in order. Alpha 14 added signal counters. All six DATA frames followed RSSI and SNR reports. There were no short frames in the Alpha 14 phone snapshot. The modem recorded 36 more RX bytes by the later USB check. Their frame lengths and source are unknown. These reports describe the modem's output and do not identify a transmitter.

**Retry confirmation.** A host test simulated a lost send response in the Android bridge. It reproduced the earlier loss of the retry warning after switching to Inbox. The Alpha 14 logic asks before another attempt, including after returning to the draft. The physical Wi-Fi interruption tested a different failure. It did not force a missing bridge reply.

Both radios finished in standby. The temporary network was forgotten on Android, and the radio's access point was cleared and disabled. The firmware was unchanged.

## Wi-Fi recovery and queued sends on the Galaxy S20, 19 December 2026

The Android Alpha 12 app and the Windows peer used two Heltec boards at 915 MHz. The S20 used a temporary Wi-Fi hotspot on the same private recovery image listed below. Windows used USB on stock 1.86. Only synthetic messages and test frames were used.

**Interrupted message.** The PC announced and entered standby. The phone queued a message to that peer. We removed the temporary network while the send was pending. The first observed offline state came 4.14 seconds after the removal request. USB confirmed standby before the app issued Stop. The offline message still read **Queued**. Alpha 13 changes the visible status to **Delivery unconfirmed** when the direct radio detaches. It preserves the stored record so a later acknowledgement can still resolve the message. The private APK at commit `cca3a25` passed the host checks. The S20 ran Alpha 12 for this earlier trial.

**Recovery.** Android Settings automation failed to rejoin the original hotspot. On a new temporary hotspot on the same board, an explicit restart restored the same phone profile. A single outgoing card matching the test prefix and peer showed **Delivery unconfirmed**. The original random suffix was not retained across sessions. The phone showed zero transmit bytes and zero announcement writes through a 12-second idle check. The matching message was absent from the Windows peer through the subsequent exchange. In a separate check with Messenger closed, the S20 left the hotspot with a TCP connection open and manually rejoined the same hotspot. A new TCP client verified both firmware hashes, standby and an unchanged TX count. This checks Wi-Fi and modem recovery only. Automatic Messenger reconnection remains unverified.

**Home screen.** Messenger stayed in the same process for 51.25 seconds behind Home. The PC sent a message and observed its LXMF acknowledgement after 3.02 seconds, before reopening the app. The intended message and sender appeared once on resume. The PC verified the signed reply, and the phone showed an LXMF acknowledgement. This test covers a short background interval with an awake screen. It does not establish screen-off, Doze or process-restart delivery.

**Byte counts.** USB recorded 926 B sent by the PC. The phone's details screen reported 1,070 B total, 926 B accepted, 144 B across eight filtered short frames and zero unclassified bytes. A later modem read showed a 1,088 B RX increase, 18 B more than the earlier phone snapshot. The samples were taken at different times. The source of the extra traffic is unknown. In the other direction, phone TX, modem TX delta, PC USB RX and adapter RX each measured 659 B.

**Standby queue.** With the modem offline, READY reported space at 6,143 B and full at 6,144 B. The Wi-Fi socket expired after 6.55 seconds. The replacement connection reproduced both boundaries without an intervening reset or explicit queue clear. The TX counter stayed unchanged across both fills.

**Active queue.** One attempt ended after a control packet because a periodic airtime sample missed the timing window. In the completed attempt we used the TX counter to time the interruption. A temporary short-term airtime limit held back two 16 B records after a 16 B control. The parser answered a Detect after each record. The socket expired 6.72 seconds after the final replies. The replacement client found standby and an unchanged counter before turning the radio back on. With the limit restored to zero, the peer received a fresh 16 B control. It saw only the two controls and TX increased by exactly 32 B. These observations support discarding the pending records. We could not read the internal queue depth directly. No packet was interrupted mid-air.

**Run limits.** The standby check, active queue test and background exchange used separate sessions. Some runs ended early during setup, Android Settings navigation or a read-only USB relay status query. These failures are included in the private bench record. Both boards returned to standby, the temporary hotspot configuration was cleared and Android forgot the test networks. No firmware changes were made during these tests.

## First contact and Bluetooth recovery on the Galaxy S20, 19 December 2026

This run used private Android Alpha 12 (`a52ce10`), a paired Heltec V4 PA R2 running the private recovery image, and a stock 1.86 RNode on Windows USB. The Windows peer used the Alpha 12 adapter. The two nodes communicated directly at 915 MHz. Messages were synthetic. The earlier Wi-Fi results below apply to the older firmware.

**Board update.** The full 16 MiB backup passed the device checksum and local readback checks. The extracted rollback application matched the archived `3c2ec00` build. The partition table and written application sectors passed verification. On reboot, both stored and running digests matched, the GPS sequence advanced, and the board reported the expected identity. The passing image stayed installed. This run verified rollback material without performing a rollback.

| Artifact | SHA-256 |
| --- | --- |
| Private application | `cfa96172c337da1e258aeb21b02a6d94a27cd093e6e5eaaa95a7204a5d3ffb43` |
| Running and stored firmware digest | `0f676a5c6f38953b2f5fd21da2138395efa75659acf84beffe66336f23e8bc94` |
| Rollback application | `159378ff2fef8f238998d1870192de7312f6ea9fd580d822eb44ebe5bdc54051` |

**Messenger process loss.** Two setup attempts ended before sending. The first encountered a counter parser encoding error. The second missed the 45-second idle readiness deadline. The cause of the timeout remains unknown. Both ended in standby. In the completed run, Messenger was force-stopped during an idle Bluetooth connection. USB observed standby 1.72 seconds after the process exit check, before the controller requested any shutdown. Bluetooth remained enabled on the board. An explicit restart showed the same profile and board in two online samples 11.5 seconds apart with zero TX and zero announcement writes.

**First contact.** The new PC identity started with empty message history, no path and no cached phone identity. The phone announced first. The incoming message body and new sender address were absent from the visible Android accessibility tree while verification was pending. The correct text and sender appeared after the PC announcement. The PC verified the signed reply. Both directions received LXMF acknowledgements. The PC history had exactly two matching records.

| Direction | Independent USB DATA lengths in bytes | Cross-check |
| --- | --- | --- |
| PC to S20 | 86, 83, 195, 211, 236, 115 | 926 B at USB, board RX and S20. All 926 B accepted. |
| S20 to PC | 231, 118, 115, 195, then 99 | 659 B at acknowledgement. At shutdown board TX, USB and PC adapter RX each measured 758 B. |

**Board restart while editing.** With the stock peer idle, the controller reset only the Bluetooth board over USB. The foreground app showed link loss within 8.78 seconds, hid Send and retained both fields. Canceling Stop and reopening the draft from Inbox each preserved the exact recipient and body. Confirming Stop warned about discarding the draft and loss of standby confirmation. After explicit restart the same profile reconnected, with no draft to resume, no announcement writes and zero TX. During this separate idle reconnection the phone and board each counted 36 RX bytes. Frame boundaries and origin are unknown. The board counter counts payload offered to the host. It cannot establish who sent it. Both boards were in standby at the end without recovery commands. The temporary phone permission was restored.

**Studio.** Chrome used a restricted serial adapter to read the physical board. Both digests and the four-character name matched. One diagnostic request returned one empty-session reply. Three Basic and three Advanced samples each matched all 8,192 pixels of the corresponding OLED buffer, including the name area. These checks cover the logical display, not physical brightness. The label grants no update privileges.

Open checks include loss during a queued transmission, Wi-Fi recovery on this image, a populated diagnostic session, background delivery, a blocked direct path with an independent relay, and clean startup reliability. This trial reused a Bluetooth pairing. First contact refers to Reticulum identities.

## Android Alpha 12 on a Galaxy S20, 19 December 2026

An in-place update retained the disposable profile. The installed APK matched the SHA-256 for private build `a52ce10` below. The phone connected to a Heltec V4 on `3c2ec00` first over Wi-Fi, then Bluetooth LE. The Windows peer used a stock 1.86 board over USB. On each direct 915 MHz link, the known peer received a fresh announcement, the phone displayed the expected sender and new synthetic text, and the peer verified the signed reply. Both directions received LXMF acknowledgements.

| Phone link | PC USB sent | Phone RX | Accepted | Filtered | Unclassified | Phone-side board RX increase |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Wi-Fi | 920 B | 920 B | 920 B | 0 B | 0 B | 920 B |
| Bluetooth LE | 920 B | 938 B | 920 B | 18 B | 0 B | 938 B |

The PC sent six DATA payloads of 86, 83, 195, 211, 230 and 115 bytes in each trial. The Bluetooth run had one additional 18-byte payload between the fourth and fifth. It fell below the 19-byte Reticulum header minimum. The board counted the same surplus. This accounts for the difference in this trial. The origin of that frame and the causes of the Alpha 11 differences remain unknown.

The phone sent 659 B by reply acknowledgement in each trial. The PC USB trace agreed. By shutdown the PC had received a further 99 B, matching the full 758 B TX increase on the phone-side board. The legacy Windows peer counter reported 1,516 B. The measurements above use USB frame lengths.

**Interrupted Wi-Fi draft.** The first combined Wi-Fi run stayed marked incomplete. After delivery, the controller encountered duplicate entries for the same temporary network and stopped before removing the link. In a separate five-minute window, an initial setup ended before Messenger started. Setup resumed within the original deadline. Removing the temporary network during composition preserved the recipient and draft on screen. Send disappeared and Stop remained available. The phone-side board's RX and TX counters were unchanged. Messenger warned that it could not confirm radio shutdown. Independent USB queries found both modems already in standby. The hotspot was cleared and forgotten and Nearby Devices permission was restored.

This earlier run covered foreground delivery to a known peer and loss detection while editing. The radios ran their existing firmware throughout. The separate recovery-image trial above covers first contact and interrupted Bluetooth.

## Android Alpha 12, offline verification, 18 December 2026

Private build `a52ce10` has APK SHA-256 `72f28043c920b2c684e2ee6df170e95d7d7642fbdd44f8f1dbea554e8646e05c`. Android lint, development signature continuity, APK source and dependency checks, alignment, and a host startup test of the bundled Python code passed. The build emitted SDK XML version and deprecated API warnings.

**Recovery.** Before this change, a simulated BLE UART that stayed open without answering survived 3,601 simulated seconds online. Both direct adapters now use local DETECT replies. Synthetic Bluetooth tests covered an unresponsive UART, late callbacks, the whole-frame write deadline and the total setup budget. A failed stamp cancellation still allowed shutdown and a separate standby attempt. An active modem was refused before configuration.

**Messaging.** Two fresh local peers using production adapters, simulated modems and reduced stamp costs exchanged signed messages in both directions, including 2,048-byte messages. An injected Wi-Fi socket close disabled sending and announcing. A fresh process reopened the same profile with the same address and received history, issued no automatic DATA write during the check and returned the simulated modem to standby.

**Accounting.** The stock 1.86 source at `9b39b6ce` initializes and reports its byte counters without updating them. Firmware `3c2ec00` increments them in `PacketIO.h`. Use independent USB DATA lengths on the stock end. The Alpha 12 snapshot separates accepted, filtered and unclassified bytes and reports the last 12 lengths. Both simulated adapters counted two extra 18-byte DATA frames as 36 filtered bytes without changing accepted traffic.

The APK's Python adapter processed the six observed PC payload lengths with synthetic contents at 12 different chunk widths. Every width gave 920 bytes. Two extra 18-byte frames and one 36-byte frame both gave 956. Eight 18-byte frames and one 144-byte frame both gave 1,064. These examples show why the Alpha 11 totals alone cannot identify the original source.

## Two-board validation, 18 December 2026

**Private Android Alpha 11.** An in-place update from Alpha 9 to `bcc1846` on a Galaxy S20 retained the disposable profile. The APK read back from the phone matched SHA-256 `19546b3cdbc218f3f91e09a8bbb122f3a7f0cffa69068a6e6fed390a04eda6da`. The earlier picker-only check missed edits made directly to the recipient field. After clearing and replacing the address of an existing draft, the confirmation showed the original and replacement addresses. Cancel preserved the new address and draft. The isolated peer had received no request. Rotation and a return through Inbox preserved the draft, and a second send attempt still required confirmation. The phone displayed one request and one reply after confirmation. The Windows Reticulum peer checked the exact request and received acknowledgement of its reply. The test restored rotation and USB forwarding. It used local TCP over USB.

**Alpha 11 direct radio delivery.** The same S20 APK connected to a Heltec V4 running `3c2ec00` over Bluetooth LE and then Wi-Fi. Each trial used a direct 915 MHz LoRa link to a stock 1.86 board on Windows USB. A known Reticulum peer received a fresh announcement, sent unique synthetic text and verified the signed reply. The S20 showed the expected sender and text. Both senders saw the corresponding LXMF acknowledgement.

| S20 connection | Request and reply | Phone TX / PC USB RX | Phone RX / PC TX | Unexplained RX difference |
| --- | --- | ---: | ---: | ---: |
| Bluetooth LE | Both acknowledged | 659 / 659 B | 1,064 / 920 B | +144 B |
| Wi-Fi | Both acknowledged | 659 / 659 B | 956 / 920 B | +36 B |

Counts are interface payload bytes at the reply acknowledgement. They include protocol traffic. The PC received 758 bytes by shutdown in each run, counted from USB frames because the legacy PC counter doubled that total. The stock board reported zero counters despite delivery. On Wi-Fi, the phone-side board's RX counter increased by exactly 956 bytes. Bluetooth lacked a pre-run board reading. The source of the extra bytes is unknown.

The first Wi-Fi setup stopped before messaging. After a longer configuration wait the exchange passed. Hotspot cleanup required a second attempt. The phone forgot the network and the temporary Nearby Devices grant was removed. Both boards passed independent standby and saved configuration checks. First contact, interrupted links, handset startup recovery, background operation and relayed messaging remain open for this APK.

**Private Studio `1cf8f9c`.** The Last sharing session panel clears an old reading before changing a session. It rejects inconsistent records. Two browser regressions failed before the correction. All 56 focused browser cases and nine firmware fixtures passed afterward. On a Heltec V4 PA with firmware `3c2ec00`, one read-only query timed out as expected. Studio showed Unanswered with no session counters. Reading a populated record on a diagnostics-enabled board remains open.

**Live display.** Using the same Studio page, Chrome and a USB adapter, three distinct frames in each of the Basic and Advanced views matched all 8,192 pixels on each of two boards, one stock 1.86 and one running `3c2ec00`. Six further samples on the latter matched after the diagnostic timeout. Both boards passed standby and EEPROM checks. This compares each preview to the reported framebuffer. Optical brightness, refresh latency and the browser's native chooser were outside the check.

**Private Linux Alpha 10.** The DEB and RPM from `1ae4f3f` each matched across two builds. Both passed 14 state checks, install, two-way signed messaging with two Tk clients, delayed verification, a 2,048-byte reply, profile restart and removal. The previous UI check attempted a second send while the button was disabled after a rejection. The test now verifies the disabled state and draft retention, then waits for a fresh positive connection status. Both tests used disposable Debian 12 and AlmaLinux 9.9 environments under WSL with reduced destination stamp costs. Native Linux desktops and physical Linux radio links remain open.

## Private Messenger candidates, 18 December 2026

These results apply to the named builds. The public Alpha 6 release is unchanged.

**Galaxy S20, Android 13.** Alpha 7 (`da95957`) and Alpha 8 (`b7811bd`) were installed in sequence over the existing disposable profile. Both package readbacks matched the signed builds. A fresh Windows peer verified each synthetic request over USB-forwarded local Reticulum TCP. The S20 displayed the matching replies. Alpha 8 also displayed two arrivals during composition and a fourth arrival while the user was reading earlier messages. The unread jump reached that fourth message without moving the earlier rows on arrival. The full recent address matched, cancelling a recipient change retained the address and draft, and the keyboard left both Inbox and Send reachable in portrait and landscape. Temporary USB forwarding and rotation changes were restored.

**Alpha 9 on the S20.** The installed APK from `9ea3b41` matched SHA-256 `3899d91275baa25b482c6f4f2dfe7bf0ab446a2507724352c5f1ae313042bedb`. The Alpha 8 defect that hid Latest and clipped Resume draft was fixed. Both Back and Inbox restored the reader's position, and Latest reached the newest row. A Windows peer verified one signed request over USB loopback. All four inbound texts appeared, including two during composition and one while reading older messages. Cancelling a change in the recent-sender picker preserved the draft. Manual recipient edits still require separate validation.

**Alpha 9 direct radio delivery.** A known Windows test peer on one Heltec V4 sent synthetic text to the S20 on a second board over LoRa at 915 MHz. We ran once with Bluetooth and once with a private Wi-Fi hotspot between the phone and its board. The S20 displayed each message. The Windows peer verified each signed reply. At acknowledgement the phone recorded 659 bytes sent and 920 bytes received in each trial, matching the peer's inverse counts at that point. Both boards returned to standby. We restored Nearby Devices access and removed the phone's hotspot entry. The first two configuration cleanup checks were inconclusive. The third confirmed the board's original empty configuration with Wi-Fi off. These results cover a known peer and short foreground sessions. First contact over the air, sustained operation and relay dependence remain open.

**Linux.** Both Alpha 9 packages (`7154b64`) rebuilt byte-for-byte twice from the same source. Their engine matches the Alpha 9 APK source. Verified 149 files per format, installed and removed each in disposable Debian 12 and AlmaLinux 9.9 userspaces under WSL. Both passed two-client Tk loopback checks with reduced stamp costs, signed messages in both directions, delayed verification, a 2,048-byte reply and profile restart. Native desktop and over-air qualification remain open.

**Send status.** Tests exercised a failure before submission, an uncertain handoff, a failed refresh after submission and a late receipt. The clients preserve unsent drafts after a rejection and warn before a potential duplicate when submission may have started. The failure cases were exercised in software. Successful loopback delivery does not measure radio range, forwarding or mesh capacity.

## Alpha 6 verification

**Studio.** The packaged 1.0.0-rc.16-dev.5 page passed 62 distance and map UI cases in Chrome. Temporary labels follow the complete peer identity across roster reordering, even with identical shortened names. Labels clear on receiver change, feed failure or map closure. In Chrome on a physical Galaxy S20, two synthetic positions showed the expected 1.11 km separation in both orientations. Assignment, duplicate rejection, clearing, reapplication, expiry and closing the map passed. Automation filled the fields and selected endpoints. The successful touch checks used a dismissed keyboard. The handset's Done key remains unverified.

**USB.** On 18 December 2026 the final ZIP matched all 8,192 pixels of a Heltec V4 PA R2 running 3c2ec00 in each of three samples in Basic and three in Advanced. The two views sampled different idle pages. The check used an adapter to the physical USB port. It checks the logical display buffer. Optical brightness and the native browser chooser are outside this check.

**Linux.** The alpha 6 DEB and RPM each rebuilt byte for byte. Each passed installation, two-way LXMF text with reduced destination stamp work, a 2,048-byte reply, profile restart and removal in disposable Debian 12 and AlmaLinux 9.9 filesystems under WSL. The final RPM also passed a default-cost run. Cold stamp preparation took about 127 and 282 seconds in that run. Each recipient displayed the exact signed text on the first attempt, and the senders separately saw acknowledgements. The Debian default-cost run passed before a caption change. A later reduced-cost Debian run took 52 seconds to observe the reply under load. The cause is unresolved. These tests used isolated TCP loopback and a virtual display. Physical radio links, native RHEL desktops and dependency downloads remain unverified for Linux.

## Studio GPS distance and device screen

On 18 December 2026 two Heltec V4 PA senders running the 1105919 pilot sent reports over a direct 915 MHz link to a third board running 3c2ec00. The boards stayed on USB. A passive Windows receiver passed the received frames to Reticulum and checked the signed positions against the roster and canvas in Chrome. The test kept coordinates in memory. The two senders each recorded 908 transmitted payload bytes in each run.

| Input | Sender 1 mapped | Sender 2 mapped | Times both were current |
| --- | ---: | ---: | ---: |
| Encrypted synthetic reports generated on the PC | 3/4 | 4/4 | 3 |
| Fresh encrypted reports generated on the boards | 4/4 | 4/4 | 3 |

Every report accepted by the receiver reached the map and expired. One synthetic report was missing at the receiver. The byte counters cannot identify where it was lost. Two nearby fixes sometimes shared one marker. The distance was visible while fixes overlapped and cleared after expiry. Both senders stopped on their timers. All three radios returned to standby.

The radio run used the distance integration before the grid label adjustment. On the revised Studio 1.0.0-rc.16-dev.4 page, Chrome on a Galaxy S20 displayed 1.11 km for two synthetic positions about 1,112 m apart in portrait and landscape. The controls cleared the result after updates stopped. The test used touch to open and close the map and automation to choose the endpoints. A first capture lost the result during capture. A repeat kept refreshing the synthetic positions until capture finished, then checked expiry separately.

The revised page matched all 8,192 pixels in each of three logical display samples per view on one 3c2ec00 board. The browser used a serial adapter connected to physical USB. This checks both preview renderers against the returned framebuffer. It does not measure panel brightness, optical output or the native USB chooser.

These short tests do not establish ranging accuracy, sustained delivery, a required relay hop or 64 simultaneous physical senders.

## Physical Android result

**Alpha 4 passed direct two-way messaging on the tested hardware.** The [published APK](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha4) was built from [39df12e](https://github.com/Seaforged/rnode-studio/commit/39df12e2c274c981df15bcd3eadfe74e2741e74d). The installed APK on a Galaxy S20 5G running Android 13 matched SHA-256 `b0b60d06487f69d956a9c07bc9c76d87a9d065c23e2f78491d53b2868b5c7032`. The phone connected to one Heltec V4 RNode at a time. A second physical RNode connected over USB to a Windows test peer. The two radios exchanged Reticulum traffic over LoRa. No firmware changes or GPS reports were involved.

| Check on the published build | Bluetooth LE | Direct Wi-Fi |
| --- | --- | --- |
| Stamp reused after process exit and connection idle for at least 15 seconds | Passed | Passed |
| New phone announcement validated by the PC | 231 bytes | 231 bytes |
| Exact signed short message on the phone and signed reply on the PC | Passed | Passed |
| LXMF acknowledgements for both directions | Passed | Passed |
| Phone TX / independent PC KISS RX at reply acknowledgement | 659 / 659 bytes | 659 / 659 bytes |
| Phone RX / PC KISS TX at reply acknowledgement | 920 / 920 bytes | 920 / 920 bytes |
| Normal Stop and independent standby checks | Passed | Passed |

These are two individual runs with one previously known contact. The application counters describe interface data at the indicated instant. During Bluetooth shutdown the PC observed another 99 bytes after that comparison. The Wi-Fi controller verified cleared storage on its third cleanup attempt. The phone forgot the temporary network, temporary Nearby Devices access was revoked and both radios matched their baseline settings.

The preceding development build [343effe](https://github.com/Seaforged/rnode-studio/commit/343effea4d3e53c4ce1880183176d9d368e4b07f) also exchanged both ways. Its first Bluetooth contact held the unverified sender and content until the sender announced, then displayed the signed message. The first Wi-Fi run required a separate cleanup check. Both runs exposed duplicate RX accounting in the app. The published build counts decoded data separately from Reticulum's accepted-byte counter. A regression test failed before that correction and passed afterward.

Offline preparation uses the standard Reticulum destination settings. The PC took about 15 minutes to prepare and reload its stamp under load. The phone reported a saved stamp within about 65 seconds of starting preparation. These are individual observations. No timing guarantee follows. The earlier alpha 3 failure did not record stamp activity on the phone, so its exact cause remains unresolved.

Open checks include first contact on the final build with a new identity, deliberate interruption and reconnection, TalkBack speech, other phones, physical Linux package interoperability, and extended range. This direct exchange does not demonstrate relay coverage or arbitrary mesh routing.

## Alpha 3 software checks

The [alpha 3 prerelease](https://github.com/Seaforged/rnode-studio/releases/tag/v0.1.0-alpha3) uses commit `6991510`. All eight public downloads matched their local SHA-256 hashes. Studio alpha 2 and the 3c2ec00 firmware review archive are unchanged.

| Area | Verified | Still open |
| --- | --- | --- |
| Messenger | Twenty local unit tests passed. A separate upstream LXMF peer verified delayed first contact, signed direct and opportunistic text, ticketed replies, expiry and restart. Two simulated radio endpoints exchanged text and a 2,048-byte resource and accepted standby requests. | Independent checks on real Android and Linux radios, including disconnection and physical standby. |
| Android | Two host test groups covered BLE callbacks and interface logic. Build, lint, APK signature, development certificate continuity and native library alignment checks passed. A physical phone connected over both BLE and Wi-Fi and returned the modem to standby. | The receiving peer failed to learn a path during both physical tests. See the hardware result below. |
| Linux | Two builds produced identical DEB and RPM files. Installed clients exchanged messages in both directions over loopback using Tk in Debian 12 and AlmaLinux 9.9 user spaces under WSL. Both packages were removed successfully. | Tests used cached dependencies and a shared kernel. Clean dependency installation, native graphical sessions and RHEL remain open. |

## Earlier alpha 3 hardware attempt

On December 17, 2026 the published alpha 3 APK was installed on a Galaxy S20 5G running Android 13. The installed package matched its published SHA-256. A validation message survived rotation in both directions. The phone used an existing Bluetooth bond with the board's Bluetooth enabled, then a separate temporary RNode Wi-Fi network. Each session used a fresh PC peer and a second physical RNode over USB.

| Check | Paired BLE | Direct Wi-Fi |
| --- | --- | --- |
| Radio startup readback, Online and at least 15 seconds idle | Passed | Passed |
| Peer learned a path after the phone requested Announce | No, observed for just over two minutes | No, observed for about 62 seconds |
| Completed TX bytes reported by the phone's board after the run | 0 | 0 |
| Normal Stop and independent USB standby checks | Passed | Passed |
| Signed text and reply over the air | Not reached | Not reached |

Online reports an active interface. Announce requests asynchronous work. Neither confirms a packet left the radio. Alpha 4 adds offline preparation and separate adapter counters to distinguish these stages.

## Simulated first contact

With the Android Python bootstrap on Windows, two fresh profiles returned from Announce before their background stamp workers began. Both simulated interfaces stayed online with zero writes until the four-minute observation ended.

A separate run at the same default settings showed the first adapter write at 139.16 seconds. The other client had learned that path by 140.06 seconds while its own stamp was still pending. Both paths were present at 348.92 seconds. The clients then passed direct text, 2,048-byte resource transfers and receipts in both directions, followed by simulated standby. These are samples from one host under variable load. Only a measurement on the phone can establish how far its request progressed.

## Alpha 2 baseline

| Area | Evidence | Boundary |
| --- | --- | --- |
| Shared client | Twelve local regression tests. A Windows loopback pair exchanged direct LXMF messages and receipts, transferred a long Unicode message and reloaded identity and history. Failed outgoing writes no longer evict a saved row or queue an unsent message. Incoming text and receipts are retried on the next status check after a storage error. | Unsaved data can still be lost if the process terminates during a storage outage. |
| Independent peer | Two runs against a separate upstream LXMF application passed both ways. A ticket-enforcing receiver checked signatures, reply stamps, message IDs, Unicode and a 2,048-byte resource. An unproved transfer stayed queued and became unconfirmed after restart. | Both peers use the same RNS and LXMF versions. See the [interop procedure](tests/interop/README.md). Sideband remains a separate test. |
| Linux | Two isolated distribution environments under WSL used apt on Debian 12 and dnf on AlmaLinux 9.9. Each exercised the installed client, its dependencies, two-way Tk messaging, receipts and package removal. | These are disposable user spaces with a shared kernel. Full graphical logins and a Red Hat Enterprise Linux installation remain unverified. |
| Android | Build, lint, APK signature, native library alignment, simulated BLE callbacks and JVM interface checks. The Python adapters exchanged direct messages across two simulated KISS endpoints, including short reads, eight seconds of Wi-Fi idle, all five radio settings queried after startup and a standby response. | The extracted Python startup test used host native dependencies. An Android runtime, physical Bluetooth, Wi-Fi and RF still need testing. Firmware settings are reported values, not RF measurements. |
| Studio | All 48 files other than the two updated guides match the previously tested preview. The extracted ZIP passed 63 targeted tests including the R2 checker, map I/O, beacon receiver and layout. | Earlier USB display checks on four boards and a native Chrome operator check cover this browser runtime. |
| Firmware | Byte-preserved review archive, included application, source tree and target hashes. Historical USB and display checks on Heltec V4 PA R2. | No fresh installation or radio operation for this release. No R8 qualification or general recovery guarantee. |

### How to read a message receipt

The messaging engine uses RNS 1.6.2 and LXMF 0.9.4. In alpha 1 a ticketed reply could obtain a protocol receipt even though the recipient rejected it. Alpha 2 lets the router apply the receiver's reply ticket before final packing. A separate test confirmed that a protocol proof can still arrive for an unsupported message. The clients therefore label acknowledgements separately from inbox acceptance. Verify the received text at the other endpoint.

Link cleanup now tracks each pending link's 20-second grace window independently. A new link no longer inherits a previous link's deadline. The production clients retain the library stamp defaults. First contact may take minutes. The short TCP, simulated radio, interoperability and desktop tests lower destination stamp work inside their isolated test processes.

One Windows run at the library defaults reached the 720-second test deadline without both paths. A fresh run at the same defaults recorded the first stamp and path after 36.9 seconds and both after 85.8 seconds. It then passed both message directions, receipts, resource transfer, identity and history recovery. The first run did not record individual stamp progress. Its root cause is unresolved. The repeat establishes operation, with no first-contact timing guarantee.

### What the 64-marker check proves

Two local runs displayed 64 distinct synthetic markers in Chrome in 2.03 and 2.22 seconds from the start of delivery. The test prepared signed, encrypted RNS SINGLE packets in advance, waited for the synthetic fix epoch, then dispatched them through the receiver, temporary map files, loopback HTTP server and browser. It also checked rejection of a 65th identity, a duplicate epoch, expiry and cleanup.

An earlier run generated all packets inline on the same busy PC. The receiver held 64 positions after 3.70 seconds, but Chrome did not show all 64 together before expiry. The production five-second freshness rule was unchanged. These results support a software capacity claim only under the tested conditions. The on-air limit remains unknown.

## Alpha 3 first-contact checks

The [desktop test](linux/test_desktop.py) also ran against the exact published DEB and RPM payloads in isolated Debian 12 and AlmaLinux 9.9 user spaces under WSL. It announces only the recipient first. While the sender shows an acknowledgement, the other client must show a verification prompt without listing the sender or the message. A later sender announcement must release exactly one signed multiline message. The test verifies the full 2,048-byte UTF-8 reply independently of the receipt, then restarts the client and compares the address and both stored rows. These hidden Tk windows use temporary profiles, reduced stamp work and loopback only.

To repeat with an installed package in a graphical session, use the current test source and run `python3 -IB linux/test_desktop.py /usr/share/rnode-messenger`. The test also accepts the path to the extracted application directory.

The first-contact regression starts with only the recipient announced. The reference peer sends one direct packet containing a reply ticket and one opportunistic packet. Before the sender announces, the API must reveal only a pending count. After the announcement, both signed texts must appear once. Replies must pass the reference peer's ticket checks. A separate identity tests expiry followed by a late announcement. The test shortens only that hold to three seconds. See the [interoperability procedure](tests/interop/README.md).

On Windows with Python 3.11, a localhost transfer produced delivery receipts while a Reticulum 1.6.2 resource watchdog divided by a zero round-trip time. The isolated test participants now exit on unhandled worker exceptions. When wall-clock precision is coarse on Windows, the test gives the link and resource modules a clock based on elapsed time. This adjustment applies only to the test processes. The upstream issue remains relevant to an unmodified Windows runtime.

## Repeat the isolated checks

Use a clean Python 3.11 environment with RNS 1.6.2, LXMF 0.9.4 and their dependencies. Run from the repository root without Python optimization. These scripts use individual temporary profiles. Do not substitute real identity files.

```sh
python -IB -m unittest discover -s tests -p "test_*.py"
python -IB tests/local_delivery.py --fast-test
python -IB tests/local_delivery.py
python -IB tests/radio_delivery.py
python -IB tests/radio_delivery.py --default-stamps
python -IB tests/interop/check.py
python -IB tests/map_burst.py
```

Omitting `--fast-test` uses standard stamp work on the TCP pair. For simulated radios, use `--default-stamps` to exercise the library defaults with a 720-second preparation deadline and a separate 60-second path deadline. The shorter radio test lowers the destination cost and value to 8 inside the test processes. Both radio modes load the Android Python bootstrap under host Python. They check stamp readiness, local writes, accepted bytes and remote path discovery separately. An adapter write alone provides no evidence of physical transmission. The longer check can time out during first contact.

The map test also needs Playwright and Google Chrome. Run these checks one at a time. The companion guides describe [APK checks](android/README.md), [DEB and RPM checks](linux/README.md) and [R2 source verification](firmware/README.md).

## Next hardware checks

Use temporary contacts and non-sensitive text. Record the build, OS, connection mode, action and observed result. Omit identity material, GPS coordinates, SSIDs, addresses, private messages and raw board backups from public reports.

1. Verify checksums and install on an isolated supported Android device, Debian desktop and RHEL desktop. Confirm launch, large-text navigation, rotated layout and clean exit. Use two different client identities on a controlled Reticulum network before enabling any radio. Record time to each first announcement and path separately.
2. Announce both ways and verify exact addresses. Exchange multiline Unicode, test missing paths, compare received text independently of receipts, interrupt a connection, and check restart and retained history. Repeat against an independent LXMF implementation.
3. With authorized frequencies and suitable antennas, exercise paired BLE and direct Wi-Fi separately. Verify readback, idle behavior, an interrupted session, normal Stop and actual standby. Confirm each radio is released before opening Studio. Check actual transmitted power separately from firmware readback.
4. Compare the connected device's label, firmware digest and both Studio previews with the OLED. Test loss of USB and stale display indication. Test GPS acquisition, lost fix and expiration using a private receiver and opted-in test senders only.
5. Test a configured relay with the direct path physically isolated. Repeat with forwarding disabled. A same-room duplicate cannot independently establish that the relay was necessary. Expand active peer trials as equipment becomes available. A roster containing 64 keys is not a 64-sender delivery test.

**Release decision** — Keep this build in prerelease until native installations, hardware messaging, disconnect handling and compatibility checks have independent results.
