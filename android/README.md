# RNode Messenger for Android

This foreground client uses the [shared Python engine](../messenger/messenger.py) to send direct LXMF text and receive verified direct and opportunistic text over Reticulum. It supports one profile and one connection at a time. It does not run a background receiver, enable Reticulum transport forwarding or share GPS positions.

## Prepare a radio address before first use

The Android alpha 4 source adds **Prepare offline** for Bluetooth LE and direct RNode Wi-Fi. Alpha 3 lacks this option. Preparation uses the pinned Reticulum stamp settings. It can take several minutes and consume battery.

1. Enter your display name, select either RNode mode and tap **Prepare offline**. You can do this before pairing a radio or joining its Wi-Fi network. Messenger opens its private profile without connecting to an interface.
2. Keep Messenger in the foreground. The timer shows elapsed time. Closing early stops this attempt. When **Stamp ready and saved** appears, tap **Close Messenger** and reopen the app. The two radio modes share this saved stamp. The TCP mode uses separate Reticulum storage.
3. Follow the connection steps below. You can also skip offline preparation. In that case the first radio connection prepares the stamp while online. **Announce** becomes available when preparation finishes. You still have to choose and confirm an announcement to share your display name.

**Announce writes** counts complete local writes of ordinary announcements of this address. **TX** and **RX** count Reticulum data bytes at the app interface, including protocol traffic. Modem control commands and Wi-Fi keepalives are excluded. These counters reset with the connection. Only the remote peer can confirm it received and verified a message.

## Connect

1. Enter a display name of up to 48 UTF-8 bytes. Choose one connection below.
2. For either direct radio option, use one idle Heltec V4 on 1.86. Leave the LoRa antenna connected and disconnect Studio, Sideband and other clients. Enter a frequency you are authorized to use. Check bandwidth, spreading factor, coding rate and transmit power against the remote peer. Check the authorization box and tap **Start radio**. The radio may transmit automatic Reticulum traffic once started.
3. Exchange **Copy ID** values through a trusted channel. Each address is a 32-character hexadecimal LXMF delivery destination. **Announce** shares your address and display name with reachable peers. Have both people announce, then tap **New message**. Until the other app has your announce, it may hide or discard your message. If a path is requested, ask the other person to announce and try again. Tap a message to reply. The inbox counts incoming messages hidden until their sender announces and is verified, and unverified messages discarded this session. It never shows their address or text.
4. Keep Messenger open to receive. **Online** describes the interface. A queued message is still awaiting confirmation. **LXMF acknowledged · inbox unconfirmed** means the peer acknowledged the protocol transfer. The message may still be absent from their inbox. Ask for a reply if you need confirmation that they saw it.
5. Use **Stop** before leaving or changing modes. This exits the app so Reticulum can start a fresh session next time. Direct radio shutdown requests standby. Check the board after a lost link, interrupted startup, forced exit or standby warning. Closing the app from Android's task list can interrupt shutdown. A setup or Bluetooth problem stays on screen until you change the field or choice it names. A start that fails before the radio is reached says **No radio settings were sent**.

| Connection | Setup |
| --- | --- |
| Reticulum TCP server | Enter a trusted Reticulum TCP server's hostname or IP and listening port. This may be a transport node with its own radio. Use **Connect**. |
| RNode over Wi-Fi | Join the RNode network in Android settings first. Provide the radio's private IPv4 address. The app opens a raw KISS socket on TCP port 7633. Use a trusted LAN because local radio control is unencrypted. |
| Paired RNode over Bluetooth LE | Pair the board in Android settings first. Choose **Choose paired RNode**, allow Nearby devices when requested and select the correct paired RNode by name and address suffix. The app uses the Nordic UART service. It does not scan for nearby devices, handle pairing codes or request location access. |

