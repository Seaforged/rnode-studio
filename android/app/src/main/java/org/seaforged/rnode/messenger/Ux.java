package org.seaforged.rnode.messenger;

import java.util.Locale;

/** Plain-text formatting shared by the editor, inbox and JVM checks. */
final class Ux {
    private Ux() {}

    static final String NEARBY = "Nearby devices permission is off. Choose the RNode again to allow it, or allow it in Android app settings.";

    static String address(String input) {
        if (input == null || input.length() > 256) return null;
        // Accept pasted RNS output and whitespace introduced by line wrapping.
        // Preserve every other character: never silently remove a non-hex digit.
        String value = input.replaceAll("[\\s\\p{Z}\\u200B\\uFEFF]", "");
        if (value.startsWith("<") && value.endsWith(">")) value = value.substring(1, value.length()-1);
        return value.matches("[0-9a-fA-F]{32}") ? value.toLowerCase(Locale.ROOT) : null;
    }

    static String delivery(String state) {
        if ("delivered".equals(state)) return "LXMF acknowledged · inbox unconfirmed";
        if ("received".equals(state)) return "Received";
        if ("queued".equals(state)) return "Queued · awaiting confirmation";
        if ("failed".equals(state)) return "Delivery failed";
        if ("unconfirmed".equals(state)) return "Delivery unconfirmed";
        return "Status unknown";
    }

    /** Counts only: never the address or text of an unverified message. Absent or negative counts mean none. */
    static String verification(long pending, long expired) {
        String note = "";
        if (pending > 0) note = (pending == 1 ? "1 incoming message is hidden until its sender announces and the signature is verified. It is"
                : pending + " incoming messages are hidden until their senders announce and the signatures are verified. They are")
                + " held briefly in memory only. ";
        if (expired > 0) note += (expired == 1 ? "1 unverified message was" : expired + " unverified messages were") + " discarded this session. ";
        return note.isEmpty() ? null : note + "Ask new contacts to tap Announce.";
    }

    static boolean stampAvailable(String state) {
        return "ready".equals(state) || "unsaved".equals(state);
    }

    static String stampStatus(String state, long seconds, boolean offline,
                              long writes, long tx, long rx, boolean pending, boolean unconfirmed) {
        if ("failed".equals(state)) return "Stamp preparation failed. Close Messenger and retry.";
        if (!stampAvailable(state)) return "Preparing stamp · " + seconds + " s";
        if (offline) return "ready".equals(state)
                ? "Stamp ready and saved. Close Messenger, then reopen it to connect your radio."
                : "Could not save the stamp. Check storage and retry before connecting.";
        String label = "ready".equals(state) ? "Stamp ready" : "Stamp ready for this session only";
        label += " · Announce writes " + writes + " · TX " + tx + " B · RX " + rx + " B";
        if (pending) return label + "\nWaiting for a local write…";
        if (unconfirmed) return label + "\nNo new write confirmed. Check the connection before retrying.";
        return label + "\nLocal interface counts only. Ask your contact to confirm receipt.";
    }

    /** A failed radio start. Warn about standby only once the radio may have received commands. */
    static String startFailure(String problem, boolean reachedRadio) {
        if (!reachedRadio) return problem + " No radio settings were sent.";
        if (problem.startsWith("Radio off not confirmed")) return problem;
        return problem + " Radio off not confirmed. Check standby on the board before retrying.";
    }

    /** The radio_runtime.Wifi.address rule: a dotted private IPv4 address without leading zeros. */
    static boolean privateIpv4(String host) {
        if (host == null || !host.matches("((0|[1-9][0-9]{0,2})\\.){3}(0|[1-9][0-9]{0,2})")) return false;
        int[] octet = new int[4];
        String[] part = host.split("\\.");
        for (int i = 0; i < 4; i++) if ((octet[i] = Integer.parseInt(part[i])) > 255) return false;
        return octet[0] == 10 || (octet[0] == 172 && octet[1] >= 16 && octet[1] <= 31) || (octet[0] == 192 && octet[1] == 168);
    }

    static String stopWarning(boolean radio, boolean standbyConfirmed, String problem) {
        if (!radio || standbyConfirmed) return problem;
        String check = "Radio off not confirmed. Check standby on the board before leaving it.";
        return problem == null ? check : problem + "\n\n" + check;
    }
}
