package org.seaforged.rnode.messenger;

import android.Manifest;
import android.app.Application;
import android.bluetooth.BluetoothDevice;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Network;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Own one Python interpreter across Activity recreation. The worker owns api and port. */
public final class MessengerHost extends Application {
    interface Listener { void changed(String action); }
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private PyObject api;
    // Confined to the single worker. A tap may be queued behind a status
    // query whose main-thread callback has not yet repainted the controls.
    private JSONObject lastPoll;
    private long lastPollAt;
    // A local link check older than this says nothing about now. It is the engine's missed-heartbeat limit.
    static final long CHECK_MS = 6000;
    static final String UNCHECKED = "Waiting for a current connection check.";
    // Main thread. When the status on screen last proved its link, on the clock that counts sleep.
    private long checkedAt;
    private BlePort port;
    private BluetoothDevice reconnectDevice;
    Listener listener;
    JSONObject state;
    boolean busy, polling, composing, restartRequired;
    volatile boolean stopping, foreground;
    // Main thread changes this when the user leaves, not on rotation. A quick return cannot revive an old startup.
    private volatile long setupEpoch;

    void pauseSetup() {
        foreground = false;
        setupEpoch++;
    }
    // Main thread. Asking for the service grants no right to restart a radio.
    boolean keepRunning;
    private volatile boolean reconnectChosen;
    // The Wi-Fi connection approved on screen for this session. Main thread writes, the worker reads.
    private volatile Network wifi;
    private SessionService promoted;
    // Main thread, armed only while paused. It reads Android's notification settings, never the engine.
    private Runnable watch;
    // Each explicit opt-in gets a new token. A delayed tick from an old grant cannot poll.
    private volatile Runnable backgroundRetry;
    // Only a confirmed opt-in can start this clock. A replacement network,
    // permission withdrawal or a new service invalidates the old token.
    private long grantSerial;
    private volatile long wakeToken;
    private volatile long awayWakeExpires, wakeExpires;
    private volatile WifiAccess access;
    private int priorBlocks;
    private boolean priorIdle;
    // Session diagnostics only, on main. Device idle and CPU suspend differ, especially on USB.
    // Reuse the service's existing access check. No new timer, grant, or network operation.
    private long nextIdleSample;
    private boolean sampledIdle, sawLightIdle, sawDeepIdle;
    private void sampleWifiIdle() {
        if (mode != WIFI || sawDeepIdle) return;
        long now = android.os.SystemClock.elapsedRealtime();
        if (now < nextIdleSample) return;
        nextIdleSample = now + 15_000;
        try {
            PowerManager power = getSystemService(PowerManager.class);
            if (power == null) return;
            if (power.isDeviceIdleMode()) sawDeepIdle = true;
            else if (Build.VERSION.SDK_INT >= 33 && power.isDeviceLightIdleMode()) sawLightIdle = true;
            sampledIdle = true;
        } catch (RuntimeException unavailable) {
            // Missing power evidence must never stop the service or change retry eligibility.
        }
    }
    boolean wifiIdleObserved() {
        WifiAccess current = access;
        return priorIdle || (current != null && current.idleObserved());
    }

    String wifiIdleSummary() {
        if (sawDeepIdle) return "Deep Doze observed";
        if (wifiIdleObserved()) return "Idle restriction detected";
        if (sawLightIdle) {
            // A light sample can precede an entire unobserved deep-idle period.
            boolean gap = sleepWarning() || (state != null && state.optLong("link_gap_ms") >= CHECK_MS);
            return gap ? "Light idle observed. Idle during gaps is unknown." : "Light idle observed";
        }
        // A suspended app cannot sample the OS restriction while it sleeps.
        if (sleepWarning()) return "Idle status unknown during sleep";
        if (state != null && (!recent(checkedAt) || state.optLong("link_gap_ms") >= CHECK_MS)) {
            return "Idle unknown during unchecked intervals";
        }
        return sampledIdle ? "No idle detected in sampled checks" : "Idle not sampled";
    }
    int wifiBlocks() { return priorBlocks + (access == null ? 0 : access.blocks()); }
    String wifiRetrySummary(boolean wakeAttempt, long attempts) {
        // Direct has no background grant or idle monitor. Foreground retries still apply.
        if (BuildConfig.DIRECT) return "\nWi-Fi retry attempts " + attempts;
        return "\nWi-Fi blocks " + wifiBlocks() + " · wake retry " + (wakeAttempt ? "used" : "unused")
                + "\n" + wifiIdleSummary() + " · retry attempts " + attempts;
    }
    private boolean checkAfterAccess;
    private static final String WIFI_PAUSED = "Android paused access to this Wi-Fi connection.";
    /** A refusal that passes with the next status. Nothing was checked or approved, so the same approval can be tapped again. */
    static final String WIFI_WAIT = "Wait for a connection update and try again.";

    public long wifiWakeGrant() {
        long grant = wakeToken;
        return !stopping && backgroundRetry != null && android.os.SystemClock.elapsedRealtime() < wakeExpires
                && grant == wakeToken ? grant : 0;
    }

    // A brief idle maintenance window must not spend the one delayed try
    // after the initial allowance. Only a return to Messenger can use it then.
    public boolean deferWifiWake(long grant) {
        return grant > 0 && grant == wifiWakeGrant() && !foreground
                && android.os.SystemClock.elapsedRealtime() >= awayWakeExpires;
    }

    private boolean wakeAllowed(long grant) {
        return grant > 0 && grant == wifiWakeGrant()
                && (foreground || android.os.SystemClock.elapsedRealtime() < awayWakeExpires);
    }

    public boolean canWakeWifi(long grant) {
        return wakeAllowed(grant) && reconnectAllowed(true) && wakeAllowed(grant);
    }

    public boolean wifiBlocked() {
        WifiAccess current = access;
        if (current == null) return false;
        if (current.blocked()) return true;
        boolean idle = !foreground && backgroundRetry != null && current.idleRestricted(this);
        return idle || current.blocked();  // A callback can arrive during the power query.
    }

    private void stopWifiWatch() {
        wakeToken = 0;
        checkAfterAccess = false;
        if (access != null) {
            priorBlocks += access.blocks();
            priorIdle |= access.idleObserved();
            access.stop();
        }
        access = null;
    }

    private void watchWifi() {
        if (mode != WIFI || wifi == null || backgroundRetry == null) return;
        access = new WifiAccess(this, wifi, main, () -> {
            if (backgroundRetry == null || stopping || !checkAccess()) return;
            // Do not queue parallel polls or let a delayed callback restart a service.
            if (busy || polling) checkAfterAccess = true;
            else poll();
        });
    }

    String draft = "", recipient = "";
    final Ux.DraftRecipient draftRecipient = new Ux.DraftRecipient();
    // Preserve the first visible message and its offset across rotation and the editor.
    final Ux.Incoming incoming = new Ux.Incoming();
    String anchor;
    int anchorTop;
    String error, statusError, stopWarning;
    // Main thread. True while the state on screen is the newest status reply, accepted whole. A reply that
    // failed, or said ok without being this session's snapshot, leaves an older state there. Draft recovery waits.
    boolean statusComplete;
    // Main thread only. Dialogs bind to the epoch, never to the rejected address. Recovery
    // advances it too so an old confirmation cannot become current again after A -> B -> A.
    long identityConflictEpoch;
    private String conflictingAddress;
    static final String INCOMPLETE = "Messenger received an incomplete connection status and keeps checking. "
            + "If this stays, tap Stop and reopen Messenger.",
            IDENTITY = "The engine reported a different identity for this session. Tap Stop and reopen Messenger.";
    // Only the notice produced by this lookup may be replaced by a later poll.
    private String pathPeer, pathNotice;
    private boolean lastPathKnown;  // The last observation in this lookup, independent of the displayed text.
    private String pathCardId;  // A refused retry can still get a receipt for the earlier attempt.
    private long pathStarted;
    // Why background retries ended without a tap. Shown until they are granted again or the service ends.
    String retryNote;
    private long observedSleepMs;
    long tcpAnnounceAt = -1;
    // A setup or Bluetooth problem and the field or control it names. Kept here to survive rotation.
    String setupIssue, setupKey;
    static final int TCP=0, WIFI=1, BLE=2;
    int mode;
    BluetoothDevice paired;
    String pairedLabel;
    final java.util.Map<String, String> input = new java.util.HashMap<>();

    // A local snapshot never becomes a live session or changes the unread count.
    org.json.JSONArray saved;
    boolean readingSaved;
    String savedProblem;

    private boolean atSetup() {
        return state == null && saved == null && !busy && !stopping && !restartRequired;
    }

    private String closureNotice;

    boolean hasClosureNotice() {
        return closureNotice != null && error != null && error.endsWith(closureNotice);
    }

    /** Android restored the screen of a session, but this process has none: the earlier one ended without Stop. */
    void closedEarly(boolean radio, boolean draft, boolean sent, boolean starting, boolean stopped, boolean storage) {
        if (!atSetup() || error != null) return;
        // The storage result can arrive after Android saved the screen.
        storage |= riskMark().exists();
        closure = new boolean[]{radio, draft, sent, starting, stopped, storage};
        error = closureNotice = Ux.closedEarly(radio, draft, sent, starting, stopped, storage);
        markRisk();
    }

    /** A new task has no saved screen. Only the mark says that an earlier session's history is in doubt. */
    void restoreRisk() {
        if (!atSetup() || error != null || closure != null || !riskMark().exists()) return;
        closure = new boolean[]{false, false, false, false, false, true};
        error = closureNotice = Ux.EARLIER_NOTICE;
        markRisk();
    }

    // An empty file, never a message or address. Android can drop a task together with its saved state.
    private File riskMark() { return new File(getNoBackupFilesDir(), "history-at-risk"); }

    private boolean earlierRisk() { return closure != null && closure[5]; }

    private boolean marked;

    private void markRisk() {
        boolean risk = historyRisk || earlierRisk();
        if (risk == marked) return;
        try {
            if (risk) riskMark().createNewFile();
            else riskMark().delete();
            marked = risk;
        } catch (IOException | SecurityException full) {
            // Tried again with the next result. The saved screen still carries the warning.
        }
    }

