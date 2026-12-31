package org.seaforged.rnode.messenger;

/**
 * Wording both builds share, and the few lines that differ between them. The delivery labels are the
 * table in docs/direct-preview/WORDING.md. Changing one is a cross-client change. Text checks only.
 */
public final class WordingTest {
    public static void main(String[] args) {
        Check check = new Check("WordingTest");
        String[][] labels = {
                {"queued", "Queued · awaiting confirmation"},
                {"delivered", "LXMF acknowledged · inbox unconfirmed"},
                {"received", "Received"},
                {"failed", "Delivery failed"},
                {"unconfirmed", "Delivery unconfirmed"},
                {"unknown", "Status unknown"},
        };
        for (String[] label : labels) {
            check.that(label[1].equals(Ux.delivery(label[0])), "stored state " + label[0] + " reads " + label[1],
                    Ux.delivery(label[0]));
        }
        check.that("Status unknown".equals(Ux.delivery(null)) && "Status unknown".equals(Ux.delivery("sent"))
                        && "Status unknown".equals(Ux.delivery("Delivered")),
                "a missing or unlisted state never reads as delivered", Ux.delivery("sent"));

        check.that(Ux.DRAFT_LIFETIME.contains("held in memory only") && Ux.DRAFT_LIFETIME.contains("lost if Messenger closes")
                        && Ux.DRAFT_LIFETIME.contains("Stop can store one draft") && Ux.DRAFT_LIFETIME.contains("if you choose"),
                "the editor states how long unsent text lasts and that keeping it is a choice", Ux.DRAFT_LIFETIME);

        String tcp = Ux.setupChecklist(MessengerHost.TCP), wifi = Ux.setupChecklist(MessengerHost.WIFI),
                ble = Ux.setupChecklist(MessengerHost.BLE);
        String kept = "remembers only your display name and the TCP server address and port. It never remembers "
                + "the board, the frequency, the authorization tick or a Wi-Fi approval.";
        check.that(tcp.contains(kept) && wifi.contains(kept) && ble.contains(kept),
                "every checklist says what is remembered and what is typed again", tcp);
        check.that(tcp.contains("3. Tap Connect") && !tcp.contains("Start radio") && !tcp.contains("frequency in Hz")
                        && !tcp.contains("5.") && !tcp.contains("Prepare offline"),
                "the TCP checklist has four steps and no radio fields", tcp);
        check.that(tcp.contains("After a first announce, Local stamp pending can show for several minutes."),
                "the TCP checklist says the first announce can wait on a stamp", tcp);
        String first = "First time on this phone: enter a display name, choose this radio option and tap Prepare offline. "
                + "Keep Messenger open until Stamp ready and saved, which can take several minutes. Then tap "
                + "Close Messenger and reopen it. No radio is needed for that.\n\n1. Attach the antenna.";
        check.that(wifi.startsWith(first) && ble.startsWith(first),
                "both radio checklists begin with preparing the stamp offline", ble);
        String ready = "6. Wait for Online. Announce stays off until the stamp is ready. Then tap Announce";
        check.that(wifi.contains(ready) && ble.contains(ready),
                "both radio checklists say Announce waits for the stamp", ble);
        check.that(wifi.contains("Join the board’s Wi-Fi network") && wifi.contains("local IPv4 address")
                        && wifi.contains("The dialog shows this phone’s Wi-Fi address, not a network name. Approve it "
                            + "only while the phone is joined to the board’s network.")
                        && wifi.contains("tap Start radio") && wifi.contains("6. Wait for Online."),
                "the Wi-Fi checklist joins, addresses and approves the board network", wifi);
        check.that(ble.contains("Pair the board in Android settings") && ble.contains("choose your paired board")
                        && !ble.contains("Approve") && !ble.contains("IPv4") && ble.contains("tap Start radio"),
                "the Bluetooth checklist pairs and selects, with no network step", ble);
        check.that(wifi.contains("1. Attach the antenna.") && ble.contains("1. Attach the antenna.")
                        && wifi.contains("authorization box") && ble.contains("authorization box"),
                "both radio checklists start at the antenna and require the authorization tick", ble);

        String retry = new MessengerHost().wifiRetrySummary(true, 3);
        check.that(BuildConfig.DIRECT ? retry.equals("\nWi-Fi retry attempts 3")
                        : retry.contains("Wi-Fi blocks 0 · wake retry used") && retry.endsWith(" · retry attempts 3"),
                "radio details include only the retry features of this build", retry);
        String steps = Ux.reconnectSteps(true);
        if (BuildConfig.DIRECT) {
            check.that(Ux.BUILD_NOTE.startsWith("Direct preview.") && !steps.contains("mailbox")
                            && !Ux.RETRY_SCOPE.contains("Background"), "Direct wording has no mailbox or background line", steps);
        } else {
            check.that(Ux.BUILD_NOTE.startsWith("RNode Messenger.")
                            && Ux.BUILD_NOTE.contains("Direct messages and a manual mailbox.")
                            && Ux.BUILD_NOTE.contains("does not guarantee delivery while Android is idle")
                            && steps.contains("To retrieve mail, tap Check mailbox and verify the addresses.")
                            && steps.endsWith("No automatic fetch or resend. Pending messages may not arrive.")
                            && Ux.RETRY_SCOPE.equals("Retries last up to 2 minutes while Messenger is open. "
                                + "Background retries require separate permission in the inbox."),
                    "Full-feature wording names direct and mailbox actions and keeps the idle warning", steps + Ux.RETRY_SCOPE);
        }
        check.done();
    }
}
