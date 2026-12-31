package android.app;

/** JVM test fake: the fields a Builder sets. */
public class Notification {
    public static final String CATEGORY_SERVICE = "service";
    public String channel, category;
    public CharSequence title, text;
    public int icon;
    public boolean ongoing;
    public PendingIntent contentIntent;

    public static class Builder {
        private final Notification built = new Notification();
        public Builder(android.content.Context context, String channel) { built.channel = channel; }
        public Builder setSmallIcon(int icon) { built.icon = icon; return this; }
        public Builder setContentTitle(CharSequence title) { built.title = title; return this; }
        public Builder setContentText(CharSequence text) { built.text = text; return this; }
        public Builder setCategory(String category) { built.category = category; return this; }
        public Builder setOngoing(boolean ongoing) { built.ongoing = ongoing; return this; }
        public Builder setContentIntent(PendingIntent intent) { built.contentIntent = intent; return this; }
        public Notification build() { return built; }
    }
}
