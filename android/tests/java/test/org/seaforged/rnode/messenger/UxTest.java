package org.seaforged.rnode.messenger;

/** Plain-text rules of the Messenger screens. */
public final class UxTest {
    public static void main(String[] args) {
        Check check = new Check("Ux");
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
        check.done();
    }
}
