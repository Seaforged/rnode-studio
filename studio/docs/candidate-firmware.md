# Qualify a private firmware candidate

For a **private** Heltec V4 PA R2 build made by `firmware/tools/build_candidate.py`. It explains what the receipt proves, the order of the bench work and when to stop.

**This page does not install anything, and neither does Studio.** No tool in this repository installs an arbitrary candidate. The bench operator, Codex, alone opens the port, takes the backup and writes, and only after the owner approves one exact image. Everyone else can use this page to check the evidence.

The [R2 service drill](r2-service.md) covers only `1105919` to `3c2ec00`. The [offline recovery check](r2-recovery.md) covers only one recorded `419e1f5` to `3c2ec00` transaction. Neither accepts a candidate or the private recovery image. Do not edit their pins to make them fit.

## Which image has which evidence

| Image | Running digest starts | Evidence | Status |
|---|---|---|---|
| Stock 1.86 | `f312de7d` | Used as the peer in recorded bench runs | Has no Studio GPS or relay |
| `3c2ec00` review build | `6765bf1c` | Public review ZIP and recorded bench runs | Public test build |
| Private recovery image, file `cfa96172` | `0f676a5c` | Recorded S20 Bluetooth and Wi-Fi exchanges | Private. The rollback target when it is the image installed before the write |
| Candidate from `6a0a1814ebc6` | `3d37a5cd` | Build and host tests only | **On hold. Do not install.** Stopping Bluetooth during authentication can be overwritten |
| Candidate from `06ed8e1089a2`, file `a3aa32db` | `9ee98534` | Recorded S20 Bluetooth and Wi-Fi exchanges on one board | Private. **Not approved for release.** Studio names it as a candidate |
| Any later candidate | `<image.runtime>` | None on hardware until the checks below pass | Unqualified |

Results from one image never carry over to another, even though all of them report version 1.86.

The repository's records include one application swap and rollback on a responsive board, without naming the image. They do not show a restore of the private recovery image, a full backup written back to a board, or a rescue after an interrupted write. Treat those as untested.

## Read the receipt

The builder writes `candidate-receipt.json` beside the exported application. Copy these values from the final receipt. Do not retype them from a message or from this page.

| Field | Record | What it is |
|---|---|---|
| `commit`, `sketch_tree` | `<commit>`, `<sketch_tree>` | The committed source that was built. Uncommitted edits are never included |
| `lock_sha256` | `<lock_sha256>` | The lock file naming the pinned tools and compiler |
| `image.sha256`, `image.length` | `<image.sha256>`, `<image.length>` | The whole application file |
| `image.runtime` | `<image.runtime>` | Digest of the file without its last 32 bytes. **This is what the board reports**, so it differs from `image.sha256` |
| `image.elf_sha256` | `<image.elf_sha256>` | The linked program the application came from |
| `image.partition_sha256` | `6a88d59601a83a16a19a08114b59d338324b8dec267d8b43e5d61ad56ec92102` | The required R2 `no_ota` layout |
| `export` | `<export>` | The application's file name |
| `status`, `approved`, `hardware_tested` | `unqualified candidate`, `false`, `false` | Always these values. The builder cannot approve or test anything |

In PowerShell, check a receipt against its file and source. These commands only read files.

~~~powershell
$work = Read-Host 'Candidate build directory'
$repo = Read-Host 'Repository root'
$r = Get-Content -Raw -LiteralPath (Join-Path $work 'candidate-receipt.json') | ConvertFrom-Json
$app = Get-Item -LiteralPath (Join-Path $work $r.export)
$lock = Join-Path $repo 'firmware/tools/r2-3c2ec00.lock.json'
$app.Length -eq $r.image.length
(Get-FileHash -LiteralPath $app.FullName -Algorithm SHA256).Hash -eq $r.image.sha256
(Get-FileHash -LiteralPath $lock -Algorithm SHA256).Hash -eq $r.lock_sha256
(git -C $repo rev-parse "$($r.commit):firmware/RNode_Firmware") -eq $r.sketch_tree
~~~

Stop unless all four lines say `True`. That shows the files agree with each other. The receipt is unsigned, so it does not show who built the image, that anyone approved it or that it works.

## Before a write

The bench operator records each result. A missing answer is a stop, not a pass.

1. **Identify the board.** Confirm the model is a V4 PA **R2** with 2 MB PSRAM, not an R8. Connect one board. In Studio use **Advanced → Overview → Identify firmware & board** and record the full USB serial, port and running image. It must say **Stored and running digests match**. Copy the running digest into the record. The four-character name and the port number are not enough.
2. **Close the apps.** Stop Messenger, the mailbox operator, GPS sharing and any relay. Disconnect USB **in Studio** and close other serial programs.
3. **Confirm standby** on the board after the apps have closed. A closed app does not prove that the radio is off.
4. **Verify the source and build.** Use a clean build from the final merged commit. Run the receipt check above. If an earlier build of the same `sketch_tree` exists, every `image` value must match it.
5. **Take a new private backup.** Read all 16 MiB from this board and verify the readback. Bind it to the board's serial, silicon and EEPROM. An older backup or a 200-byte EEPROM export does not count.
6. **Prepare the rollback.** Extract the installed application from that backup. Its running digest must match the one read in step 1. Keep its digests separate from the backup folder.
7. **Check the write range.** The live partition table must have the digest above. The write starts at `0x10000` and stays inside the 2 MiB application slot. Install and rollback must cover the same flash sectors, including any leftover end of the longer image. If those sectors hold anything else, stop.
8. **Get approval.** The owner approves in writing one `image.sha256`, one board, one backup and its rollback image. A new build, another board or a new backup needs a new approval. A receipt, a matching checksum, a passing test or this page is not approval.

