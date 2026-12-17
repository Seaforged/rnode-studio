# Heltec V4 PA R2 service drill

This is an engineering tool for Windows and one upgrade path. It uses the native USB port. The browser checks a local ZIP and never gives this tool permission to write. Run each stage separately. Keep the console output private.

| Requirement | Accepted value |
|---|---|
| Board | Heltec WiFi LoRa 32 V4 PA R2 with L76K, ESP32-S3, 2 MB embedded PSRAM and 16 MB flash |
| Installed application | Battery GPS pilot 1105919, stored and running digest equal |
| Upgrade | Application 3c2ec00 with battery GPS, fixed relay and board name |
| Local firmware ZIP SHA-256 | 4307793a4e25a874e1c5284e599b0b899ac246ff47b44cb268a3bf14262f014d |
| Layout | Reviewed single-slot partition table, application at 0x10000 |
| Host | Python 3.11, pyserial 3.5 and esptool 5.4.0 installed in the same interpreter |

**An interrupted write can leave this board unable to start.** There is no second application slot. The tool cannot recover a torn application, unknown digest, unresponsive USB interface or broken partition table. Arrange manual service before starting if interruption is a concern. Do not use on stock 1.86, R8, another build, an active relay or a radio in service. The 1.86 version string and the USB board type alone are insufficient.

## Prepare

1. Verify the actual board model, attach the antenna, maintain stable power and leave the cable connected throughout. End any sharing or relay session and use a board already in standby with Wi-Fi off and cleared. Do not clear saved settings just to pass this check.
2. In Studio, use **Overview → Identify firmware & board**. Record the eight hexadecimal serial digits and USB port. The four-character Bluetooth name is a separate value. In **Flash**, open the R2 section and choose the original firmware ZIP. Do not use the stock flashing controls. Disconnect USB **in Studio** and close all serial tools.
3. Work from the extracted Studio directory in PowerShell. Set the variables below to your own values. Use a private, access-restricted local folder outside Studio, other web roots and sync folders. The parent must already exist and the transaction folder must be new. The helper rejects links in the directory path. Do not share the backup, receipt, pin or markers. The full image may include identities and saved settings.

~~~powershell
$port = Read-Host 'Windows port such as COM8'
$number = (Read-Host 'Eight hexadecimal EEPROM serial digits without separators').ToUpperInvariant()
$fw = Read-Host 'Full path to the original 3c2ec00 firmware ZIP'
$folder = Read-Host 'Full path to a new private transaction folder'
$board = @('--port', $port, '--serial', $number)
$files = @('--transaction-dir', $folder, '--firmware-zip', $fw)
python -IB r2_service.py inspect @board
~~~

Stop on a nonzero exit, missing output or any result other than ok=true. Inspection checks matching digests and standby over USB. It does not enter the loader. For preparation, confirm the revision begins with 1105919.

~~~powershell
python -IB r2_service.py prepare @board @files
~~~

Preparation resets the device into the loader, checks the chip, capacity and partition table, reads all 16 MiB and compares the loader checksum. It checks the exact original application and embedded runtime digest, saves the private backup and application, then checks the board after reboot. It does not write an application. The host reads back the saved files. Keep the printed receipt_sha256 independently in a private record. If preparation fails, leave its folder intact. Never derive a replacement pin from the files being checked.

## Install once

Keep the same board and port. Confirm you have the separate pin and stable power. The tool checks the complete backup and both application images, compares the live serial, silicon and EEPROM, and reads the application directly from the same loader handle used for the write. A begun marker prevents repeating installation from this folder. Do not stop the process during a reset.

~~~powershell
$pin = Read-Host 'Independent receipt SHA-256 from prepare'
$proof = @('--expected-receipt-sha256', $pin)
python -IB r2_service.py install @board @files @proof --confirm "$($number):1105919:3c2ec00"
~~~

The helper writes the application, checks every application byte and the partition table, and updates the stored target digest only when the observed pair matches the transition. It verifies reconnect, EEPROM, both digests, standby, cleared session state, screen response length, GPS message progress and the new board-name response. This does not establish a satellite fix, a physical OLED image, radio delivery or range. No coordinates are printed. Verify the display and compare the name in Studio separately.

## Restore the application

Use the same folder, original review ZIP, serial and independent pin. Close Studio's USB connection first. After restarting PowerShell, re-enter the variables above without repeating preparation or installation.

~~~powershell
python -IB r2_service.py restore @board @files @proof --confirm "$($number):restore:1105919"
python -IB r2_service.py inspect @board
~~~

Restore requires a matching begun marker. It accepts only the two reviewed applications and stored digests, checks the actual slot before writing and completes only the remaining steps. A completed restore can be verified again without rewriting. Both directions cover the same 363 flash sectors. The helper requires erased bytes after the original image through the end of that region and checks all those bytes again on rollback. If unrelated data occupies that area, stop. Other flash contents such as internal logs may differ from the snapshot. The helper never writes a full dump, repartitions or erases the entire device.

## If anything fails

- An ordinary install error or Ctrl+C after the begun marker triggers one recovery attempt. A failed install returns a failure even when rollback succeeds. Process termination or power loss can prevent automatic recovery.
- If the board still responds with a known image, use the restore command above. It checks transaction files and binding again. Do not start a new install or edit transaction markers.
- If recovery is unverified, the exact application cannot be read back, or the board does not boot, stop. Preserve the full private folder and independent receipt pin for manual board-specific recovery. Reconnecting another device on the same port is not a recovery procedure.
- The older [5653 receipt verifier](r2-recovery.md) uses different metadata and a different source image. It cannot validate this transaction.
