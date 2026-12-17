package android.os;

/** JVM test fake. SDK_INT is not final so a test can choose the API level before BlePort runs. */
public final class Build {
    public static final class VERSION { public static int SDK_INT = 34; }
}