**There is one application slot.** An interrupted write can leave the board unable to start. Keep power and the cable steady.

The write replaces the application only. It must not touch the bootloader, partition table or saved settings, except for the **stored target digest**. The firmware keeps the radio off while that digest differs from the running image, so it has to be updated after the write and put back after a rollback.

## After a write

Check in this order, and stop at the first failure.

1. **Identity.** The same USB serial and EEPROM are present. The running and stored digests both equal `<image.runtime>`. Choose **Identify firmware & board**. Compare all 64 digits of both values with the receipt, using **Copy running digest** and **Copy stored digest**. The first 12 digits are not enough, and a match between the two does not mean the build is approved. For the candidate with file `a3aa32db`, Studio shows **Private V4 PA R2 candidate · Not approved for release** and the four-character name. For any later candidate it shows **Unrecognized build** and no name until that digest is added. That is expected. If you compare the raw `CMD_HASHES` frames in **EEPROM & Console** instead, read `DB DC` as `C0` and `DB DD` as `DB`.
2. **USB.** Studio reconnects and reads the settings. They match the values recorded before the write, and the radio is in standby.
3. **Bluetooth.** The bonded phone reconnects without pairing again. An unpaired device that connects but does not authenticate must not interrupt USB. Turning Bluetooth off while a phone is connecting must leave it off.
4. **LoRa.** Run the same-room check below.

## Same-room check

Use two radios, a private contact and harmless text. This is the minimum for a first pass.

1. Send one signed message each way. The received text and sender must match exactly, and each message must appear once.
2. Close the recipient's Messenger. Leave one message in the private mailbox, then reopen Messenger and use **Check mailbox**. It must arrive once. Check again without asking for removal, and confirm there is still one saved copy. Follow `android/MAILBOX-RECIPIENT.md` in the repository.
3. Stop both ends and confirm standby on **both** boards.

A receipt or a **Transferred** result does not replace reading the message on the recipient's screen.

## Later field checks

| Check | Passes only when |
|---|---|
| GPS sharing | The sender's owner agrees and the board has a fresh fix with UTC. Follow the [field checklist](../gps_share.md#field-checklist). No fix is recorded as no fix |
| Relay | A **third** radio forwards while the two ends are shown not to hear each other. Two radios cannot prove a hop |
| Native Linux | Deferred |
| 64 live radios | Theoretical. 64 is a software roster limit |

## Stop and roll back

**Before the write**, any mismatch means stop. Nothing has changed, so leave the board alone.

**After the write starts**, do not retry the install. Keep the whole private folder and choose by what the board can still do:

| | Application-only restore | Emergency full-backup recovery |
|---|---|---|
| Use when | The board answers, its identity matches and the slot holds a known image | The application cannot be restored, or data outside its slot is damaged |
| Writes | The previous application and its stored target digest | All 16 MiB |
| Bluetooth bonds, settings and identity | Left in place | Returned to the moment of the backup. Later changes are lost and a phone may need pairing again |
| Approval | Included in the approval for the write | **A separate decision each time** |
| Allowed on | The same board | The same board only. On another board it would copy the identity |

After either one, repeat the identity, USB, Bluetooth and standby checks against the **previous** image. If the board cannot be identified or does not respond, stop and preserve everything.

## What is still open

The bench operator must settle these before asking for approval. This page does not supply a workaround.

- **The write and rollback procedure.** The service helper refuses any application other than `1105919` and `3c2ec00`.
- **The stored target digest.** The helper also refuses to set it for a candidate or for the private recovery image.
- **The R2 check on the current image.** The helper checks PSRAM in the loader, but refuses this image before it gets there. USB identity alone cannot tell R2 from R8.
- **Any later image.** Its receipt, and whether Studio should recognize its digest.

## Keep private, or share

- **Private:** the backup, rollback files, serials, addresses, keys, locations, profiles, build logs and approval record. Do not put them in Studio's folder, a report or a repository.
- **Private test artifact:** the candidate application and its receipt. Passing these checks on one board does not make them a release.
- **Public release:** a separate decision with its own package, checks and publisher evidence. Nothing here signs or publishes a build.
- **Licenses:** the firmware is a modified RNode Firmware under GPL version 3 or later. The candidate export is only the application. Anyone who passes it on must also keep the notices and provide the matching source and build information. See `firmware/README.md` and `THIRD_PARTY.md` in the repository.
