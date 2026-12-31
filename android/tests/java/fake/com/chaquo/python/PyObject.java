package com.chaquo.python;

/** JVM test fake: a module, or the JSON text an engine call returned. */
public class PyObject {
    private final String module, text;
    PyObject(String module, String text) { this.module = module; this.text = text; }

    public PyObject callAttr(String name, Object... args) {
        if (name.equals("engine")) return new PyObject("messenger", null);
        Python.calls.add(module + "." + name + (name.equals("send") ? " " + args[0] + " " + args[1] : ""));
        Python.args = args;
        // As the radio engine does, report the newest answered heartbeat on the clock that counts sleep.
        return new PyObject(module, Python.reply.apply(name).replace("\"@now\"",
                String.valueOf(android.os.SystemClock.elapsedRealtime())));
    }

    @Override public String toString() { return text; }
}
