# Check the 5653 rollback files offline

This check covers one recorded Heltec V4 PA **R2** transition on board **5653** from `419e1f5` to `3c2ec00`. It works without a connected radio. It cannot install software, restore a board, establish its current identity or confirm that it boots. Studio's stock firmware installer does not accept this custom application ZIP.

## Required evidence

Use the original local transaction directory from the attempt that **started a write**, the unmodified 3c2ec00 local review ZIP, and the SHA-256 of that transaction's `receipt.json` from an independent trusted record. A failed read before the transaction started is ineligible.

Keep the backup private. Use ordinary files on trusted local storage under your control. Do not put backup files in Studio's web directory, commit them, or send them with a report. Avoid shared or synced folders and leave the inputs unchanged during this check.

| Input | Check |
|---|---|
| `receipt.json` | Exact bytes match the independently recorded digest. The board, revisions, application hashes, runtime digests, size and partition match the reviewed transition. The receipt contains the silicon binding and EEPROM digest. |
| `begun.json` | Exact copy of the receipt from the start of this transaction. Its presence cannot establish that the write finished. |
| `before.bin` | Complete 16 MiB flash snapshot matches the receipt. The 3,072-byte partition table at offset `0x8000` matches the known R2 build. |
| `rollback.application.bin` | Pinned 1,482,896-byte prior application matches the bytes at offset `0x10000` in the snapshot and carries the expected runtime digest. |
| `RNode-V4-PA-R2-3c2ec00-local-review.zip` | Exact ZIP hash, R2 profile, manifest, source archive digest and 1,483,088-byte application, including its embedded runtime digest. |

**If the trusted receipt digest is missing, stop.** A newly computed hash from the same folder cannot establish which backup belongs to the original transaction. An EEPROM export, a screenshot of a short board name and a previous software release are insufficient.

## Run in PowerShell

From the Studio source directory with Python 3.11, set the paths to the actual local files. Paste the independent receipt hash at the prompt. The example paths are placeholders.

```powershell
$transaction = 'D:\private\started-transaction'
$firmware = 'D:\review\RNode-V4-PA-R2-3c2ec00-local-review.zip'
$receiptHash = Read-Host 'Trusted receipt SHA-256'
python -IB .\r2_recovery.py --transaction-dir $transaction --firmware-zip $firmware --expected-receipt-sha256 $receiptHash
$LASTEXITCODE
```

Exit **0** means the files match. Exit **1** means a file check failed. Exit **2** indicates invalid arguments. The verifier does not print paths, binding values or backup hashes. Preserve the original files after any refusal. Do not edit the record, combine attempts or create a missing marker.

## What remains unknown

Only a separate device procedure can compare the silicon and EEPROM to the receipt, confirm ESP32-S3 with 2 MiB embedded PSRAM and 16 MiB flash, read the live partition table, and compare the running and stored digests. The short name and USB profile alone cannot distinguish R2 from R8.

The reviewed layout has one 2 MiB application slot. Rollback in this workflow covers the prior application and its stored digest. An interrupted write may leave the board unable to boot or report a known digest. File agreement alone cannot establish recoverability. If the device cannot be identified or the image is unknown, preserve the transaction for separate recovery assessment. Do not attempt to load the backup or application through the stock installer.
