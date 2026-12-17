package org.seaforged.rnode.messenger;

import java.util.Locale;

/** Plain-text formatting shared by the editor, inbox and JVM checks. */
final class Ux {
    private Ux() {}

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

    static String stopWarning(boolean radio, boolean standbyConfirmed, String problem) {
        if (!radio || standbyConfirmed) return problem;
        String check = "Radio off not confirmed. Check standby on the board before leaving it.";
        return problem == null ? check : problem + "\n\n" + check;
    }
}
