package android.app;

import java.util.HashMap;
import java.util.Map;

/** JVM test fake: one manager for every context. An existing channel keeps the user's importance. */
public class NotificationManager {
    public static final int IMPORTANCE_NONE = 0, IMPORTANCE_LOW = 2;
    public static final NotificationManager shared = new NotificationManager();
    public boolean enabled = true;
    public final Map<String, NotificationChannel> channels = new HashMap<>();

    public boolean areNotificationsEnabled() { return enabled; }
    public NotificationChannel getNotificationChannel(String id) { return channels.get(id); }
    public void createNotificationChannel(NotificationChannel channel) { channels.putIfAbsent(channel.id, channel); }
}
