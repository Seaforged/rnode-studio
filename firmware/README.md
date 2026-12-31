# Heltec V4 PA R2 firmware

**Independent Seaforged test build, 16 December 2026.** This application extends [Mark Qvist's RNode Firmware 1.86](https://github.com/markqvist/RNode_Firmware) at upstream revision `9b39b6ce5962007fafefc22034082f354eff3374`. The Seaforged changes add L76K GNSS, opt-in battery position reports, a configured relay, a short board label and USB controls. The radio protocol still reports 1.86. Use the image digest to distinguish builds.

## Before using the image

The only target is the **Heltec WiFi LoRa 32 V4 PA ESP32-S3 R2** with 2 MiB PSRAM. Exclude the R8. USB identity and flash size alone cannot establish the PSRAM variant. The downloadable application assumes the matching `no_ota` partition table, a 2 MiB application slot at `0x10000`, and an already provisioned device. It contains no bootloader, partition table or per-board data for initial provisioning.

An interrupted write can leave this single-slot device unable to boot. Verify the board, partition layout, trusted image, private per-device backup and independent rollback path before attempting an update. Do not flash the inherited console image or run the upstream stock installer as an R2 update. Selecting the ZIP for Studio's offline check does not authorize or perform an installation.

Location reports require explicit enrollment and a receiver. The relay forwards one configured route in one direction. Over native USB, Studio gives it its own transport ID, one destination hash, an optional next transport ID, a session of 60 to 3,600 s and a budget of 1 to 120 transmissions. It forwards only Reticulum data packets without context that are addressed through that transport ID to that destination, and it cannot authenticate their sender. The [fixed relay contract](docs/fixed-relay-contract.md) lists what the source implements, the host evidence and the missing isolated-hop observation. The [relay and receive contract](docs/relay-contract.md) has the byte tables and the receive interrupt rule. General mesh discovery, isolated-route coverage and 64 simultaneous active peers remain unverified. The source's historical examples and review status describe earlier stages. Hardware results on other firmware builds do not qualify this image.

## Locate and check the source

Use the original release asset `RNode-V4-PA-R2-3c2ec00-local-review.zip`. Its historical name and internal status are retained because Studio checks the original bytes. The application ZIP includes the exact Git source archive, GPL license, manifest and checksums.

| Item | Identifier |
| --- | --- |
| Review archive SHA-256 | `4307793a4e25a874e1c5284e599b0b899ac246ff47b44cb268a3bf14262f014d` |
| Firmware source revision | `3c2ec00b6a6d7c0d265f4761c26c75c5981aa3ca` |
| Inner source ZIP SHA-256 | `4c89e9c3adb7970205a46566b49d2edc6dc9a5dccc8e345db1dfae709923a297` |
| Application size | 1,483,088 bytes |
| Application file SHA-256 | `159378ff2fef8f238998d1870192de7312f6ea9fd580d822eb44ebe5bdc54051` |
| Running digest, excluding final 32 bytes | `6765bf1c0db19865dcabeba7f580043f4e8632e20f11e48180ae637d7833aced` |
| Original partition table SHA-256 | `6a88d59601a83a16a19a08114b59d338324b8dec267d8b43e5d61ad56ec92102` |

Run from this `firmware` directory with Python 3.11 and the downloaded asset path.

```sh
python -IB tools/verify_r2_source.py /path/to/RNode-V4-PA-R2-3c2ec00-local-review.zip
```

[RNode_Firmware](RNode_Firmware/) is no longer the `3c2ec00` source. It holds 116 files unchanged from the 130-file source archive and 13 changed since, listed in the verifier, plus a new interrupt test. The changes carry the private recovery build's BLE and TCP host-loss handling, [BGD1 diagnostics and SX126x transmit wait](docs/beacon-diagnostics.md), and the receive interrupt rule in the [relay and receive contract](docs/relay-contract.md). A Bluetooth link becomes the host only after it authenticates on a link that is still open, not when it connects, so a nearby unpaired device cannot interrupt a USB or TCP host. Turning Bluetooth off wins over an authentication, failure or disconnect still in progress. The one omission, `Release/console_image.bin`, is a separate prebuilt upstream console filesystem. The application build does not consume it. The exact original file remains in the inner `RNode_Firmware-source.zip` alongside its console sources. Use that archive for a complete historical checkout. The verifier checks the original archive, including the omitted asset, then requires the 116 files to match it and the 13 listed files to differ. It does not authenticate an untrusted copy of this repository or the content of the changed files.

## Build the application

The public build uses the checked-in sketch directly and needs no private path. Configure [Arduino CLI](https://docs.arduino.cc/arduino-cli/commands-reference/arduino-cli_compile/) with the [Espressif ESP32 core 2.0.17](https://github.com/espressif/arduino-esp32/releases/tag/2.0.17). The reference build used Arduino CLI 1.6.0, Xtensa ESP32-S3 GCC 8.4.0 esp-2021r2-patch5 and esptool 4.5.1. Install Adafruit BusIO 1.17.4, Adafruit GFX Library 2.0.1, Adafruit SSD1306 2.5.18 and Crypto 0.4.0. The reference selected the ESP32 core's SD library. [R2_BUILD.md](tools/R2_BUILD.md) lists the full reference environment, including other installed libraries.

From `firmware`, keep the sketch directory named `RNode_Firmware`. Use a separate output directory. The GNSS-only example in the snapshot omits two flags needed by this combined build.

```sh
arduino-cli compile --clean --jobs 1 --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc --build-path ../out/r2 --build-property build.partitions=no_ota --build-property upload.maximum_size=2097152 --build-property "compiler.cpp.extra_flags=-DBOARD_MODEL=0x3F -DSTUDIO_GNSS_HELTEC_V4_R2=1 -DSTUDIO_BATTERY_GPS=1 -DSTUDIO_RELAY=1" RNode_Firmware
```

The expected application path is `../out/r2/RNode_Firmware.ino.bin`. It builds the checked-in sketch, not the `3c2ec00` release. Reproduce that release with the reference build below. This compile-only command is derived from the reference profile. An independent build from a clean installation has yet to be verified. Paths and compiler contents can change the embedded ELF digest and thus the entire image hash. Studio's pinned review checker will reject a different archive. Treat a new build as a new unqualified artifact.

## Locked candidate build

[build_candidate.py](tools/build_candidate.py) builds the sketch of one named commit with the reference build's pinned tool bundle, compiler, board options, flags, path maps and image checks. It archives `RNode_Firmware` from that commit, never the working tree. Like the reference build, it runs on Windows with simple absolute paths and stops before compiling unless every pinned tool input matches the lock. It never uploads or installs anything.

```sh
python -IB tools/build_candidate.py --commit FULL_40_CHARACTER_COMMIT_ID --tools C:/path/to/tool-bundle --compiler C:/path/to/xtensa-esp32s3-gcc --work C:/path/to/new-build-dir
```

The new work directory receives `candidate-receipt.json` and `RNode-V4-PA-R2-candidate-<first 12 commit characters>.application.bin`. The receipt records the commit, sketch tree, lock digest, application, running, ELF and partition digests, and flash and static RAM use. It always says `"status": "unqualified candidate"` and `"approved": false`. A receipt is not an approval, a release or a hardware result. `build_r2.py` is unchanged and still reproduces only the `3c2ec00` release. `python -IB tests/test_build_candidate.py` checks the entry offline and needs Git.

## Candidate kit

Never hand over a bare application file. [package_candidate.py](tools/package_candidate.py) packs one finished candidate build for offline review. It reads only the work directory's receipt, exported application and the application, ELF and partition files in `out`. It requires them to agree with each other, with the lock and with the sketch of the named commit, and refuses any difference. It never builds, downloads, uploads, installs or opens a port.

```sh
python -IB tools/package_candidate.py --build C:/path/to/candidate-build-dir --commit FULL_40_CHARACTER_COMMIT_ID --tools C:/path/to/tool-bundle --compiler C:/path/to/xtensa-esp32s3-gcc --out C:/path/to/kit-dir
```

[kit/inventory.json](tools/kit/inventory.json) is the reviewed component inventory. It names the sketch tree, sketch files and lock it was reviewed for, and the packager refuses any other. Before packaging another sketch or lock, check what its image links and review the inventory again. The inventory also lists:

- the folders of the locked tool bundle that are compiled into the image, with their digests and upstream identities;
- the notice files in [kit/notices](tools/kit/notices), unchanged copies of upstream license files and of the upstream source files and headers whose own notices apply, at the commits it names, checked by SHA-256 and Git blob ID;
- the SHA-256 of [kit/OBJECTS.tsv](tools/kit/OBJECTS.tsv), which gives every archive member the linker map selected, and every ESP-IDF header whose code reached the image, with its source file, Git blob ID and the notices that cover it. The packager refuses a table that names a file the kit lacks;
- each build and relink input as carried, external, withheld or unavailable, with its identity and any open release decision. Only a carried input may name kit paths, and they must be in the kit. Naming an external input does not supply it;
- the notice gaps that remain.

The result is `RNode-V4-PA-R2-candidate-<commit>-<application>-kit.zip` and its `.sha256`. The same inputs give the same bytes. The ZIP holds:

- the application and its unchanged receipt;
- the commit's `firmware` directory, root `LICENSE` and candidate guide;
- `third_party/`: the unchanged source of the Arduino ESP32 core parts and Arduino libraries compiled into the image;
- `notices/`: the license and source notice files the inventory lists;
- `READ-FIRST.md`, `NOTICES.md`, `OBJECTS.tsv`, `MANIFEST.json` and `SHA256SUMS.txt`.

It leaves out the ELF, build log, bootloader, partition table, precompiled ESP-IDF and binary-only libraries, toolchain and private files. A rebuild still needs a Git checkout and the locked tools. The receipt keeps `"approved": false` and `"hardware_tested": false`. While `NOTICES.md` lists a gap, the kit is incomplete. A kit without gaps would still not be a legal review, publisher authentication or approval to release. `python -IB tests/test_package_candidate.py` checks the entry offline and needs Git.

## Reference build and tests

[The build tool](tools/build_r2.py), [lock](tools/r2-3c2ec00.lock.json), [guide](tools/R2_BUILD.md) and two recipe tests come from the later build-tools revision `f69b54c6f8090aa086ced9e7a7fee9fbba2fc13f`. They are separate from the firmware revision. The locked verifier requires the original tool snapshots and an exact historical Windows compiler prefix, which are outside this distribution. Use `--source` with the original download or inner ZIP if those inputs are available. This repository does not carry the old Git history. The relocation test checks compatibility on the original host. Cross-host byte-for-byte reproduction remains open.

The following checks use synthetic inputs and require no radio. The compiler-prefix tests are Windows-specific.

```sh
python -IB tests/test_r2_build.py
python -IB tests/test_r2_compiler_prefix.py
```

## Licensing

The modified RNode firmware remains under the [GNU GPL v3 or later](RNode_Firmware/LICENSE) as specified in [the sketch](RNode_Firmware/RNode_Firmware.ino). Copyright © 2024 Mark Qvist and respective contributors. Preserve the [upstream component notices](RNode_Firmware/README.md#license--use), including the MIT SX1276 driver attribution to Sandeep Mistry and Mark Qvist. Other bundled components retain their own notices. The root MIT grant for original application code does not relicense the firmware. When redistributing the firmware, retain the modification notice and supply the matching source and build information under the applicable terms.
