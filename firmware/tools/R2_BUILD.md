# Offline reproduction of the Heltec V4 PA R2 application

This recipe covers the **3c2ec00** combined GNSS, battery sharing, fixed relay and board identity build. It uses the existing 1.86 firmware version string. Identify this specific release by the digests below. The R8 is outside the target. The stock Makefile recipe and the original GNSS-only example produce different configurations.

## Inputs

Use Windows x64 with Python 3.11 and a preinstalled, trusted copy of the pinned build environment. Use short, separate local paths containing letters, digits, underscores, dashes and dots. The working directory must be new. The recipe does not install packages, fetch indexes, open a board or invoke an upload.

The build reads source from a local Git archive of `3c2ec00b6a6d7c0d265f4761c26c75c5981aa3ca`. Changes in your checkout are excluded. Alternatively supply either the original `RNode_Firmware-source.zip` or the matching local review ZIP via `--source`. This also works without a Git checkout. If Git produces a different archive representation, use the original source ZIP. The ZIP SHA-256 and Git archive comment must both match.

The tool bundle and GCC tree are separate inputs. Keep the complete snapshots when moving the build to another host. The firmware review ZIP omits third-party build tools. The script uses hashes in [r2-3c2ec00.lock.json](r2-3c2ec00.lock.json) for the following layout.

| Directory relative to `--tools` | Contents of the reference snapshot |
|---|---|
| `tools` | `arduino-cli.exe` 1.6.0, commit 50a0e80da |
| `esptool/esptool` | `esptool.exe` 4.5.1 |
| `data` | Arduino package and library indexes and their .sig files, plus package_esp32_index.json |
| `data/packages/builtin/tools` | ctags 5.8-arduino12, dfu-discovery 0.1.2, mdns-discovery 1.1.0, serial-discovery 1.5.2, serial-monitor 0.15.0 |
| `user/hardware/esp32/esp32` | Arduino ESP32 core 2.0.17, including the SDK |
| `user/libraries` | Adafruit BusIO 1.17.4, GFX Library 2.0.1, SSD1306 2.5.18 and Crypto 0.4.0 |
| `user/libraries` | The snapshot additionally contains Adafruit NeoPixel 1.16.0, seesaw Library 1.8.0, SH110X 2.1.15, ST7735 and ST7789 Library 1.12.0, SD 1.3.0 and XPowersLib 0.3.3 |

Point `--compiler` at the PlatformIO `toolchain-xtensa-esp32s3` 8.4.0+2021r2-patch5 package root containing `bin/xtensa-esp32s3-elf-g++.exe`, including the package metadata. The CLI selects the core's SD library on the reference host. The lock checks the whole user, data/packages and compiler trees, including files outside the final link. A fresh install with the same version strings can differ. Tree hashes cover sorted pairs of relative path and file SHA-256, serialized as compact ASCII JSON. The bundle is local and its provenance must be assessed separately.

## Relocating the legacy toolchain

Keep the complete SDK under the new bundle. A junction to the old machine can silently keep a dependency on it. Copy the ESP32 core as a real directory at `user/hardware/esp32/esp32` and preserve the hidden package metadata. The build verifies the bytes in the resulting trees.

The original GCC writes lowercase Windows include paths into ELF debug data. The application contains the ELF digest, so changing that prefix can change the application digest with identical source and libraries. This legacy recipe pins the normalized reference path by SHA-256. Building at the original compiler root requires no extra setting. When GCC moves, supply the **original** compiler root as a private string via `--legacy-compiler-root`. Obtain it from the owner of the original successful build. That value is used only as the replacement prefix for C and C++ compilation. GCC and the libraries run from the actual staged locations. A missing or incorrect reference is rejected before compilation.

On the reference PC, recover the original argument from the private successful build record. Keep the result private and provide it separately to an authorized verifier. The old directory does not have to exist on the verifier's PC.

~~~powershell
$Recorded = Get-Content -Raw -LiteralPath 'C:\r2\original\command.json' | ConvertFrom-Json
$Flag = 'tools.xtensa-esp32s3-elf-gcc.path='
$MatchesFound = @($Recorded | Where-Object { $_.StartsWith($Flag) })
if ($MatchesFound.Count -ne 1) { throw 'Expected one compiler root' }
$OriginalGcc = $MatchesFound[0].Substring($Flag.Length)
~~~

Use a short local path on the verifier's PC. Set `$OriginalGcc` there to the private value supplied by the owner. The new prefix mapping applies only to the pinned legacy target. A future neutral prefix would require its own independently verified output hashes.

## Run from the firmware repository or extracted kit

```powershell
python -IB tests/test_r2_build.py -v
python -IB tests/test_r2_compiler_prefix.py -v
python -IB tools/build_r2.py --tools C:\r2\bundle --compiler C:\r2\gcc --work C:\r2\run1 --source C:\r2\RNode_Firmware-source.zip --legacy-compiler-root $OriginalGcc
```

The script gives Arduino CLI a fresh copy of the pinned indexes and built-in tools, a private cache and temporary directory, and a single compile job. No shared CLI configuration is edited. Keep the environment offline. The script does not sandbox third-party executables. Its generated `command.json` records the ESP32-S3 CDC profile, no_ota layout, 2 MiB application limit and the four required defines. Compiler prefix maps normalize paths in the build and bundle directories.

## Check the result

Require exit code 0, `matched: true` in `verification.json`, and a file named `RNode-V4-PA-R2-3c2ec00.application.bin` at the root of the new work directory. The verifier checks the S3 header, the hash appended to the image, the embedded ELF hash and the partition table hash, then compares against the locked artifact. Intermediate output in `out` belongs to the build process. A failed or mismatched run must stay out of release packaging.

| Quantity | Expected |
|---|---|
| Application file | 1,483,088 bytes |
| Application SHA-256 | `159378ff2fef8f238998d1870192de7312f6ea9fd580d822eb44ebe5bdc54051` |
| Embedded digest over the application excluding its final 32 bytes | `6765bf1c0db19865dcabeba7f580043f4e8632e20f11e48180ae637d7833aced` |
| ELF SHA-256 | `796f50b17b734b1dd3846878dd6627a0ff1aabf91514544e821f069b520189b9` |
| Partition table SHA-256 | `6a88d59601a83a16a19a08114b59d338324b8dec267d8b43e5d61ad56ec92102` |

The output is an application only. Local build logs, command lines and ELF files can contain host paths. Keep them separate from the release archive. Successful reproduction verifies file identity for this build. Board identification, backup, rollback, hardware tests and distribution review remain separate.
