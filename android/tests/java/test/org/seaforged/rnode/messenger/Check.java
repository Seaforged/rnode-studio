package org.seaforged.rnode.messenger;

import java.util.ArrayList;
import java.util.List;

/** Minimal assertion collector: no test library is added to the project. */
final class Check {
    private final List<String> failed = new ArrayList<>();
    private final String suite;
    Check(String suite) { this.suite = suite; }

    void that(boolean ok, String name, Object detail) {
        System.out.println((ok ? "PASS " : "FAIL ") + suite + " " + name + (ok ? "" : "  [" + detail + "]"));
        if (!ok) failed.add(name);
    }

    void done() {
        System.out.println(suite + ": " + failed.size() + " failed" + (failed.isEmpty() ? "" : " " + failed));
        if (!failed.isEmpty()) System.exit(1);
    }
}
