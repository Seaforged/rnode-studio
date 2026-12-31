package android.os;

public final class SystemClock {
    public static volatile long offset;
    public static long uptimeMillis() { return System.nanoTime() / 1_000_000L; }
    public static long elapsedRealtime() { return System.nanoTime() / 1_000_000L + offset; }
}
