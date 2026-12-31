# Board quick start · Direct preview

One page for whoever prepares the two radios, one for the [phone](QUICKSTART-PHONE.md) and one for the [Linux desktop](QUICKSTART-LINUX.md). Nothing here writes firmware. Do not flash a board to make a pair match. Button and display steps are for a Heltec V4 on RNode firmware 1.86. If yours behaves differently, stop and ask whoever supplied it.

## Choose which board goes where

1. **The phone's board** must report itself as a Heltec V4 on firmware 1.86 with its radio off, or Messenger refuses it. The Linux client does not check the model or firmware. If only one board is on 1.86, it goes with the phone.
2. Mark each board with its role. Record the model and firmware each one reports, not what a label says.

## Standby or on

Look at the **LORA** icon and the text panel on the board.

| Board | **LORA** icon | Text panel |
|---|---|---|
| Standby | Plain word | Turns through **TRX READY** and **VERSION**, on some boards also **DEVICE CHECKS PASSED** |
| Radio on | Waves above and below the word | **TRANSCEIVER ONLINE**, or signal readings |

**DEVICE CHECKS PASSED** cannot verify firmware authenticity. A dark display proves nothing. One short press wakes it. **Do not press the button while the display is lit,** except to pair in step 6. A short press switches Bluetooth on or off and saves that, and a longer one can put the board to sleep.

## Prepare each board

3. Attach the LoRa antenna before power. Never start a radio without it.
4. Close every other client of the board: Studio, Sideband, other phones and computers.
5. Check for standby.
6. **Phone over Bluetooth.** With the display lit, hold the button for 6 to 9 seconds and release. The board shows **PAIRING** and a six-digit code for about 35 seconds. Pair it in Android's Bluetooth settings. Pair one board at a time. Its name is `RNode` and four characters, such as `RNode AB12`, and the display shows the same four. In Messenger, **Choose paired RNode** lists it with an address ending, such as `C3:D4`. Give the phone user both.
7. **Phone over Wi-Fi.** Set up the board's network in Studio over USB, then disconnect Studio. Tell the phone user the network name and the board's private IPv4 address. Messenger uses TCP port 7633. That link is not encrypted, so use only the board's own network or one you trust.
8. **Desktop.** Connect by USB and follow the [Linux USB procedure](../../linux/README.md#direct-set-up-one-rnode-on-usb).

## Give both people the same settings

9. Frequency in Hz, bandwidth, spreading factor and coding rate must be identical. If one differs, neither radio hears the other and nothing says why.

| Setting | Both clients accept |
|---|---|
| Frequency | 863000000–870000000 or 902000000–928000000 Hz, and only where you are authorized to transmit |
| Bandwidth | 125000, 250000 or 500000 Hz |
| Spreading factor | 7–12 |
| Coding rate | 5–8, meaning 4/5 to 4/8 |
| Power | 13 or 14 dBm. Each radio has its own |

10. A started radio can transmit by itself, before anyone sends a message.

## After every session

11. The client stops first. Then check for standby on both boards. Do this after a lost link, a failed start or a forced close too.
12. If a board stays on with no client connected, power it off, wait, power it on and check again. Write down that you had to.

Record the role, model, firmware, connection, radio settings and standby before and after. Leave serial numbers, names and addresses out of anything you share.