Direct radio settings accept 863–870 or 902–928 MHz, 125/250/500 kHz bandwidth, SF 7–12, CR 4/5 through 4/8 and requested power 13 or 14 dBm. These are software input bounds. Actual RF output needs measurement. Verify your local authorization, channel limits, bandwidth, antenna gain and duty-cycle requirements before transmitting.

## Storage and privacy

The app stores one identity, network state and up to 200 recent messages in its private profile. The display name and Reticulum server settings are remembered. History is readable to anyone with access to app data. Uninstalling or clearing storage removes the local identity. Keep this in mind when switching from a test APK to one signed with another key. Android backup and device transfer are disabled in the application configuration. Drafts are held in memory only.

A message can be up to 2,048 UTF-8 bytes. Messenger sends direct LXMF text. It accepts signed direct and opportunistic text. Unknown senders must announce before their messages can be verified. Pending envelopes expire after 15 minutes or on exit. The queue holds up to eight per source and 32 overall. Verify contacts independently. You can paste a plain address or the `<hex>` form shown by Reticulum, including spaces and line breaks. There is no propagation-node inbox, attachment support or guaranteed delivery while the app is suspended. The identity is reused across connection modes, so announcing on different networks can link your activity.

If the inbox loses a radio connection, use **Stop**, check standby on the board and reopen Messenger to reconnect. A stop warning can also indicate unsaved history. Check free storage before starting another session.

## Build and inspect

Use JDK 21, Gradle 8.11.1, Android SDK Platform 35 with Build Tools 35.0.0, and Python 3.13. Set `JAVA_HOME` and `ANDROID_HOME` for your environment. Keep the sibling `messenger/` folder in place. Run from `android/` with Python 3.13 on PATH. Pass `-PbuildPython=/absolute/path/to/python3.13` to Gradle if needed.

```sh
gradle --no-daemon :app:assembleAlpha :app:lintAlpha
python check_apk.py
apksigner verify --verbose --print-certs app/build/outputs/apk/alpha/app-alpha.apk
zipalign -c -P 16 4 app/build/outputs/apk/alpha/app-alpha.apk
aapt2 dump badging app/build/outputs/apk/alpha/app-alpha.apk
```

The final three commands use Android SDK Build Tools. The non-debuggable alpha variant uses a local development signing key. Keep keys outside source control. A production distribution needs a persistent release signing identity. This build targets Android API 35 with API 26 minimum and bundles arm64-v8a and x86_64. The Gradle build downloads the [Chaquopy runtime](https://chaquo.com/chaquopy/doc/current/android.html) and dependencies listed in [app/build.gradle](app/build.gradle).

The offline checker compares bundled Python sources and notices with this checkout, checks package versions and examines native library alignment including embedded Python wheels. These checks cannot establish on-device compatibility. Validate both direct modes on hardware, including permission refusal, disconnect, bidirectional delivery and confirmed standby before relying on them.

## Host tests

Run `python -IB tests/test_android.py` with a JDK on PATH and the Python environment containing `rns==1.6.2` and `lxmf==0.9.4`. The tests compile the production Bluetooth bridge and text helpers against fake Android classes outside the app source set. A separate process exercises Android-specific imports, the Python main-thread requirement, signal-handler registration and shutdown with an empty interface list and a temporary profile. No phone, radio or ADB is used.

Keep interpreter startup and all engine calls on the same single-thread executor. [Chaquopy assigns the Python main thread to the thread that starts Python](https://chaquo.com/chaquopy/doc/current/cross.html#multi-threading), and [Python requires that thread for signal registration](https://docs.python.org/3.13/library/signal.html#signal.signal). The bridge limits writes to the smaller of the negotiated payload and [Android’s 512-byte GATT attribute limit](https://android.googlesource.com/platform/packages/modules/Bluetooth/+/refs/heads/main/framework/java/android/bluetooth/BluetoothGatt.java).

The original app code uses the [MIT license](../LICENSE). [Third-party notices](app/src/main/assets/THIRD_PARTY.txt) include the separate Reticulum and LXMF license terms. Read them before redistributing any bundled APK.
