package org.seaforged.rnode.messenger;

/** Plain-text rules of the Messenger screens. */
public final class UxTest {
    public static void main(String[] args) {
        Check check = new Check("Ux");
        check.that(!Ux.stampAvailable("working") && !Ux.stampAvailable("failed") &&
                Ux.stampAvailable("ready") && Ux.stampAvailable("unsaved"), "stamp gating", null);
        check.that(Ux.stampStatus("ready",10,true,0,0,0,false,false).contains("saved"), "offline ready", null);
        check.that(!Ux.stampStatus("unsaved",10,true,0,0,0,false,false).contains("ready"), "failed save", null);
        check.that(Ux.stampStatus("ready",10,false,0,50,0,false,true).contains("No new write"),
                "other local traffic does not establish announcement", null);
        String hex = "0123456789abcdef0123456789abcdef";
        check.that(hex.equals(Ux.address(hex)), "plain address", Ux.address(hex));
        check.that(hex.equals(Ux.address(hex.toUpperCase())), "upper case is accepted", Ux.address(hex.toUpperCase()));
        check.that(hex.equals(Ux.address("<" + hex + ">")), "the <hex> form RNS prints is accepted", Ux.address("<" + hex + ">"));
        check.that(hex.equals(Ux.address("  01234567 89abcdef\n0123456789abcdef ")), "spaces and a line break from a paste", null);
        check.that(hex.equals(Ux.address(" " + hex.substring(0, 16) + "​" + hex.substring(16) + "﻿")),
                "no-break and zero-width spaces from a paste", null);
        for (String bad : new String[]{null, "", hex.substring(1), hex + "0", "<" + hex, hex + ">", "<<" + hex + ">>",
                "0123456789abcdef0123456789abcdeg", "lxmf:" + hex, "<" + hex.substring(2) + ">"}) {
            check.that(Ux.address(bad) == null, "rejects " + (bad == null ? "null" : "'" + bad + "'"), Ux.address(bad));
        }
        String[] states = {"queued", "delivered", "failed", "unconfirmed", "received", "anything"};
        for (String s : states) {
            String label = Ux.delivery(s);
            boolean acknowledged = label.equals("LXMF acknowledged · inbox unconfirmed");
            check.that(acknowledged == s.equals("delivered") && !label.equalsIgnoreCase("delivered"),
                    "protocol proof never claims inbox delivery: " + s, label);
        }
        check.that(!Ux.delivery("queued").equals(Ux.delivery("delivered")), "pending and confirmed differ", Ux.delivery("queued"));
        check.that(Ux.delivery("anything").equals("Status unknown"), "unknown state is not guessed", Ux.delivery("anything"));
        String disk = "Stopped with unsaved history.";
        check.that(Ux.stopWarning(false,false,null) == null, "TCP stop is quiet on success", null);
        check.that(disk.equals(Ux.stopWarning(false,false,disk)), "TCP storage error is shown", null);
        check.that(Ux.stopWarning(true,true,null) == null, "confirmed radio standby", null);
        check.that(disk.equals(Ux.stopWarning(true,true,disk)), "storage error after confirmed standby", null);
        String warning = Ux.stopWarning(true,false,disk);
        check.that(warning.contains(disk) && warning.contains("standby"), "both errors are shown", warning);
        check.that(Ux.address(hex + " ".repeat(226)) == null, "oversized paste rejected intact", null);

        // Engine counts of incoming messages held until the sender is verified. Absent (0) or negative: no note.
        check.that(Ux.verification(0, 0) == null && Ux.verification(-1, -3) == null, "no note without counts", Ux.verification(-1, -3));
        String held = Ux.verification(1, 0), lost = Ux.verification(0, 3), both = Ux.verification(2, 1);
        check.that(held != null && held.startsWith("1 incoming message is hidden"), "one held message", held);
        check.that(lost != null && lost.startsWith("3 unverified messages were discarded") && !lost.contains("hidden"), "discarded count", lost);
        check.that(both != null && both.startsWith("2 incoming messages are hidden") && both.contains("1 unverified message was discarded"),
                "held and discarded together", both);
        for (String note : new String[]{held, lost, both}) {
            check.that(note != null && note.endsWith("Ask new contacts to tap Announce.")
                    && !note.matches("(?is).*\\b(delivered|acknowledged|received|read)\\b.*"), "note claims no delivery and asks for Announce", note);
        }

        // A failed radio start warns about standby only when the radio may have received commands.
        String gate = "This RNode is not paired. Pair it in Android settings, then choose it again.";
        String early = Ux.startFailure(gate, false);
        check.that(early.startsWith(gate) && early.endsWith("No radio settings were sent.") && !early.contains("standby"),
                "failure before the radio was reached has no standby warning", early);
        String late = Ux.startFailure("RNode did not reply. Check the connection and radio state.", true);
        check.that(late.contains("Radio off not confirmed") && late.contains("standby"), "failure after the radio was reached warns", late);
        String engine = "Radio off not confirmed. Check the board before restarting the app.";
        check.that(engine.equals(Ux.startFailure(engine, true)), "engine standby warning is not repeated", Ux.startFailure(engine, true));

        // The Wi-Fi radio address rule of radio_runtime.Wifi.address, checked before the engine is called.
        for (String ip : new String[]{"10.0.0.1", "172.16.0.1", "172.31.255.254", "192.168.0.2", "10.255.255.255"}) {
            check.that(Ux.privateIpv4(ip), "private IPv4 accepted: " + ip, null);
        }
        for (String ip : new String[]{null, "", "172.15.0.1", "172.32.0.1", "192.169.0.1", "203.0.113.5", "010.0.0.1", "10.0.0.256",
                "10.0.0", "10.0.0.1.5", " 10.0.0.1", "10.0.0.1:7633", "rnode.local", "１0.0.0.1", "10.0.0.1\n"}) {
            check.that(!Ux.privateIpv4(ip), "rejected as an RNode Wi-Fi address: " + ip, null);
        }
        check.done();
    }
}
