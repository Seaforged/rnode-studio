package com.chaquo.python;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.Function;

/** JVM test fake: one scripted engine. Every call is logged and answered by the test. */
public class Python {
    public abstract static class Platform {}
    public static final List<String> calls = new CopyOnWriteArrayList<>();
    public static volatile Function<String, String> reply = action -> "{\"ok\":true}";
    /** The arguments of the call being answered, for a reply that depends on them as the engine's does. */
    public static volatile Object[] args = {};
    private static final Python INSTANCE = new Python();
    private static volatile boolean started;

    public static boolean isStarted() { return started; }
    public static void start(Platform platform) { started = true; }
    public static Python getInstance() { return INSTANCE; }
    /** Every module the host asked for, so a test can prove that a refused call imported nothing. */
    public static final List<String> imports = new CopyOnWriteArrayList<>();
    public PyObject getModule(String name) {
        imports.add(name);
        return new PyObject(name, null);
    }
}
