package android.content;

/** JVM test fake: an explicit component, or the launcher entry PackageManager returns. */
public class Intent {
    public String component;
    public Intent() {}
    public Intent(Context context, Class<?> kind) { component = kind.getSimpleName(); }
}
