package android.os;

/** Test double. Advance elapsed time without waiting for real suspend. */
public final class PowerManager {
    public static final int PARTIAL_WAKE_LOCK = 1;
    public boolean deny, idle, lightIdle, exempt;
    public boolean isDeviceIdleMode() { return idle; }
    public boolean isDeviceLightIdleMode() {
        if (Build.VERSION.SDK_INT < 33) throw new AssertionError("light idle queried before Android 13");
        return lightIdle;
    }
    public boolean isIgnoringBatteryOptimizations(String name) { return exempt; }
    public WakeLock last;
    public int acquisitions;

    public WakeLock newWakeLock(int flags, String tag) {
        if (flags != PARTIAL_WAKE_LOCK || !tag.equals("RNodeMessenger:RadioSession"))
            throw new AssertionError("expected a CPU-only session lock");
        return last = new WakeLock();
    }

    public final class WakeLock {
        public long deadline, timeout;
        private boolean counted = true;
        public void setReferenceCounted(boolean on) { counted = on; }
        public void acquire(long ms) {
            if (counted || ms <= 0 || isHeld()) throw new AssertionError("invalid acquisition");
            if (deny) throw new SecurityException();
            acquisitions++;
            timeout = ms;
            deadline = SystemClock.elapsedRealtime() + ms;
        }
        public boolean isHeld() { return SystemClock.elapsedRealtime() < deadline; }
        public void release() { deadline = 0; }
    }
}
