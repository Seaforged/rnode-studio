package android.app;

public class NotificationChannel {
    public final String id;
    public final int importance;
    public boolean badge = true;

    public NotificationChannel(String id, CharSequence name, int importance) {
        this.id = id;
        this.importance = importance;
    }

    public void setShowBadge(boolean show) { badge = show; }
    public int getImportance() { return importance; }
}
