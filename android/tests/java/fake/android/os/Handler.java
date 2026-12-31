package android.os;

import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;

/** JVM test fake: posted work waits until the test, acting as the main thread, runs it. */
public class Handler {
    public static final BlockingQueue<Runnable> posted = new LinkedBlockingQueue<>();
    public static final BlockingQueue<Runnable> delayed = new LinkedBlockingQueue<>();
    public Handler(Looper looper) {}
    public final boolean post(Runnable work) { return posted.add(work); }
    public final boolean postDelayed(Runnable work, long delayMillis) {
        if (delayMillis <= 0) throw new AssertionError("nonpositive retry interval");
        return delayed.add(work);
    }
    public final void removeCallbacks(Runnable work) {
        delayed.removeIf(callback -> callback == work);
        posted.removeIf(callback -> callback == work);
    }
}
