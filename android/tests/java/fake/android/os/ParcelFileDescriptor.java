package android.os;

import java.io.Closeable;
import java.io.FileDescriptor;
import java.io.IOException;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/** JVM test fake: a duplicate of a numbered socket. open counts duplicates not yet closed. */
public class ParcelFileDescriptor implements Closeable {
    private static final Map<FileDescriptor, Integer> numbers = new ConcurrentHashMap<>();
    public static volatile int open;
    private final FileDescriptor copy = new FileDescriptor();

    public static ParcelFileDescriptor fromFd(int fd) throws IOException {
        if (fd < 0) throw new IOException("EBADF");
        ParcelFileDescriptor made = new ParcelFileDescriptor();
        numbers.put(made.copy, fd);
        open++;
        return made;
    }

    /** The socket a duplicate stands for. */
    public static int number(FileDescriptor copy) { return numbers.get(copy); }
    public FileDescriptor getFileDescriptor() { return copy; }
    @Override public void close() { if (numbers.remove(copy) != null) open--; }
}