    /** The user closed Messenger after reading what it had to say. */
    void closed() { riskMark().delete(); }

    /** Saved messages can lack rows the ended session showed. Kept with the notice that says so. */
    boolean savedIncomplete() { return closure != null && closure[5]; }

    // Main thread. What is still unread while there is no session: a restored notice, a radio start without a
    // safe result, or the warning of a finished Stop. A start that fails puts back what stood before it. In a new
    // session only the storage flag still counts: nothing there can save the earlier session's messages.
    private boolean[] closure, earlier;

    // Main thread. This session's own storage failure, until a whole status or a clean Stop ends it. Another
    // failure in between proves nothing was saved.
    private boolean historyRisk;
    // An accepted Send can return its pre-refresh rows with a warning. Keep the ID until
    // a whole status confirms the handoff. A warning alone says nothing about storage.
    private boolean handoffPending;

    // Main thread. Verified rows the engine holds in memory after a failed save, or null. Kept apart from state,
    // so no Send, Retry or duplicate check can rest on them.
    private org.json.JSONArray unsaved;

    // Main thread. The last trusted rows, while an accepted Send has answered with a warning and without saying that
    // its rows are saved. Those rows are live: a receipt in them can be in memory only. A whole status ends it.
    private org.json.JSONArray trusted;

    // The words of the last Send, unless a path notice took over. A failed status must not hide them.
    private String sendReport;

    // Main thread. The save badge of each row on screen that needs one, by ID. Replaced as a whole with every reply
    // that settles or doubts history, so the cards, the warning line and the Stop question cannot disagree.
    java.util.Map<String, String> marks = java.util.Collections.emptyMap();

    /** The save badge of a row on screen, or null. */
    String mark(JSONObject row) { return marks.get(row.optString("id")); }

    /** The rows on screen. */
    org.json.JSONArray inboxRows() { return unsaved != null ? unsaved : state.optJSONArray("messages"); }

    /**
     * Set the badges after a reply. evidence: the failed reply that brought the rows on screen, or null. What an
     * earlier reply proved is not repeated: every status tries to save again, so a loss can be over by now.
     */
    private void markRows(JSONObject evidence) {
        java.util.Map<String, String> next = new java.util.TreeMap<>(), storage = storage(evidence);
        if (state != null && (unsaved != null || trusted != null)) {
            java.util.Map<String, JSONObject> known = byId(trusted != null ? trusted : state.optJSONArray("messages"));
            org.json.JSONArray rows = inboxRows();
            for (int i = 0; i < rows.length(); i++) {
                JSONObject row = rows.optJSONObject(i);
                String id = row.optString("id"), found = storage.get(id);
                // Without evidence a failed save proves no loss. A doubt stays until evidence or a whole status ends it.
                String mark = found == null ? (marks.containsKey(id) || differs(known, row) ? Ux.UNSETTLED : null)
                        : found.equals("absent") ? Ux.NOT_SAVED : found.equals("different") ? Ux.UPDATE_UNSAVED
                        : found.equals("unknown") ? Ux.UNSETTLED : null;
                if (mark != null) next.put(id, mark);
            }
        }
        marks = next;
    }

    /**
     * The engine's readback for the rows of one failed reply, by ID. Empty unless every part of it is what the
     * engine writes and fits the rows beside it. It says nothing about delivery and allows no action.
     */
    private static java.util.Map<String, String> storage(JSONObject reply) {
        java.util.Map<String, String> none = java.util.Collections.emptyMap(), found = new java.util.HashMap<>();
        JSONObject header = reply == null ? null : reply.optJSONObject("history_rows");
        JSONObject entries = header == null ? null : header.optJSONObject("by_id");
        Object version = header == null ? null : header.opt("version");
        if (entries == null || header.length() != 2 || !(version instanceof Integer || version instanceof Long)
                || ((Number) version).longValue() != 1 || entries.length() > 200) return none;
        java.util.Map<String, JSONObject> rows = byId(reply.optJSONArray("messages"));
        for (java.util.Iterator<String> ids = entries.keys(); ids.hasNext(); ) {
            String id = ids.next();
            JSONObject row = rows.get(id), entry = entries.optJSONObject(id);
            if (row == null || entry == null || entry.length() != 2 || !row.optString("state").equals(entry.opt("state"))
                    || !java.util.Arrays.asList("matched", "different", "absent", "unknown").contains(entry.opt("storage"))) return none;
            found.put(id, (String) entry.opt("storage"));
        }
        return found;
    }

    private static final java.util.regex.Pattern EVIDENCE_NAMES =
            java.util.regex.Pattern.compile("\"(?:[0-9a-f]{64}|history_rows|version|by_id|state|storage)\"\\s*:");

    /** JSONObject keeps the last of two equal names, so a repeated one shows only in the text. A quote inside a message is escaped. */
    private static boolean repeatedNames(String text, JSONObject reply) {
        JSONObject header = reply.optJSONObject("history_rows");
        JSONObject entries = header == null ? null : header.optJSONObject("by_id");
        org.json.JSONArray rows = reply.optJSONArray("messages");
        if (entries == null || rows == null) return true;
        int names = 0;
        for (java.util.regex.Matcher m = EVIDENCE_NAMES.matcher(text); m.find(); ) names++;
        return names != 3 + 3 * entries.length() + rows.length();  // Each entry has an ID and two names, each message a state.
    }

    private static boolean differs(java.util.Map<String, JSONObject> saved, JSONObject row) {
        JSONObject known = saved.get(row.optString("id"));
        return known == null || !known.optString("state").equals(row.optString("state"));
    }

    /** The warning line while statusError is set. */
    String statusIssue() {
        String issue = Ux.statusIssue(statusError, unsaved != null, marks.values());
        return error != null && error == sendReport && !issue.contains(error) ? issue + "\n\n" + error : issue;
    }

