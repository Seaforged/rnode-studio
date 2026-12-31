package android.app;

/** JVM test fake. The path is only passed to the scripted engine. Tests that write set their own folder. */
public class Application extends android.content.Context {
    public static java.io.File noBackup = new java.io.File("no-backup");
    public java.io.File getNoBackupFilesDir() { return noBackup; }
}