    private static java.util.Map<String, JSONObject> byId(org.json.JSONArray rows) {
        java.util.Map<String, JSONObject> found = new java.util.HashMap<>();
        for (int i = 0; rows != null && i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row != null) found.put(row.optString("id"), row);
        }
        return found;
    }

    /** The rows of an unsaved status or accepted Send, all or none. A row on screen can change only its delivery state. */
    private org.json.JSONArray unsavedRows(JSONObject reply, boolean accepted) {
        if (reply == null || !Boolean.valueOf(accepted).equals(reply.opt("ok")) || !"unsaved".equals(reply.opt("history"))
                || Ux.historyUnverified(statusError) || conflictingAddress != null
                || (reply.has("address") && !state.opt("address").equals(reply.opt("address")))) return null;
        org.json.JSONArray rows = reply.optJSONArray("messages");
        return coherentRows(rows, true) ? rows : null;
    }

    /** Failed saves and their recovery must describe the same conversation. The engine can
     * evict rows at its cap. A retained ID still refers to the same text and retry timestamp. */
    private boolean coherentRows(org.json.JSONArray rows, boolean preserveRows) {
        if (!validRows(rows)) return false;
        java.util.Map<String, JSONObject> shown = byId(inboxRows());
        java.util.Map<String, JSONObject> saved = unsaved == null ? shown : byId(state.optJSONArray("messages"));
        java.util.Set<String> ids = new java.util.HashSet<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            String id = row.optString("id");
            if (!wholeRow(row) || !ids.add(id)) return false;
            JSONObject known = shown.get(id);
            if (known == null) known = saved.get(id);
            if (known == null) continue;
            if (row.has("retry_ts") != known.has("retry_ts") || (row.has("retry_ts")
                    && (!(known.opt("retry_ts") instanceof Number) || ((Number) row.opt("retry_ts")).doubleValue()
                    != ((Number) known.opt("retry_ts")).doubleValue()))) return false;
            for (String field : new String[]{"peer", "text", "outgoing", "timestamp"}) {
                if (!java.util.Objects.equals(row.opt(field), known.opt(field))) return false;
            }
            String old = known.optString("state");
            if (("delivered".equals(old) || "failed".equals(old)) && !old.equals(row.opt("state"))) return false;
        }
        // A warned handoff can be an older view. Only unsaved history must survive
        // a shorter refresh. A full inbox can have evicted any non-queued row.
        return !preserveRows || rows.length() == 200 || ids.containsAll(shown.keySet());
    }

    private static boolean wholeRow(JSONObject row) {
        Object id = row.opt("id"), peer = row.opt("peer"), out = row.opt("outgoing"), at = row.opt("timestamp");
        Object retry = row.opt("retry_ts");
        return id instanceof String && ((String) id).matches("[0-9a-f]{64}")
                && peer instanceof String && ((String) peer).matches("[0-9a-f]{32}")
                && row.opt("text") instanceof String && validBody(row.optString("text")) && out instanceof Boolean
                && (at instanceof Integer || at instanceof Long) && row.optLong("timestamp") >= 0
                && row.optLong("timestamp") <= 253402300799L
                && (retry == null || ((Boolean) out && retry instanceof Number
                        && ((Number) retry).doubleValue() > 0 && ((Number) retry).doubleValue() <= 253402300799L))
                && ((Boolean) out ? java.util.Arrays.asList("queued", "delivered", "failed", "unconfirmed")
                        : java.util.Collections.singletonList("received")).contains(row.opt("state"));
    }

    private static boolean validBody(String text) {
        if (text.length() > 2048 || text.indexOf('\0') >= 0) return false;
        for (int i = 0; i < text.length(); i++) {
            char ch = text.charAt(i);
            if (!Character.isWhitespace(ch) && !Character.isSpaceChar(ch) && ch != '\u0085') {
                return StandardCharsets.UTF_8.newEncoder().canEncode(text)
                        && text.getBytes(StandardCharsets.UTF_8).length <= 2048;
            }
        }
        return false;
    }

    private void countIncoming(org.json.JSONArray rows) {
        java.util.ArrayList<String> ids = new java.util.ArrayList<>();
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (row != null && !row.optBoolean("outgoing") && "received".equals(row.optString("state"))) {
                ids.add(row.optString("id"));
            }
        }
        incoming.update(ids);
    }

    /**
     * What the screen saves for closedEarly(), or null: radio, draft, sent, starting, stopped, storage. Android
     * can end the process again before a notice is read. A Stop still at work has not confirmed anything yet.
     */
    boolean[] openSession() {
        if (state == null || state.optBoolean("offline")) return closure;
        return new boolean[]{mode != TCP, !stopping && !draft.isEmpty(), awaitingReceipt(), false, stopping,
                historyRisk || earlierRisk()};
    }

    // A later failed poll can replace the error without confirming a save.
    String stopHistory() {
        return Ux.stopHistory(statusError, historyRisk || trusted != null, marks.values());
    }

    // A Stop dialog describes the current loss risk, including a late receipt.
    // Polls replace immutable JSON rows even when the visible list is unchanged.
    static final class StopReview {
        private final String warning;
        private final org.json.JSONArray rows;
        private final java.util.Map<String, String> marks;
        StopReview(MessengerHost host) {
            warning = host.stopHistory();
            rows = host.unsaved;
            marks = host.marks;
        }
        boolean current(MessengerHost host) {
            org.json.JSONArray next = host.unsaved;
            if (!warning.equals(host.stopHistory()) || !marks.equals(host.marks)) return false;
            if (rows == next) return true;
            if (rows == null || next == null || rows.length() != next.length()) return false;
            for (int i = 0; i < rows.length(); i++) {
                JSONObject a = rows.optJSONObject(i), b = next.optJSONObject(i);
                if (!a.optString("id").equals(b.optString("id"))
                        || !a.optString("state").equals(b.optString("state"))) return false;
            }
            return true;
        }
    }

    // Main thread only. The live history has at most 200 rows. IDs never enter saved Android state.
    private java.util.Set<String> pendingSends = java.util.Collections.emptySet();
    private String retryInFlight;

    /** Called only for accepted, identity-checked snapshots, before replacing the displayed one. */
    private void trackSends(JSONObject next, boolean sent, String retryId) {
        // History reload converts queued to unconfirmed. A queued row is always live,
        // even when it first becomes visible in a poll instead of the send response.
        // A fresh Send adds an ID. A deliberate retry reuses the reviewed ID.
        // Do not acquire an older unconfirmed row just because it is in this snapshot.
        java.util.Set<String> previous = java.util.Collections.emptySet();
        if (sent && retryId == null && state != null) {
            previous = new java.util.HashSet<>();
            org.json.JSONArray old = state.optJSONArray("messages");
            for (int i = 0; old != null && i < old.length(); i++)
                previous.add(old.optJSONObject(i).optString("id"));
        }
        java.util.Set<String> pending = null;
        org.json.JSONArray rows = next.optJSONArray("messages");
        for (int i = 0; i < rows.length(); i++) {
            JSONObject row = rows.optJSONObject(i);
            if (!row.optBoolean("outgoing")) continue;
            String delivery = row.optString("state");
            if (!"queued".equals(delivery) && !"unconfirmed".equals(delivery)) continue;
            String id = row.optString("id");
            boolean submitted = sent && (retryId != null ? retryId.equals(id) : !previous.contains(id));
            if (!"queued".equals(delivery) && !pendingSends.contains(id) && !submitted) continue;
            if (!id.matches("[0-9a-f]{64}")) continue;
            if (pending == null) pending = new java.util.HashSet<>();
            pending.add(id);
        }
        // A receipt, terminal failure or eviction retires the ID.
        pendingSends = pending != null ? pending : java.util.Collections.emptySet();
    }

    private boolean awaitingReceipt() {
        if (handoffPending || !pendingSends.isEmpty()) return true;
        // A card has no draft to warn about while the send worker is still answering.
        // pathCardId can outlive a refusal. It is never proof that we submitted anything.
        if (retryInFlight == null || composing) return false;
        org.json.JSONArray rows = state.optJSONArray("messages");
        for (int i = rows == null ? -1 : rows.length() - 1; i >= 0; i--) {
            JSONObject row = rows.optJSONObject(i);
            if (row != null && row.optBoolean("outgoing") && retryInFlight.equals(row.optString("id"))
                    && "unconfirmed".equals(row.optString("state"))) return true;
        }
        return false;
    }

    void readSaved() {
        if (!foreground || !atSetup()) return;
        savedProblem = null;
        readingSaved = true;
        invoke("saved_messages", new File(getNoBackupFilesDir(), "profile").getAbsolutePath());
    }

    void start(String host, int port, String name) {
        if (!atSetup()) return;
        File storage = new File(getNoBackupFilesDir(), "profile");
        invoke("start", storage.getAbsolutePath(), host, port, name);
    }

    // Read directly from Python during recovery, even when the worker is busy
    // and an explicit Stop is waiting for the worker to reach shutdown.
    public boolean canReconnect() { return reconnectAllowed(false); }

    private boolean reconnectAllowed(boolean wake) {
        if (stopping || !reconnectChosen) return false;
        Network approved = wifi;
        Runnable grant = backgroundRetry;
        if (mode == WIFI && !routed(approved)) return false;
        boolean visible = foreground;
        boolean needsGrant = wake || !visible;
        if (needsGrant && (grant == null || SessionService.hidden(this) != null)) return false;
        // Check restrictions after the blocking platform queries. A new grant cannot authorize an old check.
        if (mode == WIFI && wifiBlocked()) return false;
        return !stopping && reconnectChosen && wifi == approved && foreground == visible
                && (!needsGrant || backgroundRetry == grant);
    }
    public double elapsedSeconds() { return android.os.SystemClock.elapsedRealtime() / 1000.0; }

    private boolean routed(Network approved) {
        return approved != null && WifiRoute.connected(this, approved) && !stopping && wifi == approved;
    }

    /**
     * Called by Python on the worker for each new socket, before it connects. Only the approved
     * connection is ever bound. False means no route: Python then opens nothing.
     */
    public boolean bindWifi(int fd) {
        Network approved = wifi;  // Stop, a failed start and a finished session clear it.
        return mode == WIFI && routed(approved) && !wifiBlocked() && WifiRoute.bind(approved, fd)
                && routed(approved) && !wifiBlocked();
    }

    /** The offer to show while a Wi-Fi retry waits for a new approval, or null when none is needed. */
    WifiRoute wifiResume() {
        if (mode != WIFI || state == null || stopping || !reconnectChosen || !state.optBoolean("reconnecting")
                || wifiBlocked() || routed(wifi)) return null;
        return WifiRoute.offer(this);
    }

    /**
     * Approve one Wi-Fi connection from a tap on screen: at setup, or to resume a waiting retry.
     * Returns why nothing was approved, or null. The retry window, draft and history are untouched.
     */
    String approveWifi(Network network) {
        return approveWifi(network, null);
    }

    String approveShownWifi(WifiRoute shown) {
        return approveWifi(shown == null ? null : shown.network, shown);
    }

    private String approveWifi(Network network, WifiRoute shown) {
        if (!foreground || network == null || mode != WIFI || (!atSetup() && wifiResume() == null)) {
            return "Messenger cannot approve a Wi-Fi network now.";
        }
        // Keep the route immutable from the first status check through socket adoption.
        if (polling || busy || statusError != null) return WIFI_WAIT;
        // The dialog may be older than the network it names.
        WifiRoute now = WifiRoute.offer(this);
        if (now.problem != null) return now.problem;
        if (!network.equals(now.network)) return WifiRoute.CHANGED;
        // The same connection may have a different phone address since the last Activity check.
        if (shown != null) {
            String stale = WifiRoute.stale(shown, now);
            if (stale != null) return stale;
        }
        stopWifiWatch();
        wifi = network;
        watchWifi();
        return null;
    }

    /** Called by Python on the same worker as startup and shutdown. Never use the picker here. */
    public BlePort reopenBonded(long retryUntilMs) throws IOException {
        BluetoothDevice device = reconnectDevice;
        if (device == null) throw new IOException("Bluetooth recovery was not enabled.");
        if (!canReconnect() || android.os.SystemClock.elapsedRealtime() >= retryUntilMs) return null;
        if (port != null) {
            if (!port.canRecoverLink()) throw new IOException("Bluetooth recovery is unavailable for this failure.");
            port.close();
            port = null;
        }
        BlePort next;
        try {
            next = BlePort.connect(this, device, retryUntilMs, this::canReconnect);
        } catch (BlePort.LinkUnavailable unavailable) {
            return null; // All other failures, including a missing bond or permission, are terminal.
        }
        try {
            // Permission or the original bond may have disappeared during GATT setup.
            if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(
                    Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                throw new IOException(Ux.NEARBY);
            }
            if (device.getBondState() != BluetoothDevice.BOND_BONDED) {
                throw new IOException("The selected RNode is no longer paired.");
            }
            if (!next.isOpen()) {
                if (next.linkLost()) return null;
                throw new IOException("Bluetooth UART closed during recovery.");
            }
            if (!canReconnect() || android.os.SystemClock.elapsedRealtime() >= retryUntilMs) return null;
            port = next;
            return next;
        } catch (SecurityException denied) {
            throw new IOException(Ux.NEARBY);
        } finally {
            if (port != next) next.close();
        }
    }

    void startRadio(String name, Object transport, int freq, int bandwidth, int sf, int cr, int power,
                    boolean reconnect) {
        if (!foreground || !atSetup() || transport == null) return;
        if (mode == BLE && transport != paired) return;
        if (mode != WIFI && mode != BLE) return;
        if (mode == WIFI && wifi == null) return;  // Never dial without an approved connection.
        reconnectChosen = reconnect;
        reconnectDevice = reconnect && mode == BLE ? (BluetoothDevice) transport : null;
        File storage = new File(getNoBackupFilesDir(), "profile");
        invoke("start_radio", storage.getAbsolutePath(), name, transport, freq, bandwidth, sf, cr, power,
                true, reconnect, this, BuildConfig.DIRECT);
        // Nobody knows the board's state until the result is accepted.
        boolean[] before = closure == null ? new boolean[6] : closure;
        closure = new boolean[]{true, before[1], before[2], true, false, before[5]};
    }

    void prepare(String name) {
        if (!atSetup() || mode == TCP) return;
        invoke("prepare", new File(getNoBackupFilesDir(), "profile").getAbsolutePath(), name);
    }

    void poll() { if (state != null && !busy && !stopping && !polling) invoke("status"); }

    /**
     * Why Announce or Send cannot be dispatched now, or null. MainActivity enables both controls by
     * this rule, so a confirmation or tap left over from an earlier status cannot submit what the
     * control would now refuse. Online describes a local interface. It never shows a peer is reachable.
     */
    String unavailable(boolean announce) {
        if (stopping) return "Messenger is stopping.";
        if (busy) return "Wait for the current operation to finish.";
        if (state == null || restartRequired || state.optBoolean("offline")) return "Messenger is not connected.";
        if (statusError != null) return "Connection status is unknown.";
        return linkIssue(state, announce, checkedAt);
    }

    /**
     * When a status last proved its link. A radio status counts only the heartbeat time the engine
     * reports: a status fetched after waking can still describe a link last checked before the sleep.
     * A TCP status has no local check, so its own arrival is all there is.
     */
    private long evidence(JSONObject status, long received) {
        if (mode == TCP || status.optBoolean("offline")) return received;
        return status.has("link_heard_ms") ? status.optLong("link_heard_ms") : Long.MIN_VALUE;
    }

    /**
     * Why a reply that says ok is not this session's snapshot, or null. The engine writes address,
     * messages and connected into every snapshot, and a session keeps one identity until Stop. The
     * radio fields can be absent, as in the fallback send reply, and then prove nothing. Present,
     * they must be what the engine writes. session: the state on screen, or null before the first.
     */
    private static String flaw(JSONObject reply, JSONObject session) {
        Object address = reply.opt("address"), restarts = reply.opt("reconnects");
        if (!Boolean.TRUE.equals(reply.opt("ok")) || !(address instanceof String) || !((String) address).matches("[0-9a-f]{32}")
                || !validRows(reply.optJSONArray("messages")) || !(reply.opt("connected") instanceof Boolean)
                || odd(reply, "offline", Boolean.class) || odd(reply, "reconnecting", Boolean.class)
                || odd(reply, "link_heard_ms", Number.class) || odd(reply, "reconnects", Number.class)
                || (restarts != null && ((Number) restarts).longValue() < 0)) return INCOMPLETE;
        if (session != null && !address.equals(session.opt("address"))) return IDENTITY;
        Object history = reply.opt("history");
        if (history == null || "saved".equals(history)) return null;
        String problem = Ux.historyProblem(history, null);
        return problem == null ? INCOMPLETE : problem;
    }

    // The live inbox and saved history use the same adapter. Every row it dereferences must
    // be an object. Check the engine's MAX_HISTORY bound before walking the array.
    private static boolean validRows(org.json.JSONArray rows) {
        if (rows == null || rows.length() > 200) return false;
        for (int i = 0; i < rows.length(); i++) if (rows.optJSONObject(i) == null) return false;
        return true;
    }

    private void observeIdentity(JSONObject reply, boolean accepted) {
        String conflict = null;
        if (!accepted) {
            Object reported = reply.opt("address");
            if (state == null || !(reported instanceof String) || !((String) reported).matches("[0-9a-f]{32}")
                    || reported.equals(state.opt("address"))) return;
            conflict = (String) reported;
        }
        if (!java.util.Objects.equals(conflictingAddress, conflict)) {
            conflictingAddress = conflict;
            identityConflictEpoch++;
        }
    }

    private static boolean odd(JSONObject reply, String name, Class<?> type) {
        Object value = reply.opt(name);
        return value != null && !type.isInstance(value);
    }

    private static boolean recent(long at) {
        long now = android.os.SystemClock.elapsedRealtime();
        return at <= now && at > now - CHECK_MS;
    }

    /**
     * True while the status on screen rests on a link check from the last six seconds. Sleep, a paused
     * Activity, a blocked worker and a late callback all age it. An earlier recovery proves nothing here.
     * This is the rule Send and Announce follow, so Online and the retry opt-in never outlive them.
     */
    boolean linkCurrent() { return state != null && linkIssue(state, false, checkedAt) == null; }

    /** A Wi-Fi session whose approved connection Android no longer has. Its status can still say connected. */
    boolean wifiGone() { return mode == WIFI && state != null && !routed(wifi); }

    /** Whole seconds since that check, or -1 if the status carries none. */
    long linkAgeSeconds() {
        long now = android.os.SystemClock.elapsedRealtime();
        return state == null || checkedAt > now || checkedAt == Long.MIN_VALUE ? -1 : (now - checkedAt) / 1000;
    }

    // Polls are two seconds apart. A working status older than this no longer holds the display on.
    static final long HOLD_MS = 30000;

    /**
     * True while the visible preparation screen's newest status, accepted whole and at most HOLD_MS old,
     * says the stamp is being made. Nothing else may keep the display on: not a pause, a Stop, a failed
     * or missing status, or a worker that stopped answering.
     */
    boolean stampHold() {
        long now = android.os.SystemClock.elapsedRealtime();
        return foreground && !stopping && state != null && statusError == null && state.optBoolean("offline")
                && Ux.stampWorking(state.optString("stamp")) && checkedAt <= now && checkedAt > now - HOLD_MS;
    }

    /**
     * True once the visible preparation screen has shown a working stamp for HOLD_MS with no accepted
     * status, counted from the later of the last one and the given resume time. The count on screen is
     * then old, and nothing says whether the stamp is still being made.
     */
    boolean stampSilent(long resumedAt) {
        long now = android.os.SystemClock.elapsedRealtime();
        return foreground && !stopping && state != null && statusError == null && state.optBoolean("offline")
                && Ux.stampWorking(state.optString("stamp")) && checkedAt <= now
                && now - Math.max(checkedAt, resumedAt) >= HOLD_MS;
    }

    private String linkIssue(JSONObject state, boolean announce, long checked) {
        if (state.optBoolean("reconnecting")) return "The radio is reconnecting.";
        if (!state.optBoolean("connected") || state.optBoolean("offline")) {
            return mode == TCP ? "The Reticulum server is not connected." : "The radio link was lost.";
        }
        if (mode == WIFI && !routed(wifi)) return WifiRoute.GONE;
        if (mode == WIFI && wifiBlocked()) return WIFI_PAUSED;
        if (!recent(checked)) return UNCHECKED;
        // TCP keeps its existing rule: an explicit announce may start or share a pending stamp.
        if (announce && mode != TCP && !Ux.stampAvailable(state.optString("stamp"))) return "The address stamp is not ready.";
        if (announce && mode != TCP && state.optBoolean("awaiting_write")) return "The previous announcement is still waiting for a local write.";
        return null;
    }

    /** Dispatch only under the enabled-control rule. Returns why nothing was dispatched, or null. */
    String announce() {
        long tappedAt = android.os.SystemClock.elapsedRealtime();
        String why = unavailable(true);
        if (why == null) dispatch("announce", tappedAt);
        return why;
    }

    /** Combine the draft's original address and lost-response warning with current delivery evidence. */
    String draftSendPrompt(String peer, String text) {
        return draftRecipient.sendPrompt(peer, unconfirmedCopy(peer, text));
    }

    /** Only the newest outgoing copy of this exact text to this address in the current list counts. */
    String unconfirmedCopy(String peer, String text) {
        org.json.JSONArray rows = state == null ? null : state.optJSONArray("messages");
        for (int i = rows == null ? -1 : rows.length() - 1; i >= 0; i--) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null || !row.optBoolean("outgoing") || !peer.equals(row.optString("peer"))
                    || !text.equals(row.optString("text"))) continue;
            String delivery = row.optString("state");
            return "queued".equals(delivery) || "unconfirmed".equals(delivery) || "failed".equals(delivery) ? delivery : null;
        }
        return null;
    }

    // Null for an ordinary send. A non-ID is a refusal, never permission to
    // create a second message. The engine independently rechecks under its lock.
    String retryTarget(String peer, String text) {
        org.json.JSONArray rows = state == null ? null : state.optJSONArray("messages");
        String target = null;
        for (int i = rows == null ? -1 : rows.length() - 1; i >= 0; i--) {
            JSONObject row = rows.optJSONObject(i);
            if (row == null || !row.optBoolean("outgoing") || !peer.equals(row.optString("peer"))
                    || !text.equals(row.optString("text"))) continue;
            if ("queued".equals(row.optString("state"))) return "queued";
            if (!"unconfirmed".equals(row.optString("state"))) continue;
            String id = row.optString("id");
            target = target == null && row.has("retry_ts") && id.matches("[0-9a-f]{64}") ? id : "unknown";
        }
        return target;
    }

    /**
     * As retryTarget(), when the editor is about to ask. The draft then keeps the duplicate warning: a late
     * receipt ends the retry, and the next Send must not become a new message without a question.
     */
    String reviewRetry(String peer, String text) {
        String target = retryTarget(peer, text);
        if (target != null) draftRecipient.lostSendReply();
        return target;
    }

    /** One open retry question, from a live card or the editor. A card never populates the editor.
     * A late receipt invalidates either offer. */
    static final class CardRetry {
        final String peer, text, id, address;
        final long recovery, identityEpoch;
        final boolean editor;

        CardRetry(MessengerHost host, String peer, String text, String id) {
            this.peer = peer;
            this.text = text;
            this.id = id;
            address = host.state.optString("address");
            recovery = host.state.optLong("reconnects");
            identityEpoch = host.identityConflictEpoch;
            editor = host.composing;
        }

        boolean current(MessengerHost host) {
            return host.foreground && host.listener != null && host.composing == editor
                    && host.draft.equals(editor ? text : "")
                    && (editor ? peer.equals(Ux.address(host.recipient)) : host.recipient.isEmpty())
                    && host.statusComplete && host.unavailable(false) == null
                    && identityEpoch == host.identityConflictEpoch
                    && address.equals(host.state.optString("address"))
                    && recovery == host.state.optLong("reconnects")
                    && peer.matches("[0-9a-f]{32}") && id.matches("[0-9a-f]{64}")
                    && id.equals(host.retryTarget(peer, text));
        }
    }

    String retryCard(CardRetry offer) {
        if (!offer.current(this)) return "The message or session changed. Check your inbox.";
        return send(offer.peer, offer.text, offer.id);
    }

    /** As announce(). A refusal leaves the draft and recipient untouched. */
    String send(String peer, String text) {
        return send(peer, text, null);
    }

    String send(String peer, String text, String retryId) {
        long tappedAt = android.os.SystemClock.elapsedRealtime();
        String why = unavailable(false);
        if (why == null) {
            String expected = retryTarget(peer, text);
            if (retryId == null) {
                if (expected != null) return "Check the earlier message before retrying.";
                dispatch("send", tappedAt, peer, text);
            } else {
                if (!retryId.matches("[0-9a-f]{64}") || !retryId.equals(expected))
                    return "Message status changed. Check your inbox.";
                dispatch("send", tappedAt, peer, text, retryId);
            }
        }
        return why;
    }

    // Main thread. Why the last listening switch or route lookup did nothing, and the address a lookup named.
    // Kept apart from error: a Send or retry notice is never replaced or answered by a route observation.
    String peerNote;
    private String peerNoteFor;

    /**
     * Switch the passive list of heard addresses, off at every start. Nothing is transmitted either way. The switch
     * still follows the Send rule, so it never rests on a session whose status is unknown or stopping.
     */
    String setDiscovery(boolean on) {
        long tappedAt = android.os.SystemClock.elapsedRealtime();
        String why = unavailable(false);
        if (why == null) dispatch("set_discovery", tappedAt, on);
        return why;
    }

    /** The one address a route question named, with the session, radio generation and identity it was asked under. */
    static final class RouteReview {
        final String peer, address;
        final long recovery, identityEpoch;

        RouteReview(MessengerHost host, String peer) {
            this.peer = peer;
            address = host.state == null ? "" : host.state.optString("address");
            recovery = host.state == null ? -1 : host.state.optLong("reconnects");
            identityEpoch = host.identityConflictEpoch;
        }

        boolean current(MessengerHost host) {
            return host.foreground && host.listener != null && host.composing && host.unavailable(false) == null
                    && host.statusComplete && identityEpoch == host.identityConflictEpoch
                    && address.equals(host.state.optString("address")) && recovery == host.state.optLong("reconnects")
                    && peer.matches("[0-9a-f]{32}") && !peer.equals(address) && peer.equals(Ux.address(host.recipient));
        }
    }

    /**
     * One explicit lookup for the address reviewed, or with refresh one that first forgets its stored route. No
     * text, announce or retry goes with it. Returns why nothing was dispatched, or null.
     */
    String requestRoute(RouteReview reviewed, boolean refresh) {
        long tappedAt = android.os.SystemClock.elapsedRealtime();
        if (!reviewed.current(this)) {
            String why = unavailable(false);
            return why != null ? why : "The address or the session changed. Review it again.";
        }
        dispatch("request_peer_path", tappedAt, reviewed.peer, refresh);
        return null;
    }

    /** The line under an address in the editor: why its lookup did nothing, or what the lookup observed. Or null. */
    String routeNote(String peer) {
        if (peerNote != null && peer.equals(peerNoteFor)) return peerNote;
        return PeerList.lookup(state, peer);
    }

    /** Why the background option cannot start now, or null. It only keeps an active direct radio session. */
    String backgroundIssue() {
        if (state == null || stopping || restartRequired || mode == TCP || state.optBoolean("offline")) {
            return "It is only for an active Bluetooth or Wi-Fi radio session.";
        }
        if (statusError != null) return "Connection status is unknown.";
        return state.optBoolean("reconnecting") || !state.optBoolean("connected") ? "The radio link was lost." : null;
    }

    /** Keep an existing session running. Recovery while away requires a separate choice. */
    String keepRunning(boolean on) {
        // The Direct build has no background session. Refused before any check, start or change. Off stays safe.
        if (BuildConfig.DIRECT && on) return Ux.DIRECT_ONLY;
        String why = on ? backgroundIssue() : null;
        if (why == null && on) why = SessionService.hidden(this);
        if (why == null && on && !keepRunning) {
            try {
                // A plain start while visible. The service promotes itself, so Android can refuse
                // there without the crash a foreground-service start would risk.
                startService(new Intent(this, SessionService.class));
                observedSleepMs = 0;
                keepRunning = true;
            } catch (RuntimeException refused) {
                why = "Android did not allow it.";
            }
        }
        if (!on || why != null) endBackground(why);
        return why;
    }

    /** Called only after startForeground succeeded. An old instance cannot revoke its replacement. */
    void promoted(SessionService service) {
        if (BuildConfig.DIRECT) return;
        if (promoted != service) {
            if (promoted != null) service.inheritBudget(promoted);
            cancelBackgroundRetry();
        }
        promoted = service;
        watchAccess();  // Android may deliver the start after the Activity paused.
        if (listener != null) listener.changed("background");
    }

    void serviceEnded(SessionService service) {
        if (promoted != service) return;
        keepRunning = false;
        endBackground(stopping ? null : "Android stopped the service.");
        if (listener != null) listener.changed("background");
    }

    boolean reconnectChosen() { return reconnectChosen; }
    boolean retryInBackground() { return backgroundRetry != null; }

    private void releaseCpu() {
        if (promoted == null) return;
        promoted.releaseCpu();
        observedSleepMs = promoted.sleepGapMs();
    }

    // Six seconds is the missed-heartbeat threshold. Sleep is cumulative and
    // cannot tell us which messages, if any, were affected.
    boolean sleepWarning() { return observedSleepMs >= 6000; }

    String powerHint() {
        long minutes = promoted == null ? 0 : (promoted.remainingMs() + 59999) / 60000;
        if (sleepWarning()) return "About " + (observedSleepMs + 500) / 1000
                + " s of CPU sleep while away. Check for missed messages before resending. "
                + (promoted == null ? "Background off." : minutes == 0 ? "CPU hold ended."
                : "Up to " + minutes + " min left.");
        if (promoted == null) return "Shows a notification. Requests up to 30 min of CPU wake time. Uses more battery.";
        return minutes == 0 ? "CPU hold ended. Android may delay delivery."
                : "Up to " + minutes + " min left. Android can still pause delivery. Uses more battery.";
    }

    String powerSummary() {
        String power = promoted == null ? "" : "\nCPU budget left " + promoted.remainingMs()
                + " ms\nEstimated sleep while away " + promoted.sleepGapMs() + " ms";
        if (state == null || state.optLong("reconnects") <= 0) return power;
        if (!state.has("recovery_ms")) return power;
        long restored = state.optLong("restored_at_ms");
        long duration = state.optLong("recovery_ms");
        long now = android.os.SystemClock.elapsedRealtime();
        if (restored <= 0 || restored > now || duration < 0 || duration > restored) return power;
        return power + "\nLast local recovery " + ((now - restored) / 1000)
                + " s ago, " + ((duration + 500) / 1000) + " s after detection."
                // The newest recovery is still the past once the session has ended.
                + (ended() ? " The link ended after that. Not connected now." : "");
    }

    // Check the live link only at opt-in. Once the link drops, the engine's own
    // retry window, idle checks and same-board verification govern recovery.
    boolean canEnableBackgroundRetry() {
        return foreground && reconnectChosen && keepRunning && promoted != null && !busy
                && backgroundIssue() == null && linkCurrent();
    }

    boolean enableBackgroundRetry() {
        if (BuildConfig.DIRECT) return false;
        // A status reply on its way may end the link this grant would rest on. The tap can be repeated.
        if (polling || !canEnableBackgroundRetry()) return false;
        String why = SessionService.hidden(this);
        if (why != null) {
            endBackground(why);
            return false;
        }
        if (backgroundRetry != null) return true;
        retryNote = null;
        backgroundRetry = new Runnable() {
            @Override public void run() {
                if (backgroundRetry != this || stopping) return;
                String hidden = SessionService.hidden(MessengerHost.this);
                if (hidden != null) {
                    endBackground(hidden);
                    if (listener != null) listener.changed("background");
                    return;
                }
                // Activity owns visible polls. Reuse the same serialized status
                // worker while paused. No send, announce or new session.
                if (!foreground) poll();
                main.postDelayed(this, 3000);
            }
        };
        watchWifi();
        if (access != null) {
            long approvedAt = android.os.SystemClock.elapsedRealtime();
            awayWakeExpires = approvedAt + 30 * 60_000L;
            wakeExpires = approvedAt + 90 * 60_000L;
            wakeToken = ++grantSerial;
        }
        main.postDelayed(backgroundRetry, 3000);
        return true;
    }

    void cancelBackgroundRetry() {
        Runnable old = backgroundRetry;
        backgroundRetry = null;
        stopWifiWatch();
        if (old != null) main.removeCallbacks(old);
    }

    /** Withdraw the retry grant alone and keep the reason on screen. The service and the session stay. */
    private void endRetry(String why) {
        if (backgroundRetry != null && !stopping) {
            retryNote = "Background retries are off. " + why + " Messenger will not restart the radio while away. "
                    + "Turn them on again once the inbox shows Online.";
        }
        cancelBackgroundRetry();
    }

    /** A complete status of a direct radio session that will not recover. A missing field proves nothing. */
    private boolean ended() {
        return state != null && Boolean.FALSE.equals(state.opt("connected"))
                && Boolean.FALSE.equals(state.opt("reconnecting"));
    }

    /**
     * Why this direct radio session is over for good, in the engine's words, or null while it can still
     * carry or recover traffic. Nothing in this process brings it back. The way on is Stop and a new start.
     */
    String endedReason() {
        if (mode == TCP || !ended()) return null;
        String reason = state.optString("reconnect_error", "");
        return reason.isEmpty() ? "Radio link lost." : reason;
    }

    /** Blocked notifications end the service and both opt-ins. A pending Stop keeps it until shutdown. */
    boolean checkAccess() {
        if (foreground) {
            cancelWatch();
            releaseCpu();
        }
        String hidden = keepRunning && !stopping ? SessionService.hidden(this) : null;
        if (hidden == null) return true;
        endBackground(hidden);
        if (listener != null) listener.changed("background");
        return false;
    }

    /**
     * Called when the Activity pauses, with retries on or off. About every three seconds while Android
     * schedules the process, without any engine or radio call. A suspended
     * process checks nothing until it runs again. A resumed Activity checks for itself.
     */
    void watchAccess() {
        cancelWatch();
        if (foreground || stopping || promoted == null || !checkAccess()) return;
        if (!promoted.holdWhileAway()) {
            endBackground("Android refused the CPU wake request.");
            return;
        }
        watch = new Runnable() {
            @Override public void run() {
                if (watch != this || foreground || stopping || !checkAccess()) return;
                promoted.expireCpu();
                sampleWifiIdle();
                main.postDelayed(this, 3000);
            }
        };
        main.postDelayed(watch, 3000);
    }

    private void cancelWatch() {
        Runnable old = watch;
        watch = null;
        if (old != null) main.removeCallbacks(old);
    }

    /** Stop the service if it runs. A reason follows any other warning. The session is untouched. */
    void endBackground(String why) {
        cancelBackgroundRetry();
        cancelWatch();
        releaseCpu();
        retryNote = null;
        promoted = null;
        if (keepRunning) stopService(new Intent(this, SessionService.class));
        keepRunning = false;
        if (why == null) return;
        // Keep a warning such as an unknown send result. Replace only an earlier reason of ours.
        String kept = error == null ? "" : error.replaceFirst("(?s)(\n\n)?Background running is off\\..*", "");
        // A finished session receives nothing. The screen already says to stop and reopen.
        error = (kept.isEmpty() ? "" : kept + "\n\n") + "Background running is off. " + why
                + (ended() ? "" : " Keep Messenger open to receive.");
    }

    // Main owns the UI and permission lifetime. Python can sample this grant
    // without a round trip to the UI while its own worker checks the live port.
    public final class MailboxGrant {
        private final long until;
        private final java.util.concurrent.atomic.AtomicBoolean used = new java.util.concurrent.atomic.AtomicBoolean();

        private final java.util.function.BooleanSupplier review;
        MailboxGrant(long until, java.util.function.BooleanSupplier review) {
            this.until = until;
            this.review = review;
        }

        // Chaquopy calls consume once per reviewed sender operation. Losing
        // focus, switching Wi-Fi or cancelling cannot revive an earlier tap.
        public boolean consume() { return used.compareAndSet(false, true) && allowed(); }

        private final Network network = wifi;
        // Independent of the optional background retry listener. A brief
        // block or loss between worker checks permanently cancels this tap.
        private final WifiAccess watch = mode == WIFI
                ? new WifiAccess(MessengerHost.this, network, main) : null;
        private volatile boolean cancelled;

        private boolean monitored() { return watch == null || watch.uninterrupted(); }

        private void close() {
            cancelled = true;
            if (watch != null) watch.stop();
        }

        public boolean allowed() {
            WifiAccess background = access;
            if (cancelled || mailbox != this || !foreground || stopping
                    || android.os.SystemClock.elapsedRealtime() >= until || !review.getAsBoolean()
                    || network != wifi || !monitored() || (background != null && background.blocked())) {
                cancelled = true;
                return false;
            }
            return true;
        }
    }

    /** Typed mailbox fields. In process memory only, never an approval, and never saved to disk or view state. */
    static final class Typed {
        final String profile, why;
        final String[] values;
        /** why: what closed the review, to be told once. null if there is nothing to explain. */
        Typed(String profile, String[] values, String why) {
            this.profile = profile;
            this.values = values;
            this.why = why;
        }
        /** Another profile gets nothing. */
        static Typed of(Typed kept, String profile) { return kept != null && kept.profile.equals(profile) ? kept : null; }
    }
    Typed typedCheck, typedMessage;

    // No attended mailbox operation is allowed longer than this, whatever the engine does.
    private static final long MAILBOX_MS = 180000;

    /** True while an approved mailbox operation runs in the foreground. Nothing else in a mailbox form holds the display on. */
    boolean mailboxHold() {
        MailboxGrant active = mailbox;
        return active != null && active.allowed();
    }

    private volatile MailboxGrant mailbox;
    JSONObject mailboxResult;
    // What the last started check came to, in words, until someone acknowledges it. The panel that started
    // it can be gone by then: a pause, a rotation, a restored link, Cancel or Stop closes it. Never a claim of deletion.
    String mailboxNote;
    long mailboxOutcome;
    boolean checkingMailbox() { return mailbox != null; }

    // Main thread. Identical text can occur on consecutive checks. A delayed callback must
    // acknowledge only the result that this Activity actually showed.
    boolean acknowledgeMailbox(Listener owner, long outcome) {
        if (BuildConfig.DIRECT || owner == null || owner != listener || !foreground || stopping
                || mailboxNote == null || outcome != mailboxOutcome) return false;
        mailboxNote = null;
        mailboxResult = null;
        return true;
    }

    void cancelMailbox() {
        MailboxGrant pending = mailbox;
        if (pending != null) pending.close();
        mailboxResult = null;
    }

    private void watchMailbox(MailboxGrant grant) {
        if (mailbox != grant) return;
        if (wifiGone() || (mode == WIFI && wifiBlocked())) cancelMailbox();
        if (!grant.allowed()) {
            // The approval is over even if the engine has not answered yet. The screen lets the display sleep again.
            if (listener != null) listener.changed("view");
            return;
        }
        main.postDelayed(() -> watchMailbox(grant), 1000);
    }

    String checkMailbox(Listener owner, String profile, String sender, String node,
                        boolean cleanup, boolean more, long recovery) {
        // The Direct build carries no mailbox code. Refused before any grant, busy state, work or import.
        if (BuildConfig.DIRECT) return Ux.DIRECT_ONLY;
        String issue = unavailable(false);
        if (issue != null) return issue;
        if (mailboxNote != null) return "Acknowledge the previous mailbox result first.";
        if (!foreground || owner == null || owner != listener || composing || mailbox != null
                || !profile.equals(state.optString("address"))
                || state.optLong("reconnects") != recovery) return "The session changed. Review the addresses again.";
        if (!MailboxText.valid(profile, sender, node)) return "Check all three addresses.";
        final long tap = android.os.SystemClock.elapsedRealtime();
        final boolean afterPoll = polling;
        final JSONObject shown = state;
        final long evidenceAt = checkedAt;
        MailboxGrant grant = new MailboxGrant(tap + MAILBOX_MS, () -> true);
        if (!grant.monitored()) {
            grant.close();
            return "Cannot monitor this Wi-Fi connection. No mailbox request sent.";
        }
        mailboxResult = null;
        mailbox = grant;
        busy = true;
        final boolean[] asked = new boolean[1];
        watchMailbox(grant);
        owner.changed("busy");
        worker.execute(() -> {
            JSONObject result = null;
            try {
                JSONObject link = afterPoll ? lastPoll : shown;
                long at = afterPoll && link != null ? evidence(link, lastPollAt) : evidenceAt;
                if (link != null && flaw(link, shown) == null && profile.equals(link.optString("address"))
                        && link.optLong("reconnects") == recovery && linkIssue(link, false, at) == null
                        && recent(tap) && grant.allowed()) {
                    PyObject module = Python.getInstance().getModule("mailbox_api");
                    if (recent(tap) && grant.allowed()) {
                        asked[0] = true;  // From here on a request may have left the phone.
                        result = new JSONObject(module.callAttr("check", profile, sender, node,
                                cleanup, grant, more).toString());
                    }
                }
            } catch (Exception | LinkageError ignored) {
                // A transport exception may contain private addresses or payload data.
            }
            final JSONObject value = result;
            main.post(() -> {
                if (mailbox != grant) return;
                boolean current = grant.allowed() && listener == owner;
                grant.close();
                mailbox = null;
                mailboxResult = current ? value : null;
                mailboxOutcome++;
                // What the engine itself established outlives the consent. Only the follow-on actions end with it.
                mailboxNote = asked[0] ? MailboxText.summary(value, cleanup) : MailboxText.NOT_SENT;
                if (stopping) return;  // Only shutdown can clear busy in this case.
                busy = false;
                if (listener != null) listener.changed("mailbox");
                if (foreground) poll();
            });
        });
        return null;
    }

    /** Private sender. Share admission and cancellation with retrieval. Never queue a Direct send. */
    String deposit(Listener owner, long generation, String action, String profile,
                   String recipient, String node, String text, String marker,
                   java.util.function.BooleanSupplier review, double seconds,
                   java.util.function.Consumer<JSONObject> reply) {
        if (BuildConfig.DIRECT) return Ux.DIRECT_ONLY;
        String issue = unavailable(false);
        if (issue != null) return issue;
        if (mailboxNote != null || mailbox != null || composing || !foreground
                || owner == null || owner != listener || reply == null
                || !MailboxText.valid(profile, recipient, node) || !profile.equals(state.optString("address"))
                || generation != state.optLong("reconnects")) return "The session changed. Review again.";
        final boolean submit = "leave".equals(action) || "retry".equals(action);
        final boolean resolve = "resolve".equals(action);
        final boolean retryReview = "review_retry".equals(action);
        final boolean token = resolve || retryReview || "retry".equals(action);
        if (text == null || marker == null || !(submit || resolve || retryReview || "inspect".equals(action))
                || (token ? !marker.matches("[0-9a-f]{64}") : !marker.isEmpty())
                || ("leave".equals(action) ? text.trim().isEmpty() : !text.isEmpty()))
            return "Check the message and review again.";
        final long tap = android.os.SystemClock.elapsedRealtime();
        if (review == null || !review.getAsBoolean() || !(seconds > 0 && seconds <= 180))
            return "The approval ended. Review again.";
        final long until = tap + Math.min((long) (seconds * 1000), submit ? 180000L : 15000L);
        final JSONObject shown = state;
        final boolean afterPoll = polling;
        final long evidenceAt = checkedAt;
        MailboxGrant grant = new MailboxGrant(until, review);
        if (!grant.monitored()) {
            grant.close();
            return "Cannot monitor this Wi-Fi connection. Nothing submitted.";
        }
        mailbox = grant;
        busy = true;
        watchMailbox(grant);
        owner.changed("busy");
        worker.execute(() -> {
            JSONObject result = null;
            boolean invoked = false;
            try {
                JSONObject link = afterPoll ? lastPoll : shown;
                long at = afterPoll && link != null ? evidence(link, lastPollAt) : evidenceAt;
                if (link != null && flaw(link, shown) == null && profile.equals(link.optString("address"))
                        && link.optLong("reconnects") == generation && linkIssue(link, false, at) == null
                        && recent(tap) && grant.allowed()) {
                    PyObject bridge = Python.getInstance().getModule("mailbox_deposit");
                    if (recent(tap) && grant.allowed()) {
                        invoked = true;
                        double remaining = (until - android.os.SystemClock.elapsedRealtime()) / 1000.0;
                        result = new JSONObject(bridge.callAttr("dispatch", action, profile, recipient,
                                node, text, marker, grant, remaining).toString());
                    }
                }
            } catch (Exception | LinkageError ignored) {
                // Never expose transport errors, private text or addresses.
            }
            final boolean attempted = invoked;
            final JSONObject value = result;
            main.post(() -> {
                if (mailbox != grant) return;
                boolean current = grant.allowed() && listener == owner;
                grant.close();
                mailbox = null;
                if (!stopping) busy = false;
                if (submit || resolve) {
                    // The caller words the outcome for its own action and keeps it, even if its review is gone by now.
                    // An operation the engine never saw is known not to have happened.
                    mailboxResult = null;
                    reply.accept(attempted ? value : notStarted());
                } else if (foreground && listener == owner && !stopping) {
                    // Finish even a failed inspection. Never advance to a review on a stale response.
                    reply.accept(current ? value : null);
                } else {
                    mailboxOutcome++;
                    mailboxResult = null;
                    mailboxNote = "Review interrupted. Nothing submitted.";
                }
                if (stopping) return;
                if (listener != null) listener.changed("deposit");
                if (foreground) poll();
            });
        });
        return null;
    }

    /** What the engine answers when it refuses before doing anything. */
    private static JSONObject notStarted() {
        try {
            return new JSONObject("{\"status\":\"cancelled\",\"handed_over\":false}");
        } catch (Exception impossible) {
            return null;  // Read as unknown.
        }
    }

    // A confirmed Stop that waits for the status call already running, and what it still has to do first.
    private StopReview stopNext;
    private java.util.function.BooleanSupplier stopReady;
    // That status changed what the Stop question described. The question has to be asked again.
    boolean stopAgain;

    /**
     * A Stop the user confirmed on the question described. ready does what was chosen with it, such as keeping the
     * draft, and says whether Stop may follow. A status call already running can be recovering the radio, or about to
     * report the first message this phone could not save. Reconnect consent ends now, and shutdown follows its answer.
     */
    void stop(StopReview described, java.util.function.BooleanSupplier ready) {
        if (stopping || stopNext != null || (busy && !checkingMailbox())) return;
        if (!polling || checkingMailbox()) {
            if (ready.getAsBoolean()) stop();
            return;
        }
        reconnectChosen = false;  // The engine asks canReconnect at each step of a recovery.
        cancelBackgroundRetry();
        stopNext = described;
        stopReady = ready;
        busy = true;
        if (listener != null) listener.changed("busy");
    }

    boolean stopPending() { return stopNext != null; }

    private void finishStop() {
        StopReview described = stopNext;
        java.util.function.BooleanSupplier ready = stopReady;
        if (described == null) return;
        stopNext = null;
        stopReady = null;
        busy = false;
        if (!described.current(this)) stopAgain = true;
        else if (ready.getAsBoolean()) stop();
    }

    void stop() {
        if (stopping || (busy && !checkingMailbox())) return;
        typedCheck = typedMessage = null;
        cancelMailbox();
        stopping = true;
        cancelBackgroundRetry();
        cancelWatch();
        releaseCpu();
        reconnectChosen = false;
        wifi = null;
        if (state == null) {
            if (listener != null) listener.changed("exit");
            return;
        }
        invoke("shutdown");
    }

    private void invoke(String action, Object... args) {
        dispatch(action, 0, args);
    }

    private void dispatch(String action, long tappedAt, Object... args) {
        // The listening switch and the route lookup: judged like Send, and reported apart from it.
        final boolean peers = action.equals("set_discovery") || action.equals("request_peer_path");
        boolean act = action.equals("send") || action.equals("announce") || peers, afterPoll = polling && act;
        boolean cardRetry = action.equals("send") && args.length == 3 && !composing;
        long observedRecovery = afterPoll && state != null ? state.optLong("reconnects") : 0;
        // What enabled the control. The worker can first run after a sleep, when it proves nothing.
        final JSONObject shown = state;
        final long shownAt = checkedAt;
        if (action.equals("status")) polling = true;
        else if (peers) {
            // No Send or retry notice, lookup or receipt is touched. Only this feature's own note starts again.
            busy = true;
            peerNote = null;
            peerNoteFor = action.equals("request_peer_path") ? (String) args[0] : null;
            if (listener != null) listener.changed("busy");
        } else {
            busy = true;
            peerNote = null;
            if (!readingSaved) {
                error = null;
                earlier = closure;
            }
            pathPeer = pathNotice = null;
            retryInFlight = action.equals("send") && args.length == 3 ? (String) args[2] : null;
            pathCardId = cardRetry ? retryInFlight : null;
            lastPathKnown = false;
            if (listener != null) listener.changed("busy");
        }
        final long reviewedEpoch = setupEpoch;
        worker.execute(() -> {
            JSONObject response = null;
            boolean radio = "start_radio".equals(action), reached = false;
            boolean startup = radio || "prepare".equals(action) || "start".equals(action);
            try {
                // Python must start on this worker even if history is opened before the first session.
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                boolean history = "saved_messages".equals(action);
                if (!history && api == null) {
                    api = Python.getInstance().getModule("android_runtime").callAttr("engine");
                }
                PyObject module = api;
                if (history) {
                    // Importing android_runtime.engine or radio_runtime would also load RNS and LXMF.
                    module = Python.getInstance().getModule("messenger");
                } else if (startup || mode != TCP || "shutdown".equals(action)) {
                    module = Python.getInstance().getModule("radio_runtime");
                    if (radio && args[2] instanceof BluetoothDevice) {
                        port = BlePort.start(this, (BluetoothDevice) args[2], reconnectChosen,
                                () -> !stopping && reviewedEpoch == setupEpoch);
                        args[2] = port;
                    }
                }
                reached = startup;  // Python may now initialize the single-use RNS process.
                String refused = null;
                if (afterPoll) {
                    // The newest status must be this session's whole snapshot, like one accepted on the main thread.
                    if (lastPoll == null || flaw(lastPoll, shown) != null) refused = "Connection status is unknown.";
                    else if (lastPoll.optLong("reconnects") != observedRecovery) refused = "The radio session changed.";
                    else refused = linkIssue(lastPoll, action.equals("announce"), evidence(lastPoll, lastPollAt));
                    // A fresh poll can renew the link check, but cannot renew an old tap.
                    if (refused == null && !recent(tappedAt)) refused = "The request expired. Tap again.";
                } else if (act) {
                    // No status ran in between. Judge the link and the route again, here at dispatch.
                    refused = linkIssue(shown, action.equals("announce"), shownAt);
                }
                // A lookup transmits. It never runs for a tap that waited, or once Stop has begun.
                if (refused == null && peers && (stopping || !recent(tappedAt))) {
                    refused = stopping ? "Messenger is stopping." : "The request expired. Tap again.";
                }
                if (refused == null) {
                    String text = module.callAttr(action, args).toString();
                    response = new JSONObject(text);
                    if (response.has("history_rows") && repeatedNames(text, response)) response.put("history_rows", null);
                    // An explicit refusal carries its own restart/standby report. Otherwise
                    // startup may already own a radio. An unusable success must go through
                    // the same worker shutdown and port cleanup as a lost bridge response.
                    if (startup && !Boolean.FALSE.equals(response.opt("ok")) && flaw(response, null) != null) {
                        throw new IllegalStateException("Invalid startup snapshot");
                    }
                } else {
                    String reason = action.equals("send") ? "Message not sent. " + refused + (cardRetry ? "" : " Your draft is kept.")
                            : action.equals("request_peer_path") ? "Route not requested. " + refused
                            : peers ? "Listening not changed. " + refused : "Announce not requested. " + refused;
                    response = new JSONObject().put("ok", false).put("error", reason);
                }
            } catch (IOException e) {
                // Only predefined BlePort errors reach this branch.
                response = new JSONObject(java.util.Collections.singletonMap("error", e.getMessage()));
            } catch (Exception | LinkageError e) {
                // Keep private contents and connection settings out of logcat.
                response = null;
                if (reached) {
                    // A session may exist even if we couldn't decode its reply.
                    try {
                        Python.getInstance().getModule("radio_runtime").callAttr("shutdown");
                    } catch (Exception | LinkageError ignored) {
                        // Keep the unconfirmed standby warning.
                    }
                }
            } finally {
                if (action.equals("status")) {
                    lastPoll = response;
                    lastPollAt = android.os.SystemClock.elapsedRealtime();
                }
                if ("shutdown".equals(action) || (radio && (response == null || !response.optBoolean("ok")))) {
                    if (port != null) port.close();
                    port = null;
                    reconnectDevice = null;
                }
            }
            final JSONObject value = response;
            final boolean enteredStartup = reached;
            // Taken here: the callback itself can be delivered long after a sleep.
            final long received = android.os.SystemClock.elapsedRealtime();
            main.post(() -> accept(action, value, enteredStartup, received, cardRetry));
        });
    }

    private boolean pathCardCurrent() {
        org.json.JSONArray rows = state == null ? null : state.optJSONArray("messages");
        for (int i = rows == null ? -1 : rows.length() - 1; i >= 0; i--) {
            JSONObject row = rows.optJSONObject(i);
            if (row != null && pathCardId.equals(row.optString("id")) && row.optBoolean("outgoing")
                    && pathPeer.equals(row.optString("peer"))) {
                return pathCardId.equals(retryTarget(pathPeer, row.optString("text")));
            }
        }
        return false;
    }

    private void updatePathNotice(JSONObject value) {
        if (pathPeer == null) return;
        boolean pathCard = pathCardId != null;
        // Avoid overwriting an independent warning or referring to an edited destination.
        if (error != pathNotice || composing == pathCard || (!pathCard && !pathPeer.equals(Ux.address(recipient)))) {
            if (error == pathNotice) error = null;
            pathPeer = pathNotice = null;
            return;
        }
        if (pathCard && !pathCardCurrent()) {
            error = "Retry not submitted. The original message or its status changed. Check your inbox.";
            pathPeer = pathNotice = pathCardId = null;
            return;
        }
        // The first status after a sleep carries an old link check. Judge a found path by the next current one.
        if (lastPathKnown && state.optBoolean("connected") && !recent(checkedAt)) return;
        String refused = pathCard ? "Retry not submitted. " : "Text not submitted. ";
        long elapsed = android.os.SystemClock.elapsedRealtime() - pathStarted;
        if (elapsed < 0 || elapsed >= 30000 || !pathPeer.equals(value.optString("path_peer"))) {
            // The engine stops reporting a lookup after 30 seconds, whether or not it found the path.
            error = refused + (!lastPathKnown || !linkCurrent()
                    ? (pathCard ? "Check the address and the original message’s status."
                        : "Check the address and try again when the recipient is online.")
                    : "A path was found earlier for this request. " + (pathCard
                        ? "Check the message’s status before retrying."
                        : "Review the address and tap Send message."));
            pathPeer = pathNotice = null;
            return;
        }
        String result = value.optString("path_state");
        lastPathKnown = "known".equals(result) && linkCurrent();
        if (lastPathKnown) {
            pathNotice = "Path found for the last request. " + refused
                    + (pathCard ? "Tap the message again to review it." : "Review the address and tap Send message.");
        } else if ("invalid".equals(result)) {
            pathNotice = refused + "Check the recipient’s LXMF delivery address.";
        } else {
            pathNotice = "Path requested. " + refused + "Waiting for a route to the recipient.";
        }
        error = pathNotice;
    }

    private void accept(String action, JSONObject value, boolean enteredStartup, long received, boolean cardRetry) {
        String retry = retryInFlight;
        if (action.equals("send")) retryInFlight = null;
        if (action.equals("status")) polling = false;
        else busy = false;
        String problem = value == null
                ? (enteredStartup ? "Messenger could not confirm startup." : action.equals("send")
                    ? "Send result unknown. Check your inbox before resending. A second send could create a duplicate."
                    : "The message engine could not complete this action. Close the app and try again.")
                : value.optBoolean("ok") ? null : value.optString("error", "The request failed.");
        if ("saved_messages".equals(action)) {
            readingSaved = false;
            saved = problem == null ? value.optJSONArray("messages") : null;
            if (!validRows(saved)) saved = null;
            savedProblem = saved == null ? (problem == null ? "Could not load saved messages." : problem) : null;
            if (listener != null) listener.changed(action);
            return;
        }
        if (value != null && (problem != null || action.equals("shutdown"))) {
            Object history = value.opt("history");
            problem = action.equals("start_radio") ? Ux.startHistoryProblem(history, problem)
                    : Ux.historyProblem(history, problem);
        }
        // A successful submission can still carry a broken snapshot. Keep its send outcome
        // separate, but never continue to authorize actions from an older snapshot.
        String snapshotProblem = null;
        boolean warnedSend = action.equals("send") && problem == null && value.opt("warning") instanceof String
                && !value.optString("warning").isEmpty();
        // The warning accepts the message. Only the engine's own word makes the rows beside it saved.
        boolean unsure = warnedSend && !"saved".equals(value.opt("history"));
        if (warnedSend) handoffPending = true;
        if (unsure && state != null && trusted == null) trusted = state.optJSONArray("messages");
        if (value != null && !action.equals("shutdown")) {
            if (problem == null) snapshotProblem = flaw(value, state);
            if (problem == null && snapshotProblem == null && state != null && (historyRisk || handoffPending)
                    && !coherentRows(value.optJSONArray("messages"), historyRisk)) snapshotProblem = INCOMPLETE;
            // A broken snapshot does not hide what the reply says about storage.
            if (snapshotProblem == INCOMPLETE) snapshotProblem = Ux.historyProblem(value.opt("history"), INCOMPLETE);
            observeIdentity(value, problem == null && snapshotProblem == null);
        }
        boolean live = state != null && !action.equals("shutdown");
        if (action.equals("status") || snapshotProblem != null || (live && Ux.historyAtRisk(problem))) {
            statusError = problem != null ? problem : snapshotProblem;
            statusComplete = false;
            if (live && !state.optBoolean("offline") && Ux.historyAtRisk(statusError)) historyRisk = true;
            boolean accepted = action.equals("send") && problem == null;
            org.json.JSONArray rows = live && (accepted || action.equals("status")) ? unsavedRows(value, accepted) : null;
            if (rows != null) {
                if (accepted) trackSends(value, true, retry);
                unsaved = rows;
                countIncoming(rows);
            }
            markRows(rows == null ? null : value);
        }
        boolean peers = action.equals("set_discovery") || action.equals("request_peer_path");
        // A route observation never becomes a Send notice. A storage problem is the status line's, as for every reply.
        if (peers) peerNote = problem;
        else if (!action.equals("status")) error = problem;
        // Why this Send was refused stays true after saving works again. The storage warning does not.
        if (action.equals("send") && problem != null && value != null && !Ux.historyAtRisk(value.optString("error"))) {
            error = value.optString("error", problem);
        }
        if (action.equals("shutdown")) {
            // Even a failed history flush is terminal for the RNS singleton.
            // Keep Stop latched and allow the user to acknowledge before exit.
            boolean standby = value != null && value.optBoolean("standby_confirmed");
            stopWarning = Ux.stopWarning(mode != TCP && !state.optBoolean("offline"), standby,
                    Ux.cleanupProblem(problem, value != null && "failed".equals(value.opt("cleanup"))));
            // The app closes next. A mailbox outcome nobody has acknowledged is shown first.
            if (!BuildConfig.DIRECT && mailboxNote != null) {
                stopWarning = (stopWarning == null ? "" : stopWarning + "\n\n") + "Last mailbox check: " + mailboxNote;
            }
            boolean[] open = openSession();
            closure = stopWarning == null || open == null ? null
                    : new boolean[]{open[0] && !standby, false, open[2], false, true,
                            // An earlier failure stands until a Stop reports success. This Stop saved
                            // nothing for a session before this one.
                            Ux.historyAtRisk(problem) || (open[5] && problem != null) || earlierRisk()};
            pendingSends = java.util.Collections.emptySet();
            state = null;
            unsaved = trusted = null;
            markRows(null);
            historyRisk = false;
            handoffPending = false;
            // Not before: leaving the screen during shutdown must not let Android end it early.
            endBackground(null);
        } else if (problem != null) {
            if (action.equals("start_radio")) {
                reconnectChosen = false;
                wifi = null;
            }
            if (action.equals("send") && value != null && value.has("path_peer")) {
                pathPeer = value.optString("path_peer");
                pathStarted = received;
                pathNotice = error;
                updatePathNotice(value);
            }
            // A missing bridge response after dispatch cannot prove a safe retry.
            if (!cardRetry && action.equals("send") && (value == null || !value.has("ok"))) {
                draftRecipient.lostSendReply();
            }
            if (enteredStartup) restartRequired = value == null || value.optBoolean("restart_required", true);
            if (action.equals("start_radio")) {
                error = Ux.startFailure(problem, enteredStartup, value != null && value.has("restart_required"));
                if (Ux.radioLeftOff(error)) closure = earlier;
            }
            // This start read or saved nothing for the session before it. Its warning is still unread.
            if (state == null && closure != null && closureNotice != null) error += "\n\n" + closureNotice;
        } else {
            // A second press during the same pending stamp must not restart the clock.
            boolean pendingBefore = state != null && "pending".equals(state.optString("destination_stamp"));
            // The same rule for a Send or Announce reply: only this session's snapshot becomes the state on screen.
            if (snapshotProblem == null) {
                trackSends(value, action.equals("send"), retry);
                // The new session's list can lack what the earlier one showed.
                if (state == null && earlierRisk()) error = Ux.EARLIER_HISTORY;
                else if (Ux.historyAtRisk(error)) error = null;
                state = value;
                checkedAt = evidence(value, received);
                unsaved = null;
                if (!unsure) trusted = null;
                markRows(null);
                historyRisk = false;
                countIncoming(value.optJSONArray("messages"));
                handoffPending = warnedSend;
                statusError = warnedSend ? value.optString("warning") : null;
                statusComplete = !warnedSend;
                if (action.equals("status")) updatePathNotice(value);
            }
            if (mode == TCP && ((action.equals("announce") && tcpAnnounceAt < 0)
                    || (tcpAnnounceAt >= 0 && !pendingBefore && "pending".equals(value.optString("destination_stamp"))))) {
                tcpAnnounceAt = android.os.SystemClock.elapsedRealtime();
            }
            if (action.equals("send")) {
                // A persisted submission may have reached LXMF even if the final refresh failed.
                // Show its history and warning together, never leave it primed for another tap.
                error = value.optString("warning", null);
                if (!cardRetry) {
                    draft = recipient = "";
                    draftRecipient.clear();
                    composing = false;
                    anchor = null;  // Return to the newest rows, including the queued message.
                }
            }
        }
        if (action.equals("send")) sendReport = pathPeer == null ? error : null;
        markRisk();
        // Retries while away need a known, retrying link. Say why the grant ended.
        if (statusError != null) endRetry("Connection status was unknown.");
        else if (state != null && !state.optBoolean("connected") && !state.optBoolean("reconnecting")) {
            endRetry("The radio link state was incomplete.");  // A finished session replaces this below.
        }
        if (ended()) wifi = null;
        // A finished session owns no service. A pending Stop keeps it until shutdown returns.
        if (keepRunning && !stopping && ended()) endBackground("The radio session ended.");
        if (checkAfterAccess && !busy && !polling) {
            checkAfterAccess = false;
            if (backgroundRetry != null && !stopping && !wifiBlocked() && checkAccess()) poll();
        }
        if (action.equals("status")) finishStop();
        if (listener != null) listener.changed(action);
    }
}
