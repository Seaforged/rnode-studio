package org.seaforged.rnode.messenger;

import android.app.Activity;
import android.app.AlertDialog;
import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.pm.PackageManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.SharedPreferences;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.Editable;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.text.format.DateFormat;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import java.io.InputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.ArrayList;
import org.json.JSONArray;
import org.json.JSONObject;

/** A foreground LXMF inbox. No implicit endpoint, account discovery or auto-announce. */
public final class MainActivity extends Activity implements MessengerHost.Listener {
    private static final int BG=0xff091722, CARD=0xff142a3b, SENT=0xff123b3c, INK=0xffedf7fc,
            MUTED=0xffacc3d2, MINT=0xff64e6c8, ALERT=0xffffbb98, EDGE=0xff355568;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable tick = new Runnable() {
        public void run() {
            app.poll();
            // No reply repaints while the worker is blocked. Let the shown link state age here.
            // The preparation screen ages its display hold the same way.
            if (screen == 3 || waitingSince >= 0 || shownCurrent != app.linkCurrent()) changed("link");
            main.postDelayed(this, 2000);
        }
    };
    // The link state last painted, and since when this screen has waited for a current check.
    private boolean shownCurrent;
    private long waitingSince = -1;
    // When this screen last came to the front. A status older than that is not yet a silence.
    private long resumedAt;
    private MessengerHost app;
    private LinearLayout root;
    private TextView error, connection, verify, stamp;
    private ScrollView editorWarning, editorScroll;
    private Bundle editorPosition;
    private AlertDialog senderDialog, changeDialog, reconnectDialog, checklistDialog, pickerDialog, noticesDialog;
    private AlertDialog announceDialog, sendDialog, backgroundDialog, wifiDialog, detailsDialog;
    private AlertDialog cardRetryDialog;
    private MessengerHost.CardRetry cardRetry;
    // Set while sendDialog asks about a retry. Null for its other questions.
    private MessengerHost.CardRetry draftRetry;
    // The connection the open Wi-Fi approval names.
    private WifiRoute wifiShown;
    private LinearLayout senderList;
    private TextView sendersChanged;
    private final ArrayList<String> shownSenderIds = new ArrayList<>();
    // Discovered peers: the list, its frozen rows, and the one question a route lookup asks.
    private AlertDialog peerDialog, routeDialog;
    private MessengerHost.RouteReview routeReview;
    private LinearLayout peerRows;
    private TextView peersChanged, routeLine;
    private final ArrayList<String> shownPeers = new ArrayList<>();
    private Button discover, listen, route;
    private long peersShownAt;
    private Button action, announce, approve;
    private Button select, exit, savedButton;
    // A recreated Activity can receive the Nearby devices result before setup has been drawn.
    private Boolean nearbyResult;
    // Shown on setup and in the inbox only while a draft kept at an earlier Stop is on this phone.
    private Button kept;
    private DraftKeeper drafts;
    // The Stop or Kept draft dialog on screen, and the draft, stored file and session it described.
    private AlertDialog draftDialog;
    private DraftKeeper.Shown asked;
    private MessengerHost.StopReview stopReview;
    private TextView savedProblem;
    private SavedList history;
    private int historyFirst = -1, historyOffset;
    private static final int SAVED = 5;
    // Inbox: jump to the newest rows. Editor: back to the inbox, Stop after link loss, recent senders.
    private Button latest, back, halt, choose, reconnect;
    private long sendShownAt;
    // The notice setup last had in view, so a new one is brought into view once.
    private String noticed;
    private TextView review;
    private CheckBox permit;
    private Switch keep, backgroundRetry;
    private TextView powerHint;
    private Button batterySettings, mailboxButton, leaveButton;
    interface SenderPanel {
        boolean isOpen();
        void changed();
        void close();
    }
    private SenderPanel senderPanel;
    private MailboxPanel mailboxPanel;
    private AlertDialog mailboxNotice;
    private final ArrayList<View> inputs = new ArrayList<>();
    private final java.util.Map<String, EditText> fields = new java.util.HashMap<>();
    private EditText recipient, body;
    private InboxList list;
    private InboxAdapter adapter;
    private String rendered;
    private AlertDialog stopWarning;
    private int screen = -1;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        app = (MessengerHost) getApplication();
        drafts = new DraftKeeper(getNoBackupFilesDir());
        if (b != null && app.saved != null) {
            historyFirst = b.getInt("historyFirst", -1);
            historyOffset = b.getInt("historyOffset");
        }
        if (b != null && b.getBoolean("session"))
            app.closedEarly(b.getBoolean("radio"), b.getBoolean("draft"), b.getBoolean("sent"),
                    b.getBoolean("starting"), b.getBoolean("stopped"), b.getBoolean("storage"));
        app.restoreRisk();
        if (b != null && app.composing) editorPosition = b.getBundle("editorPosition");
        root = column();
        root.setBackgroundColor(BG);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, insets) -> {
                android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() |
                        WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return insets;
            });
        }
        setContentView(root);
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::handleBack);
        }
    }

    @Override protected void onResume() {
        super.onResume();
        app.listener = this;
        app.foreground = true;
        // Notifications can be blocked while the service runs. The option never continues without them.
        app.checkAccess();
        waitingSince = -1;  // Time away is not time spent waiting for a check.
        resumedAt = android.os.SystemClock.elapsedRealtime();
        changed("resume");
        if (nearbyResult != null) picker();
        main.post(tick);
    }

    @Override protected void onPause() {
        closePeers();
        main.removeCallbacks(tick);
        // Nothing checks the stamp while paused. A window that stays visible must not hold the display on.
        if (stamp != null) stamp.setKeepScreenOn(false);
        root.setKeepScreenOn(false);
        // Keep, Resume and Remove are never left to be tapped after a pause or by a recreated Activity.
        closeDraftDialog();
        if (senderDialog != null) senderDialog.dismiss();
        senderDialog = null;
        senderList = null;
        sendersChanged = null;
        shownSenderIds.clear();
        if (changeDialog != null) changeDialog.dismiss();
        changeDialog = null;
        if (pickerDialog != null) {
            pickerDialog.dismiss();
            pickerDialog = null;
        }
        if (senderPanel != null) { senderPanel.close(); senderPanel = null; }
        if (mailboxPanel != null) mailboxPanel.interrupt("you left the screen");
        // The outcome itself stays with the host and is shown again on return.
        if (mailboxNotice != null) {
            mailboxNotice.dismiss();
            mailboxNotice = null;
        }
        if (announceDialog != null) {
            announceDialog.dismiss();
            announceDialog = null;
        }
        if (sendDialog != null) {
            sendDialog.dismiss();
            sendDialog = null;
        }
        closeCardRetry();
        if (app.listener == this) {
            // Rotation is not leaving. An approved Bluetooth start continues under the next Activity.
            if (isChangingConfigurations()) app.foreground = false;
            else app.pauseSetup();
            app.listener = null;
            // While paused the host rechecks notification access itself. It never calls the engine.
            app.watchAccess();
        }
        if (reconnectDialog != null) {
            reconnectDialog.dismiss();
            reconnectDialog = null;
            if (permit != null) permit.setChecked(false);
        }
        if (backgroundDialog != null) {
            backgroundDialog.dismiss();
            backgroundDialog = null;
        }
        if (wifiDialog != null) {
            wifiDialog.dismiss();
            wifiDialog = null;
        }
        // Its counters and link times are one snapshot. Never leave one to be read after a sleep.
        if (detailsDialog != null) {
            detailsDialog.dismiss();
            detailsDialog = null;
        }
        super.onPause();
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        // Only view positions and flags. The profile's draft and recipient stay in process memory.
        boolean[] open = app.openSession();
        if (open != null) {
            state.putBoolean("session", true);
            state.putBoolean("radio", open[0]);
            state.putBoolean("draft", open[1]);
            state.putBoolean("sent", open[2]);
            state.putBoolean("starting", open[3]);
            state.putBoolean("stopped", open[4]);
            state.putBoolean("storage", open[5]);
        }
        if (screen == SAVED && history != null && history.readingOlder()) {
            state.putInt("historyFirst", history.getFirstVisiblePosition());
            state.putInt("historyOffset", history.getChildAt(0).getTop() - history.getPaddingTop());
        }
        if (screen != 2 || !app.composing || editorScroll == null) return;
        Bundle pos = new Bundle();
        pos.putInt("scroll", editorScroll.getScrollY());
        EditText field = body.hasFocus() ? body : recipient.hasFocus() ? recipient : null;
        if (field != null) {
            pos.putInt("field", field == body ? 2 : 1);
            pos.putInt("start", field.getSelectionStart());
            pos.putInt("end", field.getSelectionEnd());
            pos.putInt("offset", field.getTop() - editorScroll.getScrollY());
        }
        state.putBundle("editorPosition", pos);
    }

    @Override public void onBackPressed() {
        handleBack();
    }

    private void handleBack() {
        if (app.busy || app.stopping) { toast("Wait for the current operation to finish."); return; }
        if (app.saved != null) {
            app.saved = null;
            changed("setup");
        } else if (app.composing) showInbox();
        else if (app.restartRequired || (app.state != null && app.state.optBoolean("offline"))) app.stop();
        else if (app.state != null) confirmStop();
        else finish();
    }

    @Override public void changed(String event) {
        if (isFinishing()) return;
        // Stop leaves nothing of the list or the route question to tap.
        if (app.stopping) closePeers();
        if (senderPanel != null) {
            senderPanel.changed();
            if (!senderPanel.isOpen()) senderPanel = null;
        }
        if (mailboxPanel != null) {
            if (!mailboxPanel.current()) mailboxPanel.interrupt("the connection changed");
            else if (event.equals("mailbox")) mailboxPanel.result();
        }
        if (!BuildConfig.DIRECT && mailboxPanel == null && senderPanel == null && mailboxNotice == null && app.mailboxNote != null && !app.stopping
                && app.listener == this && app.foreground) {
            // The check outlived the panel that started it. Its outcome waits here until it is acknowledged.
            long outcome = app.mailboxOutcome;
            mailboxNotice = new AlertDialog.Builder(this).setTitle("Mailbox result").setMessage(app.mailboxNote)
                    .setCancelable(false)
                    .setPositiveButton("OK",(d,w) -> {
                        if (d == mailboxNotice && !isFinishing()) app.acknowledgeMailbox(this, outcome);
                    }).show();
            mailboxNotice.setOnDismissListener(d -> { if (d == mailboxNotice) mailboxNotice = null; });
        }
        // An approved mailbox operation runs for up to three minutes and ends if the display sleeps.
        root.setKeepScreenOn(app.mailboxHold());
        String announceIssue = app.unavailable(true);
        if (cardRetryDialog != null && (screen != 1 || !cardRetry.current(app))) {
            closeCardRetry();
            toast("Retry closed. Check the message and connection.");
        }
        if (sendDialog != null && draftRetry != null && !draftRetry.current(app)) {
            sendDialog.dismiss();
            sendDialog = null;
            toast("Retry closed. Your draft is kept. Check the message and connection.");
        }
        if (announceDialog != null && announceIssue != null) {
            announceDialog.dismiss();
            announceDialog = null;
            toast("Announce not requested. " + announceIssue);
        }
        if (stopReview != null && !stopReview.current(app)) {
            closeDraftDialog();
            toast("Message history changed. Review the inbox before stopping.");
        }
        if (asked != null && !drafts.current(app, asked)) {
            closeDraftDialog();
            toast("Closed: the draft, the kept draft or the connection changed. Nothing was stored, resumed or removed.");
        }
        if (event.equals("busy") && app.stopPending()) toast("Stopping after the current status check. Automatic reconnect is off.");
        if (app.stopAgain && !app.busy && !app.stopping && draftDialog == null && app.listener == this && app.foreground) {
            app.stopAgain = false;
            toast("Not stopped yet. The status changed. Automatic reconnect is off.");
            confirmStop();
        }
        if (app.stopping && !app.busy) {
            // RNS cannot be restarted in the same process. Close only our own
            // application process on explicit Stop, after the worker returns.
            if (app.stopWarning != null) {
                if (stopWarning == null) {
                    long shownAt = android.os.SystemClock.elapsedRealtime();
                    stopWarning = new AlertDialog.Builder(this)
                            .setTitle("Before closing Messenger")
                            .setMessage(app.stopWarning)
                            .setCancelable(false).setPositiveButton("Close app",(d,w) -> {
                                if (read(shownAt, "Read this first.")) exitProcess();
                                else {
                                    stopWarning = null;  // This tap closes the dialog. Show the unread text again.
                                    changed("exit");
                                }
                            }).show();
                }
            } else exitProcess();
            return;
        }
        int next = app.saved != null ? SAVED : app.restartRequired ? 4 : app.state == null ? 0
                : app.state.optBoolean("offline") ? 3 : app.composing ? 2 : 1;
        boolean built = next != screen;
        if (next != screen) {
            if (next != 2 || editorPosition == null) hideKeyboard();
            screen = next;
            // The list and its question belong to the editor that opened them.
            if (senderDialog != null) senderDialog.dismiss();
            if (changeDialog != null) changeDialog.dismiss();
            closePeers();
            root.removeAllViews();
            inputs.clear();
            fields.clear();
            permit = null;
            keep = backgroundRetry = null;
            powerHint = null;
            batterySettings = mailboxButton = leaveButton = null;
            exit = select = savedButton = kept = null;
            savedProblem = null;
            history = null;
            error = connection = verify = stamp = null;
            approve = null;
            editorWarning = editorScroll = null;
            recipient = body = null;
            announce = null;
            latest = back = halt = choose = reconnect = null;
            review = null;
            discover = route = null;
            routeLine = null;
            if (screen == SAVED) savedMessages();
            else if (screen == 0) setup();
            else if (screen == 1) inbox();
            else if (screen == 3) preparation();
            else if (screen == 4) restartRequired();
            else compose();
            editorPosition = null;
            historyFirst = -1;
        }
        if (screen == SAVED) return;
        String issue = app.statusError != null ? app.statusIssue() : app.error;
        if (screen == 0 && app.setupIssue != null) issue = issue == null ? app.setupIssue : app.setupIssue + "\n\n" + issue;
        boolean reconnecting = app.mode != MessengerHost.TCP && app.state != null
                && app.state.optBoolean("reconnecting");
        boolean lost = screen != 3 && app.mode != MessengerHost.TCP && app.state != null
                && (reconnecting || !app.state.optBoolean("connected"));
        // Android reports a rejoined network as a new connection. Only a tap here lets a retry use it.
        WifiRoute resume = lost && reconnecting ? app.wifiResume() : null;
        String over = screen == 3 ? null : app.endedReason();
        approve.setVisibility(resume != null && resume.network != null ? View.VISIBLE : View.GONE);
        // The dialog never outlives the connection it shows. Why it closed is said, and nothing is swapped in.
        String stale = wifiDialog == null ? null : WifiRoute.stale(wifiShown, resume);
        if (stale != null) {
            wifiDialog.dismiss();
            wifiDialog = null;
            toast(stale);
        }
        if (lost) {
            String steps;
            if (over != null) {
                steps = Ux.sessionEnded(over);
            } else if (app.wifiBlocked()) {
                steps = "Android paused Wi-Fi access. Waiting for the approved connection. Tap Stop to cancel.";
            } else if (resume != null) {
                steps = "Reconnect is waiting. The approved Wi-Fi connection is gone. "
                        + (resume.network == null ? resume.problem : "Check that " + resume.label
                        + " is your RNode’s network, then tap Approve Wi-Fi network.")
                        + " Retries end 2 minutes after the loss. Tap Stop to cancel.";
            } else if (reconnecting) {
                steps = "Reconnecting… " + (app.retryInBackground() ? "" : "Keep Messenger open. ")
                        + (app.mode == MessengerHost.BLE ? "Keep the paired RNode in range with Bluetooth on."
                        : "Stay on the approved Wi-Fi network.") + " Tap Stop to cancel.";
            } else {
                String reason = app.state.optString("reconnect_error", "");
                // A status without the retry field proves no ending. It keeps the short words.
                steps = (reason.isEmpty() ? "Radio link lost." : reason) + " Check standby on the board. "
                        + "Tap Stop and reopen Messenger to reconnect. The radio will not restart automatically.";
            }
            if (!app.draft.isEmpty()) steps += " Your draft stays in memory until you tap Stop, which asks whether to keep or discard it.";
            issue = issue == null ? steps : steps + "\n\n" + issue;
        }
        if (app.retryNote != null) issue = issue == null ? app.retryNote : issue + "\n\n" + app.retryNote;
        // Connected by a status whose link check is old: a snapshot from before a sleep, a pause or a blocked worker.
        boolean claimed = !reconnecting && app.statusError == null && app.state != null
                && app.state.optBoolean("connected") && !app.state.optBoolean("offline");
        boolean ready = claimed && app.linkCurrent();
        shownCurrent = app.linkCurrent();
        long now = android.os.SystemClock.elapsedRealtime();
        boolean overdue = false;
        // An operation in flight brings its own status. Say nothing until it returns.
        if (!claimed || ready || app.busy) waitingSince = -1;
        else {
            if (waitingSince < 0) waitingSince = now;
            // Ten seconds: longer than the engine needs to notice a dead link by itself.
            overdue = now - waitingSince >= 10000;
            String wait = (app.wifiBlocked() ? "Android paused Wi-Fi access. Waiting for the approved connection."
                    : app.wifiGone() ? Ux.routeWait(overdue)
                    : Ux.linkWait(app.mode == MessengerHost.TCP, app.linkAgeSeconds(), overdue))
                    + (app.draft.isEmpty() ? "" : " Your draft is kept.");
            issue = issue == null ? wait : wait + "\n\n" + issue;
        }
        String sendIssue = screen == 2 ? app.unavailable(false) : null;
        if (sendDialog != null && (screen != 2 || sendIssue != null)) {
            sendDialog.dismiss();
            sendDialog = null;
        }
        if (sendIssue != null && !lost && (!claimed || ready) && app.statusError == null && !app.busy && !app.stopping) {
            String why = "Send unavailable. " + sendIssue + (app.draft.isEmpty() ? "" : " Your draft is kept.");
            issue = issue == null ? why : why + "\n\n" + issue;
        }
        error.setVisibility(issue == null ? View.GONE : View.VISIBLE);
        if (editorWarning != null) editorWarning.setVisibility(error.getVisibility());
        String issueText = issue == null ? "" : issue;
        if (!TextUtils.equals(error.getText(), issueText)) {
            error.setText(issueText);
            if (editorWarning != null) editorWarning.scrollTo(0, 0);
        }
        if (screen == 0) {
            // A start that ended leaves its reason above the button that was tapped, often outside a low window.
            if (!built && !app.busy && app.error != null && app.error != noticed)
                placeNotice((LinearLayout) error.getParent(), false);
            noticed = app.busy ? null : app.error;
        }
        if (connection != null) {
            String link = ready ? "Online" : app.statusError != null ? "Unknown" : claimed ? "Checking"
                    : app.mode == MessengerHost.TCP ? "Connecting" : "Offline";
            String label = (ready ? "●  " : "○  ") + link;
            if (!TextUtils.equals(connection.getText(), label)) {
                connection.setText(label);
                connection.setContentDescription("Connection: " + link);
            }
            connection.setTextColor(ready ? MINT : ALERT);
        }
        if (verify != null) {
            long expired = app.state.optLong("expired_unverified");
            String note = Ux.verification(app.state.optLong("pending_verification"), expired);
            verify.setVisibility(note == null ? View.GONE : View.VISIBLE);
            String notice = note == null ? "" : note;
            if (!TextUtils.equals(verify.getText(), notice)) verify.setText(notice);
            verify.setTextColor(expired > 0 ? ALERT : MUTED);
        }
        boolean canAct = !app.busy && !app.stopping;
        if (mailboxButton != null) enable(mailboxButton, app.unavailable(false) == null);
        if (leaveButton != null) enable(leaveButton, app.unavailable(false) == null);
        enable(action, screen == 2 ? sendIssue == null : canAct);
        if (stamp != null && screen == 1 && app.mode == MessengerHost.TCP) {
            String state = app.state.optString("destination_stamp");
            String note = "";
            if (app.tcpAnnounceAt >= 0 && app.statusError == null) {
                if ("pending".equals(state)) {
                    long wait = (android.os.SystemClock.elapsedRealtime() - app.tcpAnnounceAt) / 1000;
                    note = "Local stamp pending · " + wait + " s. First use can take several minutes.";
                } else if ("ready".equals(state)) {
                    note = "Local stamp ready. Ask your contact to confirm receipt.";
                }
            }
            stamp.setVisibility(note.isEmpty() ? View.GONE : View.VISIBLE);
            if (!TextUtils.equals(stamp.getText(),note)) stamp.setText(note);
        } else if (stamp != null) {
            JSONObject s = app.state;
            String note = Ux.stampStatus(s.optString("stamp"), s.optLong("stamp_seconds"), screen == 3,
                    s.optLong("announce_writes"), s.optLong("tx_bytes"), s.optLong("rx_bytes"),
                    s.optBoolean("awaiting_write"), s.optBoolean("write_unconfirmed"));
            if (screen == 3) {
                // Minutes with nothing to tap: the display stays on for the wait and no longer. The count is
                // silent. The line that ends the wait is a polite live region, set before its text arrives.
                boolean working = app.statusError == null && !app.stopping && Ux.stampWorking(s.optString("stamp"));
                // A count nobody is updating is not progress. Time away is not time without an answer.
                boolean silent = app.stampSilent(resumedAt);
                if (app.statusError != null) note = "Stamp status unavailable.";
                else if (silent) note = Ux.STAMP_SILENT;
                stamp.setKeepScreenOn(app.stampHold());
                stamp.setAccessibilityLiveRegion(working && !silent ? View.ACCESSIBILITY_LIVE_REGION_NONE
                        : View.ACCESSIBILITY_LIVE_REGION_POLITE);
            }
            // The past, kept apart from the label above: a restored link is not an unbroken one.
            String past = screen == 1 && app.mode != MessengerHost.TCP
                    ? Ux.linkHistory(s.optLong("reconnects"), s.optLong("link_gap_ms"), over != null) : null;
            if (past != null) note += "\n" + past;
            if (!TextUtils.equals(stamp.getText(), note)) stamp.setText(note);
            stamp.setTextColor("failed".equals(s.optString("stamp")) || s.optBoolean("write_unconfirmed") ? ALERT : MUTED);
        }
        if (announce != null) enable(announce, announceIssue == null);
        if (keep != null) {
            keep.setChecked(app.keepRunning);
            String hint = app.powerHint();
            if (!TextUtils.equals(hint, powerHint.getText())) powerHint.setText(hint);
            powerHint.setTextColor(app.sleepWarning() ? ALERT : MUTED);
            batterySettings.setVisibility(app.sleepWarning() ? View.VISIBLE : View.GONE);
            // Switching off stays possible. Switching on follows the service's own rule.
            enable(keep, app.keepRunning ? !app.stopping : app.backgroundIssue() == null);
        }
        if (backgroundDialog != null && (screen != 1 || !app.canEnableBackgroundRetry())) {
            backgroundDialog.dismiss();
            backgroundDialog = null;
        }
        if (backgroundRetry != null) {
            backgroundRetry.setVisibility(app.keepRunning ? View.VISIBLE : View.GONE);
            backgroundRetry.setChecked(app.retryInBackground());
            enable(backgroundRetry, app.retryInBackground() || app.canEnableBackgroundRetry());
        }
        if (recipient != null) { recipient.setEnabled(canAct); body.setEnabled(canAct); }
        if (kept != null) {
            kept.setVisibility(drafts.stored() ? View.VISIBLE : View.GONE);
            enable(kept, canAct);
        }
        if (choose != null) {
            refreshSenders();
            enable(choose, canAct);
        }
        if (discover != null) refreshPeers(event);
        if (halt != null) {
            // The editor offers Stop once Send cannot come back by itself: a lost link, or no check in time.
            if (!lost && !overdue && halt.getVisibility() == View.VISIBLE)
                sendShownAt = android.os.SystemClock.elapsedRealtime();
            halt.setVisibility(lost || overdue ? View.VISIBLE : View.GONE);
            String stop = over != null ? Ux.RECONNECT : "Stop";
            if (!TextUtils.equals(halt.getText(), stop)) halt.setText(stop);
            action.setVisibility(lost || overdue ? View.GONE : View.VISIBLE);
            enable(halt, canAct);
        }
        if (reconnect != null) {
            // The way back to connection setup. It opens the Stop dialog and nothing else.
            reconnect.setVisibility(over != null ? View.VISIBLE : View.GONE);
            enable(reconnect, canAct);
        }
        if (back != null) {
            enable(back, canAct);
            int fresh = unseen();
            String label = fresh == 0 ? "‹  Inbox" : "‹  Inbox · " + fresh + " new";
            if (!TextUtils.equals(back.getText(), label)) {
                back.setText(label);
                back.setContentDescription(fresh == 0 ? "Back to inbox" : "Back to inbox. " + Ux.newMessages(fresh));
            }
        }
        if (screen == 0) {
            for (View view : inputs) view.setEnabled(canAct);
            if (app.busy) permit.setChecked(false);
            exit.setVisibility(!app.busy && app.error != null ? View.VISIBLE : View.GONE);
            savedButton.setText(app.readingSaved ? R.string.reading_saved : R.string.saved_messages);
            savedProblem.setVisibility(app.savedProblem == null ? View.GONE : View.VISIBLE);
            savedProblem.setText(app.savedProblem);
            action.setText(app.busy && !app.readingSaved ? "Starting…" : app.mode == MessengerHost.TCP ? "Connect" : "Start radio");
        }
        if (screen == 2) action.setText(app.busy ? "Sending…" : "Send message");
        if (screen == 1) refreshList();
        if (event.equals("announce") && app.error == null) toast("Announce requested");
    }

    private void exitProcess() {
        app.closed();
        finishAndRemoveTask();
        System.exit(0);
    }

    private void enable(View v, boolean on) {
        v.setEnabled(on);
        v.setAlpha(on ? 1f : .55f);
    }

    private EditText setting(LinearLayout form, String key, String label, String hint,
                             String fallback, boolean number) {
        // Never truncate an out-of-range number into an apparently valid RF value.
        EditText e = field(form, label, hint, 256);
        if (number) e.setInputType(InputType.TYPE_CLASS_NUMBER);
        else if (!key.equals("name")) {
            e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        }
        e.setText(app.input.getOrDefault(key, fallback));
        e.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s,int i,int n,int a) {}
            public void onTextChanged(CharSequence s,int i,int b,int n) {}
            public void afterTextChanged(Editable s) {
                if (permit != null) permit.setChecked(false);
                corrected(key);
            }
        });
        fields.put(key, e);
        inputs.add(e);
        return e;
    }

    @Override protected void onStop() {
        if (checklistDialog != null) checklistDialog.dismiss();
        // A list of paired boards read before a visit to Bluetooth settings is never chosen from afterwards.
        if (pickerDialog != null) pickerDialog.dismiss();
        pickerDialog = null;
        if (noticesDialog != null) noticesDialog.dismiss();
        for (String key : fields.keySet()) app.input.put(key, value(key));
        if (permit != null) permit.setChecked(false);
        // Left during a rotation, before this Activity was ever resumed.
        if (!app.foreground && !isChangingConfigurations()) app.pauseSetup();
        super.onStop();
    }

    private String value(String key) { return fields.get(key).getText().toString().trim(); }

    private int number(String key) {
        String s = value(key);
        return s.matches("[0-9]{1,9}") ? Integer.parseInt(s) : -1;
    }

    /** Keep a setup or Bluetooth problem on screen, across rotation, until the user changes what it names. */
    private void invalid(String key, String message) {
        app.setupIssue = message;
        app.setupKey = key;
        changed("problem");
        EditText field = fields.get(key);
        if (field != null) {
            field.setError(message);
            field.requestFocus();
        } else {
            hideKeyboard();
            reveal(error);
        }
    }

    private void corrected(String key) {
        if (key == null || !key.equals(app.setupKey)) return;
        EditText field = fields.get(key);
        if (field != null) field.setError(null);
        app.setupIssue = app.setupKey = null;
        changed("problem");
    }

    private void reveal(View view) {
        view.post(() -> view.requestRectangleOnScreen(new android.graphics.Rect(0, 0, view.getWidth(), view.getHeight())));
    }

    private boolean closurePlaced;

    /** Wait for the first measured frame. A posted rectangle can leave the last lines below
     * the window. Position once, so a scroll or a visit to Saved messages stays with the reader. */
    private void revealClosure(LinearLayout form) {
        if (closurePlaced) return;
        closurePlaced = true;
        placeNotice(form, true);
    }

    /** fresh: the form was just built. A reader who has scrolled it already is left alone. */
    private void placeNotice(LinearLayout form, boolean fresh) {
        ScrollView scroll = (ScrollView) form.getParent();
        TextView notice = error;
        String pending = app.error;
        root.getViewTreeObserver().addOnPreDrawListener(new ViewTreeObserver.OnPreDrawListener() {
            @Override public boolean onPreDraw() {
                root.getViewTreeObserver().removeOnPreDrawListener(this);
                if (app.listener != MainActivity.this || notice != error || !notice.isShown()
                        || app.error != pending || app.statusError != null || app.setupIssue != null
                        || (fresh && scroll.getScrollY() != 0)) return true;
                // The notice is a direct child of the form. For oversized text, start at line one.
                int margin = Math.max(0, scroll.getHeight() - notice.getHeight()) / 2;
                scroll.scrollTo(0, Math.max(0, notice.getTop() - margin));
                return true;
            }
        });
    }

    private void setup() {
        SharedPreferences saved = getSharedPreferences("settings", MODE_PRIVATE);
        LinearLayout form = form();
        add(form, text("SEAFORGED    /    LXMF", 12, MINT, true), 8);
        add(form, text("RNode Messenger", 28, INK, true), 8);
        add(form, text(Ux.BUILD_NOTE, 14, MUTED, false), 6);
        savedButton = button(getString(R.string.saved_messages), false, v -> {
            if (app.busy || app.stopping) return;
            for (String key : fields.keySet()) app.input.put(key, fields.get(key).getText().toString());
            hideKeyboard();
            app.readSaved();
        });
        add(form, savedButton, 14);
        inputs.add(savedButton);
        savedProblem = text("", 15, ALERT, false);
        savedProblem.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(form, savedProblem, 8);
        setting(form,"name","Display name","Name shared on announce",saved.getString("name",""),false);
        add(form, text("Connect through",14,MUTED,true), 16);
        RadioGroup choices = new RadioGroup(this);
        String[] modes = {"Reticulum TCP server", "RNode over Wi-Fi", "Paired RNode over Bluetooth LE"};
        for (String mode : modes) {
            RadioButton choice = new RadioButton(this);
            choice.setId(View.generateViewId());
            choice.setText(mode);
            choice.setTextColor(INK);
            choice.setMinHeight(dp(48));
            choice.setSaveEnabled(false);
            choices.addView(choice);
            inputs.add(choice);
        }
        add(form, choices, 3);
        // Text only, for the way to connect chosen above. It stores nothing and starts nothing.
        Button checklist = button("Setup checklist", false, v -> checklistDialog = new AlertDialog.Builder(this)
                .setTitle("Setup checklist").setMessage(Ux.setupChecklist(app.mode))
                .setPositiveButton("Close", null).show());
        inputs.add(checklist);
        add(form, checklist, 8);
        LinearLayout tcp = column(), wifi = column(), ble = column(), rf = column();
        for (LinearLayout section : new LinearLayout[]{tcp, wifi, ble, rf}) add(form,section,0);
        setting(tcp,"host","Reticulum server","Hostname or IP address",saved.getString("host",""),false);
        setting(tcp,"port","TCP port","Server listening port",saved.getString("port",""),true)
                .setImeOptions(EditorInfo.IME_ACTION_DONE);
        add(tcp,text("Use a trusted Reticulum TCP interface. Select Wi-Fi instead for a raw RNode KISS socket.",14,MUTED,false),12);
        setting(wifi,"radio","RNode address","Local IPv4 address","",false);
        add(wifi,text("Join the RNode network in Android settings first. Start radio shows the connected Wi-Fi network for you to approve. Use TCP port 7633 on a trusted network. The local radio control channel is unencrypted.",14,MUTED,false),12);
        add(ble,text("Pair the RNode in Android settings first. Disconnect other apps that use it.",14,MUTED,false),12);
        select = button(app.paired == null ? "Choose paired RNode" : app.pairedLabel,false,v -> picker());
        add(ble,select,10);
        inputs.add(select);
        Button prepare = button("Prepare offline", false, v -> {
            if (app.busy || app.stopping) return;
            String name = value("name");
            if (name.isEmpty() || name.getBytes(StandardCharsets.UTF_8).length > 48) {
                invalid("name","Enter a display name of up to 48 bytes."); return;
            }
            saved.edit().putString("name",name).apply();
            app.setupIssue = app.setupKey = null;
            hideKeyboard();
            app.prepare(name);
        });
        inputs.add(prepare);
        add(rf,prepare,10);
        add(rf,text("First time? Prepare your address stamp before starting the radio. This can take several minutes and uses battery. You can also prepare while connected.",14,MUTED,false),6);
        setting(rf,"freq","Frequency in Hz","Enter your permitted channel","",true);
        add(rf,text("Supported bands are 863–870 and 902–928 MHz. Match all values to the other radio.",14,MUTED,false),8);
        setting(rf,"bw","Bandwidth in Hz","125000, 250000 or 500000","125000",true);
        setting(rf,"sf","Spreading factor","7–12","7",true);
        setting(rf,"cr","Coding rate denominator (4/n)","5–8","5",true);
        setting(rf,"tx","Requested transmit power in dBm","13 or 14","13",true);
        permit = new CheckBox(this);
        permit.setText(R.string.permission_rf);
        permit.setTextColor(INK);
        permit.setMinHeight(dp(56));
        permit.setSaveEnabled(false);
        permit.setOnCheckedChangeListener((box, on) -> { if (on) corrected("permit"); });
        add(rf,permit,14);
        add(rf,text("Use an idle Heltec V4 running 1.86. Tap Stop before disconnecting. Verify standby on the board if the connection drops.",14,MUTED,false),10);
        inputs.add(permit);
        addError(form);
        action = button("Connect", true, v -> {
            if (app.busy || app.stopping || reconnectDialog != null) return;
            String name = value("name");
            if (name.isEmpty() || name.getBytes(StandardCharsets.UTF_8).length > 48) {
                invalid("name","Enter a display name of up to 48 bytes."); return;
            }
            for (String key : fields.keySet()) app.input.put(key,value(key));
            String h = value("host");
            if (app.mode == MessengerHost.TCP) {
                if (h.isEmpty()) { invalid("host","Enter the server address."); return; }
                int p=number("port");
                if (p<1 || p>65535) { invalid("port","Enter a port from 1 to 65535."); return; }
                saved.edit().putString("name",name).putString("host",h).putString("port",value("port")).apply();
                app.setupIssue = app.setupKey = null;
                hideKeyboard();
                app.start(h,p,name);
                return;
            }
            if (app.mode == MessengerHost.BLE && app.paired == null) {
                invalid("ble","Choose a paired RNode first."); return;
            }
            if (app.mode == MessengerHost.WIFI && !Ux.privateIpv4(value("radio"))) {
                // Checked here so an address error never reads like a radio failure.
                invalid("radio","Enter the RNode's private IPv4 address. It starts with 10, 172.16 to 172.31, or 192.168."); return;
            }
            int hz=number("freq"), bw=number("bw"), sf=number("sf"), cr=number("cr"), tx=number("tx");
            if (!((hz>=863000000 && hz<=870000000) || (hz>=902000000 && hz<=928000000))) {
                invalid("freq","Frequency must be 863000000–870000000 or 902000000–928000000 Hz."); return;
            }
            if (bw!=125000 && bw!=250000 && bw!=500000) { invalid("bw","Bandwidth must be 125000, 250000 or 500000 Hz."); return; }
            if (sf<7 || sf>12) { invalid("sf","Spreading factor must be 7–12."); return; }
            if (cr<5 || cr>8) { invalid("cr","Coding rate denominator must be 5–8."); return; }
            if (tx<13 || tx>14) { invalid("tx","Transmit power must be 13 or 14 dBm."); return; }
            if (!permit.isChecked()) { invalid("permit","Check the antenna and authorization box before starting."); return; }
            saved.edit().putString("name",name).apply();
            app.setupIssue = app.setupKey = null;
            hideKeyboard();
            chooseReconnect(name, hz, bw, sf, cr, tx);
        });
        add(form, action, 16);
        kept = button("Kept draft",false,v -> keptDraft());
        add(form, kept, 10);
        exit = button("Close Messenger",false,v->app.stop());
        add(form, exit, 10);
        choices.setOnCheckedChangeListener((group, checkedId) -> {
            int next = group.indexOfChild(group.findViewById(checkedId));
            // Rebuilding the form re-checks the same mode. Only a real change retires the problem.
            if (next != app.mode) corrected(app.setupKey);
            app.mode = next;
            permit.setChecked(false);
            tcp.setVisibility(app.mode == MessengerHost.TCP ? View.VISIBLE : View.GONE);
            wifi.setVisibility(app.mode == MessengerHost.WIFI ? View.VISIBLE : View.GONE);
            ble.setVisibility(app.mode == MessengerHost.BLE ? View.VISIBLE : View.GONE);
            rf.setVisibility(app.mode == MessengerHost.TCP ? View.GONE : View.VISIBLE);
            if (!app.busy) action.setText(app.mode == MessengerHost.TCP ? "Connect" : "Start radio");
        });
        choices.check(choices.getChildAt(app.mode).getId());
        add(form,text("Your identity and message history are stored on this device. Clearing app storage or uninstalling the app removes them. Keep the app open to receive messages.",14,MUTED,false),16);
        add(form,button("Open-source notices",false,v->notices()),16);
        if (app.setupIssue != null) {
            // After rotation the form starts at the top. Mark the field again and bring the message into view.
            EditText field = fields.get(app.setupKey);
            if (field != null) field.setError(app.setupIssue);
            reveal(error);
        } else if (app.hasClosureNotice()) revealClosure(form);
        else if (app.error != null) reveal(error);
    }

    private void chooseReconnect(String name, int hz, int bw, int sf, int cr, int tx) {
        int mode = app.mode;
        boolean ble = mode == MessengerHost.BLE;
        Object target = ble ? app.paired : value("radio");
        // The connection named in the dialog is the only one either button approves.
        WifiRoute route = ble ? null : WifiRoute.offer(this);
        if (route != null && route.network == null) { invalid("wifi", route.problem); return; }
        android.content.DialogInterface.OnClickListener start = (dialog, which) -> {
            // A queued tap must not start a session after Stop, rotation or cancellation.
            if (dialog != reconnectDialog || !reconnectDialog.isShowing() || app.listener != this
                    || isFinishing() || !app.foreground || app.stopping || mode != app.mode
                    || permit == null || !permit.isChecked()) return;
            String refused = route == null ? null : app.approveShownWifi(route);
            if (refused != null) { invalid("wifi", refused); return; }
            app.startRadio(name, target, hz, bw, sf, cr, tx, which == AlertDialog.BUTTON_POSITIVE);
        };
        String link = ble ? "Bluetooth" : "Wi-Fi";
        String check = ble ? "Allow reconnect also permits one retry if Bluetooth fails to open (133). "
                + "Messenger retries only the selected paired RNode and checks for the same board"
                : "Messenger checks for the same board";
        // Two boards can be paired. The one this tap starts is named where the choice is made.
        String network = ble ? "This starts the radio on " + app.pairedLabel + ".\n\n"
                : "Messenger will reach the RNode only through " + route.label
                + ". Check that this is the RNode’s network. If the phone leaves it, even to rejoin, "
                + "retries wait until you approve the new connection in Messenger.\n\n";
        String message = network + "Start the radio once, or allow automatic recovery if " + link + " drops while idle. "
                + check + " before restarting the radio, which may transmit again. "
                + Ux.RETRY_SCOPE + " Pending sends won’t resume.";
        // The platform footer can clip stacked buttons at large font sizes.
        // Scroll the entire choice together so even a short window can reach every action.
        ScrollView review = new ScrollView(this);
        review.setScrollbarFadingEnabled(false);
        review.setFocusableInTouchMode(true);
        review.setDescendantFocusability(ViewGroup.FOCUS_BEFORE_DESCENDANTS);
        LinearLayout content = column();
        content.setBackgroundColor(BG);
        content.setPadding(dp(20), dp(16), dp(20), dp(16));
        TextView title = text(ble ? "Reconnect this radio?" : "Use this Wi-Fi network?", 20, INK, true);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        add(content, title, 0);
        add(content, text(message, 16, INK, false), 12);
        review.addView(content, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        AlertDialog question = new AlertDialog.Builder(this)
                .setView(review)
                .setOnDismissListener(d -> { if (reconnectDialog == d) reconnectDialog = null; })
                .create();
        addQuestionButton(content, "Cancel", v -> question.cancel());
        addReconnectAction(content, "Connect once", v -> {
            start.onClick(question, AlertDialog.BUTTON_NEGATIVE);
            question.dismiss();
        });
        addReconnectAction(content, "Allow reconnect", v -> {
            start.onClick(question, AlertDialog.BUTTON_POSITIVE);
            question.dismiss();
        });
        reconnectDialog = question;
        question.show();
    }

    private void addReconnectAction(LinearLayout content, String label, View.OnClickListener handler) {
        // The question can open under a finger. The second tap of a double tap must not answer it unread.
        long shownAt = android.os.SystemClock.elapsedRealtime();
        addQuestionButton(content, label, v -> {
            if (Ux.justShown(shownAt, android.os.SystemClock.elapsedRealtime())) toast("Read the question, then tap again.");
            else handler.onClick(v);
        });
    }

    // Dismissing a question is safe immediately. Never delay the user's refusal.
    private void addQuestionButton(LinearLayout content, String label, View.OnClickListener handler) {
        Button action = button(label, false, handler);
        action.setSingleLine(false);
        action.setEllipsize(null);
        action.setMinimumHeight(dp(48));
        add(content, action, 8);
    }

    /** Resume a waiting retry on the one Wi-Fi connection shown. The retry window keeps running. */
    private void approveWifi() {
        WifiRoute offer = app.wifiResume();
        if (wifiDialog != null || offer == null || offer.network == null || app.listener != this) return;
        AlertDialog.Builder ask = new AlertDialog.Builder(this)
                .setOnDismissListener(dialog -> { if (dialog == wifiDialog) wifiDialog = null; });
        // The connection comes first, where it is read before any scrolling.
        LinearLayout content = reviewed(ask, "Use this Wi-Fi network?", offer.label
                + ".\n\nAndroid reports a new Wi-Fi connection. Messenger cannot tell "
                + "whether it is the same network. Approve only if your RNode is on it. Messenger then "
                + "checks for the same board before restarting the radio, which may transmit again. "
                + "Pending sends won’t resume.");
        AlertDialog question = ask.create();
        addQuestionButton(content, "Cancel", v -> question.cancel());
        addReconnectAction(content, "Approve", v -> {
            // One tap on the dialog still on screen, for the connection as it reads there. A poll may not have
            // seen a change yet, so the text is checked again here. The host then checks the connection itself.
            if (question != wifiDialog || !question.isShowing() || app.listener != this || isFinishing()) return;
            String refused = WifiRoute.stale(offer, app.wifiResume());
            if (refused == null) refused = app.approveShownWifi(offer);
            // A status call in flight refuses for a moment and checks nothing. The dialog still shows what
            // Android reports, so it stays for another tap. Nothing is approved without one.
            if (MessengerHost.WIFI_WAIT.equals(refused)) { toast(refused); return; }
            wifiDialog = null;
            question.dismiss();
            if (refused != null) toast(refused);
            changed("wifi");
        });
        wifiDialog = question;
        wifiShown = offer;
        question.show();
    }

    /**
     * The body of a question whose title, full text and every action scroll as one, like the start dialog.
     * Under a long text the platform footer keeps one stacked action in view and a sliver of the next.
     * Add the immediate dismissal first, followed by the guarded actions.
     */
    private LinearLayout reviewed(AlertDialog.Builder ask, String heading, String message) {
        ScrollView review = new ScrollView(this);
        review.setScrollbarFadingEnabled(false);
        review.setFocusableInTouchMode(true);
        review.setDescendantFocusability(ViewGroup.FOCUS_BEFORE_DESCENDANTS);
        LinearLayout content = column();
        content.setBackgroundColor(BG);
        content.setPadding(dp(20), dp(16), dp(20), dp(16));
        TextView title = text(heading, 20, INK, true);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        add(content, title, 0);
        add(content, text(message, 16, INK, false), 12);
        review.addView(content, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ask.setView(review);
        return content;
    }

    private void picker() {
        Boolean granted = nearbyResult;
        nearbyResult = null;
        if (app.listener != this || !app.foreground || isFinishing() || pickerDialog != null
                || app.busy || app.stopping || app.mode != MessengerHost.BLE || screen != 0 || select == null) return;
        if (Build.VERSION.SDK_INT >= 31 && (Boolean.FALSE.equals(granted)
                || checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED)) {
            // Only an explicit tap can ask. A revoked grant must never open a second permission prompt.
            if (granted == null) requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT},42);
            else invalid("ble", Ux.NEARBY);
            return;
        }
        try {
            BluetoothManager manager = getSystemService(BluetoothManager.class);
            BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
            if (adapter == null || !adapter.isEnabled()) { invalid("ble","Turn on Bluetooth, then choose the RNode again."); return; }
            ArrayList<BluetoothDevice> devices = new ArrayList<>();
            ArrayList<String> names = new ArrayList<>();
            for (BluetoothDevice device : adapter.getBondedDevices()) {
                String name = device.getName();
                if (name == null || !name.matches("(?i)RNode[ -][a-z0-9_-]{1,24}")) continue;
                String addr = device.getAddress();
                devices.add(device);
                names.add(name + "  ·  " + addr.substring(addr.length()-5));
            }
            if (devices.isEmpty()) {
                invalid("ble","No paired RNode found. Pair it in Android settings, then choose it again.");
                return;
            }
            // The boards are listed, so an earlier Bluetooth or Nearby devices problem no longer holds.
            corrected("ble");
            pickerDialog = new AlertDialog.Builder(this).setTitle("Paired RNodes")
                    .setItems(names.toArray(new String[0]),(dialog,which)-> {
                        if (!showing(dialog, pickerDialog) || app.listener != this || isFinishing()
                                || screen != 0 || app.mode != MessengerHost.BLE || app.busy || app.stopping
                                || select == null || permit == null) return;
                        pickerDialog = null;
                        app.paired = devices.get(which);
                        app.pairedLabel = names.get(which);
                        select.setText(app.pairedLabel);
                        permit.setChecked(false);
                        corrected("ble");
                    }).setNegativeButton("Cancel",null)
                    .setOnDismissListener(d -> { if (d == pickerDialog) pickerDialog = null; }).show();
        } catch (SecurityException e) {
            invalid("ble",Ux.NEARBY);
        }
    }

    @Override public void onRequestPermissionsResult(int request,String[] permissions,int[] results) {
        super.onRequestPermissionsResult(request,permissions,results);
        // The Direct build never asks for notifications. An answer left over from another build is ignored.
        if (request == 43 && BuildConfig.DIRECT) return;
        if (request == 43 && results.length > 0 && !isFinishing()) {
            // Recheck the session and notifications. A refusal leaves the switch off and says why.
            // A recreated Activity gets this before onResume builds the switch, so do not require it.
            app.keepRunning(true);
            changed("background");
            return;
        }
        // Empty results mean the request was interrupted, which Android documents as a cancellation, not a refusal.
        if (request != 42 || isFinishing() || results.length == 0) return;
        nearbyResult = results[0] == PackageManager.PERMISSION_GRANTED;
        if (app.listener == this && app.foreground) picker();
    }

    private void restartRequired() {
        LinearLayout page = form();
        add(page,text("Startup failed",24,INK,true),10);
        addError(page);
        add(page,text("Close Messenger, then reopen it to start a new session.",16,MUTED,false),12);
        action = button("Close Messenger",true,v->app.stop());
        add(page,action,16);
    }

    private void preparation() {
        LinearLayout page = form();
        add(page,text("Offline preparation",24,INK,true),10);
        add(page,text("No radio or network is connected. The first stamp can take several minutes. Keep Messenger open.",16,MUTED,false),12);
        stamp = text("",16,MUTED,true);
        add(page,stamp,15);
        addError(page);
        action = button("Close Messenger",true,v->app.stop());
        add(page,action,16);
    }

    private void savedMessages() {
        LinearLayout header = row();
        header.setPadding(dp(14), dp(8), dp(14), dp(8));
        LinearLayout title = column();
        title.setPadding(0, 0, dp(8), 0);
        title.addView(text(getString(R.string.saved_messages), 20, INK, true));
        title.addView(text(getString(R.string.saved_offline), 13, MINT, false));
        header.addView(title, weighted());
        Button setup = button(getString(R.string.back_to_setup), false, v -> handleBack());
        setup.setPadding(dp(12), 0, dp(12), 0);
        header.addView(setup);
        root.addView(header, new LinearLayout.LayoutParams(-1, -2));
        if (app.savedIncomplete()) {
            TextView missing = text(getString(R.string.saved_incomplete), 15, ALERT, false);
            missing.setPadding(dp(14), 0, dp(14), dp(8));
            root.addView(missing, new LinearLayout.LayoutParams(-1, -2));
        }
        if (app.saved.length() == 0) {
            TextView empty = text(getString(R.string.saved_empty), 16, MUTED, false);
            empty.setGravity(Gravity.CENTER);
            empty.setPadding(dp(24), 0, dp(24), 0);
            root.addView(empty, new LinearLayout.LayoutParams(-1, -1));
            return;
        }
        // Separate from the live list. No recipient selection, composer or new-message tracking.
        history = new SavedList();
        history.setDivider(null);
        history.setDividerHeight(dp(8));
        history.setPadding(dp(12), 0, dp(12), dp(12));
        history.setStackFromBottom(true);
        InboxAdapter cards = new InboxAdapter();
        cards.rows = app.saved;
        history.setAdapter(cards);
        if (historyFirst >= 0 && historyFirst < cards.getCount()) {
            history.setSelectionFromTop(historyFirst, historyOffset);
        }
        root.addView(history, new LinearLayout.LayoutParams(-1, 0, 1));
    }

    /** A change of font and orientation can resize the list in separate layouts.
     * Keep the final status visible without pulling a reader out of older history. */
    private final class SavedList extends ListView implements android.view.ViewTreeObserver.OnPreDrawListener {
        private final Ux.InboxLayout viewport = new Ux.InboxLayout();

        SavedList() {
            super(MainActivity.this);
            setOnScrollListener(new OnScrollListener() {
                @Override public void onScrollStateChanged(android.widget.AbsListView v, int state) {
                    viewport.scrolling(state != SCROLL_STATE_IDLE);
                }
                @Override public void onScroll(android.widget.AbsListView v, int first, int visible, int count) {}
            });
        }

        @Override protected void onAttachedToWindow() {
            super.onAttachedToWindow();
            getViewTreeObserver().addOnPreDrawListener(this);
        }

        @Override protected void onDetachedFromWindow() {
            getViewTreeObserver().removeOnPreDrawListener(this);
            super.onDetachedFromWindow();
        }

        private boolean newestVisible(int height) {
            int n = getChildCount();
            return n > 0 && Ux.latestVisible(getLastVisiblePosition(), getCount(),
                    getChildAt(n - 1).getBottom(), height - getPaddingBottom());
        }

        boolean readingOlder() {
            boolean newest = newestVisible(getHeight());
            return getChildCount() > 0 && viewport.canRecord(newest) && !newest;
        }

        @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) {
            // Saved rows never change while this screen is open. A restored
            // reader anchor belongs to the list until the user scrolls again.
            boolean follow = oldH == 0 ? !restoreOlder
                    : viewport.pending() || newestVisible(oldH);
            super.onSizeChanged(w, h, oldW, oldH);
            if (follow) viewport.changed();
        }

        private final boolean restoreOlder = historyFirst >= 0;

        @Override public boolean onPreDraw() {
            if (!viewport.pending() || history != this || screen != SAVED || getCount() == 0
                    || getWidth() <= 0 || getHeight() <= 0) return true;
            if (!viewport.correct(!newestVisible(getHeight()), true)) return true;
            int last = getCount() - 1;
            int height = getHeight() - getPaddingTop() - getPaddingBottom();
            int n = getChildCount();
            if (n > 0 && getLastVisiblePosition() == last) {
                setSelectionFromTop(last, height - getChildAt(n - 1).getHeight());
            } else {
                setSelection(last);
            }
            return false;
        }
    }

    private void inbox() {
        LinearLayout head=column();
        head.setPadding(dp(16),dp(10),dp(16),dp(6));
        LinearLayout row = row();
        row.addView(text("Messages", 23, INK, true), weighted());
        connection = text("", 14, MINT, false);
        row.addView(connection);
        head.addView(row);
        TextView address = text(app.state.optString("address"),14,MUTED,false);
        address.setTypeface(Typeface.MONOSPACE);
        address.setTextIsSelectable(true);
        address.setContentDescription("My LXMF address " + address.getText());
        LinearLayout identity=column();
        add(identity,address,0);
        if (app.mode != MessengerHost.TCP) {
            add(identity,text((app.mode == MessengerHost.BLE ? app.pairedLabel : app.input.get("radio"))
                    + "   ·   " + app.input.get("freq") + " Hz",13,MUTED,false),3);
        }
        // On a low screen the warning comes before them. The header shows little more than its first lines.
        boolean low=lowScreen();
        if (!low) add(head,identity,5);
        LinearLayout actions=row();
        actions.addView(button("Copy ID", false, v -> {
            ClipboardManager clip = getSystemService(ClipboardManager.class);
            clip.setPrimaryClip(ClipData.newPlainText("LXMF delivery address", address.getText()));
            toast("LXMF address copied");
        }),weighted());
        announce=button("Announce", false, v -> confirmAnnounce());
        actions.addView(announce,weighted());
        actions.addView(button("Stop",false,v->confirmStop()),weighted());
        add(head,actions,8);
        addError(head);
        reconnect = button(Ux.RECONNECT,false,v -> confirmStop());
        reconnect.setVisibility(View.GONE);
        add(head,reconnect,8);
        kept = button("Kept draft",false,v -> keptDraft());
        add(head,kept,8);
        if (low) add(head,identity,8);
        stamp = text("",13,MUTED,false);
        if (app.mode != MessengerHost.TCP) {
            stamp.setOnClickListener(v -> showRadioDetails());
            stamp.setMinHeight(dp(48));
        }
        add(head,stamp,6);
        // Below Stop and the error, so engine counts never push either out of the capped header.
        verify = text("",14,MUTED,false);
        verify.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(head,verify,8);
        // The Direct build has neither background switch, their hint, the battery shortcut nor the mailbox action.
        if (!BuildConfig.DIRECT && app.mode != MessengerHost.TCP) {
            keep = new Switch(this);
            keep.setText(R.string.keep_running);
            keep.setTextColor(INK);
            keep.setMinHeight(dp(48));
            keep.setSaveEnabled(false);
            keep.setOnClickListener(v -> keepRunning(keep.isChecked()));
            add(head,keep,4);
            powerHint = text(app.powerHint(),13,MUTED,false);
            add(head,powerHint,0);
            batterySettings = button("Review battery use in App info",false,v -> {
                try {
                    startActivity(new android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            android.net.Uri.fromParts("package", getPackageName(), null)));
                } catch (RuntimeException unavailable) {
                    toast("Open Android Settings, then Apps, RNode Messenger and Battery.");
                }
            });
            batterySettings.setVisibility(View.GONE);
            add(head,batterySettings,4);
            if (app.reconnectChosen()) {
                backgroundRetry = new Switch(this);
                backgroundRetry.setText(R.string.background_retry);
                backgroundRetry.setTextColor(INK);
                backgroundRetry.setMinHeight(dp(48));
                backgroundRetry.setSaveEnabled(false);
                backgroundRetry.setOnClickListener(v -> chooseBackgroundRetry());
                add(head,backgroundRetry,4);
            }
        }
        if (!BuildConfig.DIRECT) {
            mailboxButton = button("Check mailbox",false,v -> {
                if (app.listener != this || screen != 1 || mailboxPanel != null || app.mailboxNote != null
                        || app.unavailable(false) != null) return;
                mailboxPanel = new MailboxPanel();
                mailboxPanel.open();
            });
            add(head,mailboxButton,6);
            leaveButton = button("Leave a message",false,v -> {
                if (app.listener != this || !app.foreground || screen != 1 || mailboxPanel != null
                        || (senderPanel != null && senderPanel.isOpen()) || app.mailboxNote != null
                        || app.unavailable(false) != null || BuildConfig.SENDER == null) return;
                senderPanel = BuildConfig.SENDER.apply(this, app);
            });
            add(head,leaveButton,6);
        }
        // Leave the messages and Stop control reachable in landscape and at large font sizes.
        ScrollView header = new WarningScroll(error) {
            @Override protected void onMeasure(int w, int h) {
                if (MeasureSpec.getMode(h) == MeasureSpec.AT_MOST) {
                    h = MeasureSpec.makeMeasureSpec(MeasureSpec.getSize(h)*55/100, MeasureSpec.AT_MOST);
                }
                super.onMeasure(w, h);
            }
        };
        header.addView(head);
        root.addView(header,new LinearLayout.LayoutParams(-1,-2));
        list = new InboxList();
        list.setPadding(dp(12),0,dp(12),0);
        list.setDivider(null);
        list.setDividerHeight(dp(8));
        // Follow by ID in refreshList. Verification may insert a row above the viewport.
        list.setTranscriptMode(ListView.TRANSCRIPT_MODE_DISABLED);
        list.setStackFromBottom(true);
        // List keyboard activation goes through the same bound card as a touch.
        list.setOnItemClickListener((parent, v, pos, id) -> {
            if (parent == list && v != null && list.getPositionForView(v) == pos) v.performClick();
        });
        list.setOnScrollListener(new AbsListView.OnScrollListener() {
            public void onScrollStateChanged(AbsListView view, int state) {
                if (view != list) return;
                list.viewport.scrolling(state != SCROLL_STATE_IDLE);
                if (state == SCROLL_STATE_IDLE) follow();
            }
            public void onScroll(AbsListView view, int first, int visible, int total) {
                if (view == list) follow();
            }
        });
        adapter = new InboxAdapter();
        list.setAdapter(adapter);
        rendered=null;
        root.addView(list,new LinearLayout.LayoutParams(-1,0,1));
        TextView empty=text("No messages yet\n\nExchange LXMF addresses with a contact. Both people should announce when ready. Tap any message to reply.",16,MUTED,false);
        empty.setGravity(Gravity.CENTER);
        empty.setPadding(dp(22),0,dp(22),0);
        ScrollView intro = new ScrollView(this);
        intro.setFillViewport(true);
        intro.addView(empty);
        root.addView(intro,new LinearLayout.LayoutParams(-1,0,1));
        list.setEmptyView(intro);
        latest = button("↓  Latest", false, v -> {
            int first = position(adapter.rows, app.incoming.first());
            app.anchor = first >= 0 ? app.incoming.first() : null;
            app.anchorTop = 0;
            list.viewport.changed();
            if (first >= 0) list.setSelectionFromTop(first, 0);
            else jumpToEnd();
        });
        latest.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        latest.setContentDescription("Jump to the latest message");
        enable(latest, false);
        action = button("New message", true, v -> showEditor(app.recipient));
        LinearLayout bar = row();
        LinearLayout.LayoutParams gap = weighted();
        gap.rightMargin = dp(8);
        bar.addView(latest, gap);
        bar.addView(action, weighted());
        LinearLayout.LayoutParams bottom = new LinearLayout.LayoutParams(-1,-2);
        bottom.setMargins(dp(14),dp(8),dp(14),dp(10));
        root.addView(bar,bottom);
    }

    /** ListView can move the last card off screen when the warning above it
     * grows. Its onScroll callback during layout is not a reader gesture. */
    private final class InboxList extends ListView implements android.view.ViewTreeObserver.OnPreDrawListener {
        final Ux.InboxLayout viewport = new Ux.InboxLayout();

        InboxList() { super(MainActivity.this); }

        @Override protected void onAttachedToWindow() {
            super.onAttachedToWindow();
            getViewTreeObserver().addOnPreDrawListener(this);
        }

        @Override protected void onDetachedFromWindow() {
            getViewTreeObserver().removeOnPreDrawListener(this);
            super.onDetachedFromWindow();
        }

        @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) {
            viewport.changed();
            super.onSizeChanged(w, h, oldW, oldH);
        }

        @Override public boolean onPreDraw() {
            if (!viewport.pending() || this != list || screen != 1 || app.listener != MainActivity.this
                    || getAdapter() != adapter || getWidth() <= 0 || getHeight() <= 0) return true;
            // Use the measured viewport, after the header and rows have both
            // laid out. Never acknowledge visibility in the intermediate frame.
            boolean newest = app.anchor == null;
            int at = newest ? adapter.getCount() - 1 : position(adapter.rows, app.anchor);
            int top = at < 0 ? 0 : app.anchorTop;
            boolean misplaced = newest ? !atEnd() : getChildCount() == 0
                    || getFirstVisiblePosition() != Math.max(0, at) || getChildAt(0).getTop() != top;
            if (viewport.correct(adapter.getCount() > 0 && misplaced, newest)) {
                if (!newest) {
                    setSelectionFromTop(Math.max(0, at), top);
                } else {
                    View bound = lastCard();
                    if (viewport.secondCorrection() && bound != null && bound.getHeight() > 0) {
                        // The real card can wrap differently from the detached probe.
                        // Align its delivery line using the current viewport, even
                        // when the card is taller than the entire list.
                        setSelectionFromTop(at, getHeight() - getPaddingTop()
                                - getPaddingBottom() - bound.getHeight());
                    } else jumpToEnd();
                }
                return false;
            }
            follow();
            return true;
        }

        private View lastCard() {
            int shown = getChildCount();
            int last = adapter.getCount() - 1;
            if (last < 0 || shown == 0 || getLastVisiblePosition() != last) return null;
            View card = getChildAt(shown - 1);
            return adapter.getItem(last).optString("id").equals(card.getTag()) ? card : null;
        }

        boolean atEnd() {
            if (adapter.getCount() == 0) return true;
            View card = lastCard();
            return card != null && card.getHeight() > 0 && Ux.latestVisible(getLastVisiblePosition(),
                    adapter.getCount(), card.getBottom(), getHeight() - getPaddingBottom());
        }
    }

    /** Reveal the delivery line even on a multi-screen card. */
    private void jumpToEnd() {
        int last = adapter.getCount() - 1;
        int width = list.getWidth() - list.getPaddingLeft() - list.getPaddingRight();
        int height = list.getHeight() - list.getPaddingTop() - list.getPaddingBottom();
        if (last < 0 || width <= 0 || height <= 0) return;
        // The last row can be offscreen or awaiting a status change. Measure just that
        // row with the current width and text scale, without moving the reader first.
        View card = adapter.getView(last, null, list);
        card.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED));
        list.setSelectionFromTop(last, Ux.latestOffset(height, card.getMeasuredHeight()));
    }

    /** Follow the newest row while it is fully in view. Otherwise keep the reading position by message ID. */
    private void follow() {
        if (screen != 1 || latest == null || app.listener != this || list.viewport.pending()) return;
        int count = adapter.getCount(), shown = list.getChildCount();
        int first = list.getFirstVisiblePosition(), height = list.getHeight();
        if (shown > count || (count > 0 && (shown == 0 || height <= 0 || first < 0 || first + shown > count))) return;
        // The old cards may still be attached between notifyDataSetChanged and the next layout.
        for (int i = 0; i < shown; i++) {
            if (!adapter.getItem(first + i).optString("id").equals(list.getChildAt(i).getTag())) return;
        }
        boolean bottom = list.atEnd();
        if (!list.viewport.canRecord(bottom)) {
            // A failed layout is not a reader scroll. Keep following the end
            // on the next rebind and leave an explicit way to retry now.
            updateLatest(false);
            return;
        }
        for (int i = 0; i < shown; i++) {
            View card = list.getChildAt(i);
            int visible = Math.min(height, card.getBottom()) - Math.max(0, card.getTop());
            // An edge sliver does not count. A long message can be taller than the viewport.
            if (visible > 0 && visible * 2 >= Math.min(height, card.getHeight())) {
                app.incoming.displayed((String) card.getTag());
            }
        }
        if (bottom) {
            app.anchor = null;
        } else {
            app.anchor = adapter.getItem(first).optString("id");
            app.anchorTop = list.getChildAt(0).getTop();
        }
        updateLatest(bottom);
    }

    private void updateLatest(boolean bottom) {
        int fresh = unseen();
        // onScroll can run during layout. Reflowing the sibling footer here left
        // Latest at zero width on return from a draft. Keep the action slots stable.
        boolean jumpAvailable = !bottom || fresh > 0;
        if (latest.isEnabled() != jumpAvailable) enable(latest, jumpAvailable);
        String label = fresh == 0 ? "↓  Latest" : fresh + " new";
        if (!TextUtils.equals(latest.getText(), label)) {
            latest.setText(label);
            latest.setContentDescription(fresh == 0 ? "Jump to the latest message"
                    : Ux.newMessages(fresh) + ". Jump to the first new message");
        }
    }

    private int unseen() { return app.incoming.count(); }

    private void keepRunning(boolean on) {
        if (BuildConfig.DIRECT) return;
        // Android 13 and later ask first. The switch stays off until the answer arrives.
        if (on && Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 43);
        } else {
            app.keepRunning(on);
        }
        changed("background");
    }

    private void chooseBackgroundRetry() {
        if (BuildConfig.DIRECT || backgroundRetry == null) return;
        // A tap proposes a change. Show the real grant until the user confirms it.
        backgroundRetry.setChecked(app.retryInBackground());
        if (app.listener != this || isFinishing() || screen != 1) return;
        if (app.retryInBackground()) {
            app.cancelBackgroundRetry();
            changed("background");
            return;
        }
        if (backgroundDialog != null || !app.canEnableBackgroundRetry()) return;
        AlertDialog.Builder ask = new AlertDialog.Builder(this)
                .setOnDismissListener(dialog -> { if (dialog == backgroundDialog) backgroundDialog = null; });
        LinearLayout content = reviewed(ask, "Reconnect while away?",
                "For this session, Messenger can restart the same idle radio for up to 2 minutes "
                + "after a link loss, even with the screen off. The radio may transmit protocol traffic. "
                + (app.mode == MessengerHost.WIFI
                    ? "If Android delays the first retry past that window, Messenger can try once more on "
                    + "this Wi-Fi connection within 90 minutes of approval. After 30 minutes, that extra try "
                    + "waits until you return to Messenger. " : "")
                + "Pending messages won’t be resent. Android can delay retries. "
                + "Switch this off to keep retries on screen only, or tap Stop to end the session.");
        AlertDialog question = ask.create();
        addQuestionButton(content, "Cancel", v -> question.cancel());
        addReconnectAction(content, "Allow background retries", v -> {
            if (question != backgroundDialog || !question.isShowing() || app.listener != this || isFinishing()
                    || screen != 1) return;
            backgroundDialog = null;
            question.dismiss();
            boolean checking = app.polling;
            if (!app.enableBackgroundRetry()) toast(checking ? "Messenger was checking the connection. Background retries are still off. Switch them on again."
                    : "Background retries are off. Check the radio session.");
            changed("background");
        });
        backgroundDialog = question;
        question.show();
    }

    private void confirmAnnounce() {
        if (announceDialog != null || app.unavailable(true) != null || app.listener != this) return;
        long shownAt = android.os.SystemClock.elapsedRealtime();
        announceDialog = new AlertDialog.Builder(this)
                .setTitle("Announce this address?")
                .setMessage("Share your delivery address and display name with reachable Reticulum peers so they can find a path to you.")
                .setNegativeButton("Cancel",null)
                .setPositiveButton("Announce",(dialog,which)-> {
                    if (!showing(dialog, announceDialog) || app.listener != this || screen != 1 || isFinishing()) return;
                    announceDialog = null;
                    if (!read(shownAt, "Announce not requested.")) return;
                    String why = app.announce();
                    if (why != null) toast("Announce not requested. " + why);
                }).show();
        announceDialog.setOnDismissListener(d -> { if (d == announceDialog) announceDialog = null; });
    }

    // One visible transaction. No address book, clipboard reads or saved view state. After an interruption the typed
    // addresses stay in the host's memory for this profile. The approval never does.
    private final class MailboxPanel {
        private final String profile = app.state.optString("address");
        private final long generation = app.state.optLong("reconnects");
        private AlertDialog dialog;
        private String sender = "", node = "";
        private EditText peer, relay;  // while the form is shown
        private boolean cleanup, waiting;

        private boolean current() {
            return mailboxPanel == this && app.listener == MainActivity.this && app.foreground
                    && screen == 1 && !isFinishing() && !app.stopping && app.state != null
                    && profile.equals(app.state.optString("address"))
                    && generation == app.state.optLong("reconnects");
        }

        private void keep(String why) {
            String[] now = peer == null ? new String[]{sender, node}
                    : new String[]{peer.getText().toString(), relay.getText().toString()};
            if (!(now[0] + now[1]).isEmpty()) app.typedCheck = new MessengerHost.Typed(profile, now, why);
        }

        /** Closed by something other than a choice. A check already started explains itself through its outcome. */
        private void interrupt(String why) {
            if (mailboxPanel != this) return;
            keep(waiting || app.mailboxNote != null ? null : why);
            close();
        }

        /** Cancel in the form discards the fields. Later it goes back on one check, not on what was typed. */
        private void cancel() {
            if (mailboxPanel != this) return;
            if (peer == null) keep(null);
            close();
        }

        private void close() {
            if (mailboxPanel != this) return;
            mailboxPanel = null;
            if (app.listener == MainActivity.this) app.cancelMailbox();
            if (dialog != null) dialog.dismiss();
        }

        private void replace(AlertDialog next) {
            if (dialog != null) dialog.dismiss();
            dialog = next;
            next.setOnCancelListener(d -> { if (d == dialog) cancel(); });
            next.setCanceledOnTouchOutside(false);
            next.show();
        }

        private AlertDialog.Builder box(String title) {
            return new AlertDialog.Builder(MainActivity.this).setTitle(title)
                    .setNegativeButton("Cancel", (d,w) -> { if (d == dialog) cancel(); });
        }

        private EditText address(LinearLayout area, String label, String hint) {
            // Validate the entire input. A 32-character input filter could
            // silently turn a long paste into a different valid address.
            EditText input = field(area, label, hint, 64);
            input.setFilters(new InputFilter[0]);
            input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
            input.setTypeface(Typeface.MONOSPACE);
            input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
            input.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING | EditorInfo.IME_ACTION_DONE);
            return input;
        }

        void open() {
            ScrollView scroll = new ScrollView(MainActivity.this);
            LinearLayout area = column();
            area.setPadding(dp(19),dp(10),dp(19),dp(16));
            area.setBackgroundColor(BG);
            scroll.addView(area);
            MessengerHost.Typed kept = MessengerHost.Typed.of(app.typedCheck, profile);
            app.typedCheck = null;
            if (kept != null && kept.why != null) add(area,text(MailboxText.closed(kept.why),15,INK,true),0);
            add(area,text("Get each address from the person it belongs to. The operator runs the node that holds your messages. "
                    + "Direct sends never go to this mailbox automatically.",15,INK,false),0);
            peer = address(area,"Expected sender’s delivery address","Sender ID");
            relay = address(area,"Mailbox operator’s node address","Node ID");
            if (kept != null) {
                peer.setText(kept.values[0]);
                relay.setText(kept.values[1]);
            }
            add(area,text("This check does not ask for removal. You can decide that after a message is saved.",14,MUTED,false),12);
            AlertDialog form = box("Check mailbox").setView(scroll).setPositiveButton("Review",null).create();
            replace(form);
            form.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
                if (dialog != form) return;
                if (!current()) { interrupt("the connection changed"); return; }
                String from = Ux.address(peer.getText().toString()), at = Ux.address(relay.getText().toString());
                if (!MailboxText.valid(profile, from, at)) {
                    EditText bad = from == null || from.equals(profile) ? peer : relay;
                    bad.setError("Use a distinct 32-digit hexadecimal address");
                    bad.requestFocus();
                    return;
                }
                sender = from;
                node = at;
                peer = relay = null;
                confirm(false);
            });
        }

        private void confirm(boolean more) {
            if (!current()) { interrupt("the connection changed"); return; }
            String message = "Expected sender\n" + Ux.grouped(sender) + "\n\nMailbox operator’s node\n" + Ux.grouped(node)
                    + "\n\nYour address\n" + Ux.grouped(profile)
                    + "\n\nThis check lists your mailbox and can download and decrypt up to three items"
                    + " from any sender. Only verified texts from the sender above can be saved."
                    + (cleanup ? "\n\nIt then asks the node to delete its copies of the verified texts saved on this phone."
                                    + " That can include texts that arrived since your last check. Your saved copies stay here."
                               : "\n\nNo removal request.")
                    + "\n\nThe node learns your address, timing and traffic size. Check its retention and"
                    + " forwarding rules. Keep Messenger open.";
            AlertDialog review = box(more ? "Review next page" : cleanup ? "Review removal request" : "Review mailbox")
                    .setMessage(message).setPositiveButton(cleanup ? "Request removal" : "Fetch now",null).create();
            replace(review);
            // The review opens under the finger that asked for it. A double tap must not send the request unread.
            long shownAt = android.os.SystemClock.elapsedRealtime();
            review.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
                if (review != dialog) return;
                if (!current()) { interrupt("the connection changed"); return; }
                if (Ux.justShown(shownAt, android.os.SystemClock.elapsedRealtime())) {
                    toast("Read the review, then tap again.");
                    return;
                }
                String why = app.checkMailbox(MainActivity.this,profile,sender,node,cleanup,more,generation);
                if (why != null) { cancel(); toast(why); return; }
                waiting = true;
                replace(box("Checking mailbox").setMessage("Allow up to 60 seconds. Cancelling stops further requests. "
                        + "Items already saved stay in your inbox.").create());
            });
        }

        private void acknowledge(android.content.DialogInterface shown, long outcome, boolean next) {
            if (shown != dialog || !current() || !app.acknowledgeMailbox(MainActivity.this, outcome)) return;
            if (next) confirm(true);
            else close();
        }

        void result() {
            if (!waiting || !current() || app.mailboxNote == null) { close(); return; }
            waiting = false;
            JSONObject value = app.mailboxResult;
            long outcome = app.mailboxOutcome;
            // Each button acknowledges the outcome. A panel closed without one leaves it to the notice in changed().
            AlertDialog.Builder result = new AlertDialog.Builder(MainActivity.this).setTitle("Mailbox result")
                    .setMessage(app.mailboxNote).setPositiveButton("Inbox",(d,w) -> acknowledge(d, outcome, false));
            if (value != null && MailboxText.whole(value, cleanup) && value.optBoolean("more")) {
                result.setNegativeButton("Next page",(d,w) -> acknowledge(d, outcome, true));
            }
            if (MailboxText.removable(value, cleanup)) {
                result.setNeutralButton("Request removal",(d,w) -> {
                    if (d != dialog || !current() || !app.acknowledgeMailbox(MainActivity.this, outcome)) return;
                    cleanup = true;  // For this panel only. The next Check mailbox starts without it.
                    confirm(false);
                });
            }
            replace(result.create());
            dialog.setOnCancelListener(d -> acknowledge(d, outcome, false));
        }
    }

    private void showRadioDetails() {
        JSONObject s = app.state;
        if (detailsDialog != null) return;
        if (s == null || app.stopping || app.statusError != null || !s.has("rx_frames")) {
            toast("Radio details unavailable. Check the connection.");
            return;
        }
        JSONArray sizes = s.optJSONArray("rx_lengths");
        StringBuilder lengths = new StringBuilder();
        if (sizes != null) for (int i=0; i<sizes.length(); i++) {
            if (i != 0) lengths.append(", ");
            lengths.append(sizes.optInt(i));
        }
        String over = app.endedReason();
        String summary = (over == null ? "" : "Session ended. " + over + "\n\n")
                + "Session snapshot\nTX " + s.optLong("tx_bytes") + " B"
                + "\nRX " + s.optLong("rx_bytes") + " B in " + s.optLong("rx_frames") + " frames"
                + "\nAccepted " + s.optLong("rx_accepted") + " B"
                + "\nFiltered " + s.optLong("rx_filtered") + " B"
                + "\nUnclassified " + s.optLong("rx_unclassified") + " B"
                + "\nBelow 19 B  " + s.optLong("short_frames") + " frames · " + s.optLong("short_bytes") + " B"
                + "\n\nWith RSSI and SNR\n" + s.optLong("rx_with_signal") + " of "
                + s.optLong("rx_frames") + " total frames\n" + s.optLong("short_with_signal") + " of "
                + s.optLong("short_frames") + " short frames"
                + "\nRecent RX lengths (B)\n" + (lengths.length()==0 ? "None" : lengths)
                + "\n\nLocal link checks\nLast answered " + (app.linkAgeSeconds() < 0 ? "unknown"
                    : "about " + Ux.span(app.linkAgeSeconds()) + " ago")
                + "\nUnchecked gaps " + Ux.span((s.optLong("link_gap_ms") + 500) / 1000)
                + " · restored " + s.optLong("reconnects") + " times"
                + (app.mode == MessengerHost.BLE && s.optLong("reconnect_attempts") > 0
                    ? "\nBluetooth dials " + s.optLong("reconnect_attempts")
                        + " · first after " + s.optLong("first_dial_ms") + " ms"
                        + (s.optBoolean("retry_cancelled") ? " · offline retry cancelled" : " · normal drain")
                    : "")
                + (app.mode == MessengerHost.BLE && s.optBoolean("ble_lookup_loss")
                    ? "\nBluetooth disconnected during a route lookup." : "")
                + (app.mode == MessengerHost.BLE && s.optBoolean("ble_skipped_frame")
                    ? "\nBluetooth disconnected before a write started." : "")
                + (app.mode == MessengerHost.WIFI ? app.wifiRetrySummary(
                    s.optBoolean("wifi_wake_attempt"), s.optLong("reconnect_attempts")) : "")
                + app.powerSummary()
                + "\n\nIncludes protocol traffic. Counts do not confirm message delivery.";
        detailsDialog = new AlertDialog.Builder(this).setTitle("Radio details").setMessage(summary)
                .setPositiveButton("Close",null)
                .setOnDismissListener(d -> { if (d == detailsDialog) detailsDialog = null; }).show();
    }

    /** Show a Stop or Kept draft dialog, remembering what it describes. onPause and a change of that close it. */
    private void showDraftDialog(AlertDialog.Builder ask, DraftKeeper.Shown describes) {
        showDraftDialog(ask.create(), describes);
    }

    private void showDraftDialog(AlertDialog open, DraftKeeper.Shown describes) {
        asked = describes;
        draftDialog = open;
        open.setOnDismissListener(d -> { if (d == draftDialog) { draftDialog = null; asked = null; stopReview = null; } });
        open.show();
    }

    private void closeDraftDialog() {
        AlertDialog open = draftDialog;
        draftDialog = null;
        asked = null;
        stopReview = null;
        if (open != null) open.dismiss();
    }

    /**
     * True for a tap in the dialog that is still on screen. Cancel or a dismissal closes a dialog at once but
     * clears its field only later, so a tap already queued behind it still finds the field set.
     */
    private static boolean showing(android.content.DialogInterface tapped, AlertDialog open) {
        return tapped == open && open.isShowing();
    }

    /** False, with the reason, for the second tap of a double tap on a question that opened under the finger. */
    private boolean read(long shownAt, String kept) {
        if (!Ux.justShown(shownAt, android.os.SystemClock.elapsedRealtime())) return true;
        toast(kept + " Read the question, then choose.");
        return false;
    }

    /** True once, for a tap in the dialog still on screen. A queued tap from a closed one does nothing. */
    private boolean taken(android.content.DialogInterface dialog) {
        if (!showing(dialog, draftDialog) || app.listener != this || isFinishing()) return false;
        // A status still on its way can report the first message the phone could not save. MessengerHost.stop waits for it.
        if (stopReview != null && !stopReview.current(app)) {
            closeDraftDialog();
            toast("Check the latest messages, then tap Stop again.");
            return false;
        }
        draftDialog = null;
        asked = null;
        stopReview = null;
        return true;
    }

    private void confirmStop() {
        // A tap delivered after onPause opens nothing: its dialog would outlive the pause that closes the others.
        if (app.busy || draftDialog != null || app.listener != this) return;
        boolean draft = !app.draft.isEmpty();
        String blocked = draft ? drafts.keepIssue(app) : null;
        // What Keep would store, fixed before the dialog describes it.
        DraftKeeper.Shown consent = draft && blocked == null ? drafts.consent(app, this) : null;
        // An ended radio session cannot be told to stand by again. Its Stop is the way back to setup.
        String over = app.endedReason();
        String title = over != null ? Ux.RECONNECT : "Stop messaging?";
        String message = (over != null ? Ux.reconnectSteps(app.mode == MessengerHost.WIFI)
                : "This closes Messenger and its connection. Pending messages may not arrive. Reopen the app to connect again."
                + (app.mode == MessengerHost.TCP ? "" : " If still connected, Messenger will request radio standby. Check the board afterward."))
                + app.stopHistory()
                + (draft ? Ux.stopDraft(blocked, app.draftRecipient.sendUnknown()) : "");
        MessengerHost.StopReview described = new MessengerHost.StopReview(app);
        stopReview = described;
        if (!draft) {
            long shownAt = android.os.SystemClock.elapsedRealtime();
            showDraftDialog(new AlertDialog.Builder(this).setTitle(title).setMessage(message)
                    .setNegativeButton("Cancel",null)
                    .setPositiveButton("Stop",(d,w) -> {
                        if (taken(d) && read(shownAt, "Nothing was stopped.")) app.stop(described, () -> true);
                    }), null);
            return;
        }
        // Keep Cancel in the dialog footer even when the warning fills the screen.
        // The longer actions scroll with the text, with Keep before Discard.
        AlertDialog.Builder ask = new AlertDialog.Builder(this);
        LinearLayout content = reviewed(ask, title, message);
        AlertDialog question = ask.setNegativeButton("Cancel", null).create();
        // Saving is this tap and nothing else. Without it the draft never leaves memory.
        if (consent != null) addReconnectAction(content, "Keep draft and stop", v -> {
            if (!taken(question)) return;
            question.dismiss();
            app.stop(described, () -> keepDraft(consent));
        });
        addReconnectAction(content, "Discard draft and stop", v -> {
            if (!taken(question)) return;
            question.dismiss();
            app.stop(described, () -> true);
        });
        showDraftDialog(question, consent);
    }

    /** Whether the draft is stored, so Stop may follow. */
    private boolean keepDraft(DraftKeeper.Shown consent) {
        // Left while Stop waited for a status. Nothing may be stored or shown now. Ask again on return.
        if (app.listener != this || !app.foreground) {
            app.stopAgain = true;
            return false;
        }
        // The dialog described one draft to this Activity. Keep that one or nothing.
        String why = drafts.keep(app, consent);
        if (why == null) {
            toast("Draft kept on this phone");
            return true;
        }
        // A failed verification can leave the full file behind. Return without stopping or deleting anything.
        AlertDialog.Builder failure = new AlertDialog.Builder(this).setTitle("Draft save not confirmed")
                .setMessage(why + "\n\nMessenger is still running. You can continue editing your draft.")
                .setPositiveButton("Back to inbox",(d,w) -> { if (taken(d)) showInbox(); });
        if (app.composing) failure.setNegativeButton("Keep editing",null);
        showDraftDialog(failure, null);
        changed("draft");
        return false;
    }

    /** One manual choice for a draft kept at an earlier Stop. Nothing here opens it for another identity or sends it. */
    private void keptDraft() {
        if (app.busy || app.stopping || draftDialog != null || app.listener != this) return;
        DraftKeeper.Shown offer = drafts.offer(app, this);
        if (offer.kind == DraftKeeper.NONE) { changed("draft"); return; }
        // A status reply is on its way and decides what may be said. A dialog opened now would close when it lands.
        if (offer.why == DraftKeeper.WAIT && app.polling) { toast("Checking the connection. Tap Kept draft again."); return; }
        boolean ready = offer.kind == DraftKeeper.READY;
        // The system button panel can clip the last actions in landscape at large text sizes.
        AlertDialog.Builder ask = new AlertDialog.Builder(this);
        LinearLayout content = reviewed(ask, "Kept draft", Ux.keptDraft(offer.kind, offer.why));
        AlertDialog question = ask.create();
        addQuestionButton(content, "Close", v -> question.cancel());
        if (ready) addReconnectAction(content, "Resume", v -> {
            if (!taken(question)) return;
            question.dismiss();
            // Everything the offer rested on is checked again now, against this tap.
            String why = screen == 1 ? drafts.resume(app, offer) : "Open the inbox first.";
            if (why == null) {
                app.composing = true;
                app.error = null;
                changed("view");
                return;
            }
            showDraftDialog(new AlertDialog.Builder(this).setTitle("Draft not resumed").setMessage(why)
                    .setPositiveButton("Close",null), null);
            changed("draft");
        });
        addReconnectAction(content, ready ? "Discard kept draft" : "Remove kept draft", v -> {
            if (!taken(question)) return;
            question.dismiss();
            String why = drafts.discard(app, offer);
            if (why == null) toast("Kept draft removed");
            // Too long for a toast, and it says whether anything was removed.
            else showDraftDialog(new AlertDialog.Builder(this).setTitle("Kept draft not removed").setMessage(why)
                    .setPositiveButton("Close",null), null);
            changed("draft");
        });
        showDraftDialog(question, offer);
    }

    private void showInbox() {
        if (app.busy) return;
        app.composing=false;
        app.peerNote = null;
        if (app.draft.isEmpty()) {
            app.recipient="";
            app.draftRecipient.clear();
        }
        app.error=null;
        changed("view");
    }

    private void showEditor(String peer) {
        if (screen != 1 || app.listener != this || isFinishing() || app.busy || app.stopping || draftDialog != null) return;
        if (!app.draft.isEmpty() && !peer.equalsIgnoreCase(app.recipient)
                && !peer.equalsIgnoreCase(Ux.address(app.recipient))) {
            // Closed on pause like every other draft choice, so Discard is never tapped on return.
            long shownAt = android.os.SystemClock.elapsedRealtime();
            showDraftDialog(new AlertDialog.Builder(this).setTitle("You have a draft")
                    .setMessage("Resume it, or discard it to reply to this contact.")
                    .setPositiveButton("Resume",(d,w) -> { if (taken(d)) showEditor(app.recipient); })
                    .setNeutralButton("Discard draft",(d,w) -> {
                        if (!taken(d) || !read(shownAt, "Your draft is kept.") || screen != 1 || app.busy || app.stopping) return;
                        app.draft="";
                        app.draftRecipient.clear();
                        showEditor(peer);
                    })
                    .setNegativeButton("Cancel",null), null);
            return;
        }
        app.recipient=peer;
        app.composing=true;
        app.error=null;
        changed("view");
    }

    /** Work from the current verified incoming history, including messages verified after opening the editor. */
    private ArrayList<JSONObject> recentRows() {
        JSONArray rows = app.state.optJSONArray("messages");
        ArrayList<String> peers = new ArrayList<>();
        ArrayList<JSONObject> incoming = new ArrayList<>();
        for (int i = 0; rows != null && i < rows.length(); i++) {
            JSONObject m = rows.optJSONObject(i);
            if (m != null && !m.optBoolean("outgoing") && "received".equals(m.optString("state"))) {
                peers.add(m.optString("peer"));
                incoming.add(m);
            }
        }
        ArrayList<JSONObject> result = new ArrayList<>();
        for (int i : Ux.recentSenders(peers, 8)) result.add(incoming.get(i));
        return result;
    }

    /** Send lies under these dialogs. The second tap of a double tap that closed one must not reach it. */
    private void guardSend() { sendShownAt = android.os.SystemClock.elapsedRealtime(); }

    private void openSenders() {
        if (!canChooseSender() || senderDialog != null || changeDialog != null) return;
        LinearLayout content = column();
        content.setBackgroundColor(BG);
        content.setPadding(dp(20), dp(12), dp(20), dp(12));
        // Always as tall as the window allows. A longer list or the notice then moves no row and no button.
        content.setMinimumHeight(getResources().getDisplayMetrics().heightPixels);
        TextView title = text("Recent senders", 20, INK, true);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        add(content, title, 0);
        sendersChanged = text(Ux.SENDERS_CHANGED, 14, MINT, false);
        sendersChanged.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(content, sendersChanged, 4);
        ScrollView scroll = new ScrollView(this);
        scroll.setScrollbarFadingEnabled(false);
        senderList = column();
        scroll.addView(senderList);
        content.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        senderDialog = new AlertDialog.Builder(this).setView(content).create();
        AlertDialog opened = senderDialog;
        // Outside the scrolling rows, so both are in reach at any text size.
        LinearLayout actions = row();
        actions.addView(button("Cancel", false, v -> {
            opened.cancel();
            guardSend();
        }), weighted());
        actions.addView(button("Refresh list", false, v -> {
            if (showing(opened, senderDialog) && canChooseSender()) listSenders();
        }), weighted());
        add(content, actions, 8);
        opened.setOnDismissListener(d -> {
            guardSend();
            if (d == senderDialog) {
                senderDialog = null;
                senderList = null;
                sendersChanged = null;
                shownSenderIds.clear();
            }
        });
        listSenders();
        opened.show();
    }

    /** Every status. The rows on screen stay as they are: only Refresh list replaces them. */
    private void refreshSenders() {
        ArrayList<JSONObject> rows = recentRows();
        choose.setVisibility(rows.isEmpty() ? View.GONE : View.VISIBLE);
        if (senderDialog == null || !senderDialog.isShowing()) return;
        sendersChanged.setVisibility(rowIds(rows).equals(shownSenderIds) ? View.INVISIBLE : View.VISIBLE);
    }

    private static ArrayList<String> rowIds(ArrayList<JSONObject> rows) {
        ArrayList<String> ids = new ArrayList<>();
        for (JSONObject row : rows) ids.add(row.optString("id"));
        return ids;
    }

    private void listSenders() {
        ArrayList<JSONObject> rows = recentRows();
        shownSenderIds.clear();
        shownSenderIds.addAll(rowIds(rows));
        // Hidden, with its space kept.
        sendersChanged.setVisibility(View.INVISIBLE);
        senderList.removeAllViews();
        // The newest sender is first.
        ((ScrollView) senderList.getParent()).scrollTo(0, 0);
        if (rows.isEmpty()) add(senderList, text(Ux.NO_SENDERS, 16, INK, false), 8);
        AlertDialog source = senderDialog;
        for (JSONObject row : rows) {
            // Bind the full address to the button, never a position that may change under the user's finger.
            String peer = row.optString("peer");
            String label = Ux.grouped(peer) + "\nLast received " + when(row.optLong("timestamp"));
            Button item = button(label, false, v -> {
                if (v.getParent() == senderList) selectSender(source, peer);
            });
            item.setSingleLine(false);
            add(senderList, item, 8);
        }
    }

    private boolean isRecent(String peer) {
        for (JSONObject row : recentRows()) if (peer.equals(row.optString("peer"))) return true;
        return false;
    }

    private boolean canChooseSender() {
        return app.listener == this && app.foreground && !isFinishing() && screen == 2
                && app.composing && !app.busy && !app.stopping;
    }

    private void selectSender(AlertDialog source, String peer) {
        if (!showing(source, senderDialog) || !canChooseSender()) return;
        // The rows can be older than the history. Say so with the list still open.
        if (!isRecent(peer)) { toast(Ux.SENDER_GONE); return; }
        source.dismiss();
        guardSend();
        if (!app.draftRecipient.confirmPicker(app.recipient, app.draft, peer)) {
            fillSender(peer);
            return;
        }
        String draft = app.draft, entered = app.recipient, previous = app.draftRecipient.original();
        long shownAt = android.os.SystemClock.elapsedRealtime();
        changeDialog = new AlertDialog.Builder(this).setTitle("Change draft recipient?")
                .setMessage("Keep this unsent message and address it to\n\n" + Ux.grouped(peer)
                        + "\n\nReview the destination before tapping Send message.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Change recipient", (d, w) -> {
                    if (!showing(d, changeDialog)) return;
                    guardSend();
                    if (read(shownAt, "The recipient is unchanged.") && draft.equals(app.draft) && entered.equals(app.recipient)
                            && TextUtils.equals(previous, app.draftRecipient.original())) fillSender(peer);
                }).show();
        changeDialog.setOnDismissListener(d -> {
            guardSend();
            if (d == changeDialog) changeDialog = null;
        });
    }

    private void fillSender(String peer) {
        if (!canChooseSender()) return;
        if (!isRecent(peer)) {
            toast("That sender is no longer in the recent list. Choose again.");
            return;
        }
        recipient.setText(peer);
        if (!app.draft.isEmpty()) app.draftRecipient.approve(peer);
        recipient.setSelection(recipient.length());
        reveal(review);
    }

    private void compose() {
        LinearLayout form = form();
        editorScroll = (ScrollView) form.getParent();
        editorScroll.setLayoutParams(new LinearLayout.LayoutParams(-1,0,1));
        LinearLayout top=row();
        top.addView(text("New message",22,INK,true),weighted());
        connection=text("",14,MINT,false);
        top.addView(connection);
        form.addView(top);
        // Reserve one overflow character so a long paste can never be sent truncated.
        recipient = field(form,"LXMF delivery address","32 hexadecimal characters",257);
        recipient.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        recipient.setImeOptions(EditorInfo.IME_ACTION_NEXT | EditorInfo.IME_FLAG_NO_FULLSCREEN);
        recipient.setTypeface(Typeface.MONOSPACE);
        recipient.setText(app.recipient);
        // The exact destination Send will use, wrapped in full however narrow the screen.
        review = text("",15,INK,false);
        review.setTypeface(Typeface.MONOSPACE);
        add(form,review,6);
        choose = button("Choose a recent sender",false,v -> openSenders());
        add(form,choose,8);
        discover = button("Discovered peers",false,v -> openPeers());
        add(form,discover,8);
        // What one explicit lookup observed for this address. Never a delivery state, and never the Send notice.
        routeLine = text("",14,MUTED,false);
        routeLine.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(form,routeLine,6);
        route = button("Look up a route",false,v -> confirmRoute());
        add(form,route,8);
        add(form,text("New contact? Both of you should tap Announce first. Until their app has your announce, it may hide or discard your message.",14,MUTED,false),6);
        body=field(form,"Message","Write to your contact",2049);
        body.setSingleLine(false);
        body.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_CAP_SENTENCES|
                          InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        body.setGravity(Gravity.TOP | Gravity.START);
        body.setImeOptions(EditorInfo.IME_FLAG_NO_FULLSCREEN);
        body.setMinLines(3);
        body.setMaxLines(8);
        body.setText(app.draft);
        TextView counter=text("",13,MUTED,false);
        add(form,counter,6);
        TextWatcher change = new TextWatcher() {
            public void beforeTextChanged(CharSequence s,int i,int n,int a) {}
            public void onTextChanged(CharSequence s,int i,int b,int n) {}
            public void afterTextChanged(Editable s) {
                app.recipient=recipient.getText().toString();
                app.draft=body.getText().toString();
                int used = app.draft.getBytes(StandardCharsets.UTF_8).length;
                counter.setText(getString(R.string.message_count, used));
                counter.setTextColor(used > 2048 ? ALERT : MUTED);
                String peer = Ux.address(app.recipient);
                app.draftRecipient.observe(peer, app.draft);
                review.setVisibility(peer == null ? View.GONE : View.VISIBLE);
                review.setText(peer == null ? "" : "To  " + Ux.grouped(peer));
                refreshRoute();
            }
        };
        recipient.addTextChangedListener(change);
        body.addTextChangedListener(change);
        change.afterTextChanged(body.getText());
        add(form,text(Ux.DRAFT_LIFETIME,14,MUTED,false),6);
        add(form,text("Messages are queued for direct delivery. If the recipient has no known route, ask them to announce and try again.",14,MUTED,false),14);
        boolean beside = lowScreen();
        LinearLayout foot = beside ? row() : column();
        foot.setGravity(Gravity.BOTTOM);
        int side = beside ? dp(20) : gutter();
        // The warning's arrow and scrollbar stand in the gap to its right. Its text and the buttons keep their places.
        int aside = dp(12);
        foot.setPadding(side,0,beside ? side : side - aside,dp(10));
        LinearLayout warning = column();
        warning.setPadding(0,0,aside,0);
        addError(warning);
        // Keep the actions reachable even with a long link warning and the keyboard open.
        editorWarning = new WarningScroll(error) {
            @Override protected void onMeasure(int w, int h) {
                int space = root.getHeight() - root.getPaddingTop() - root.getPaddingBottom();
                int cap = space > 0 ? space / 3 : dp(90);
                // Beside the buttons it costs the draft no height up to theirs.
                if (beside) cap = Math.max(cap, dp(52));
                if (MeasureSpec.getMode(h) != MeasureSpec.UNSPECIFIED)
                    cap = Math.min(cap, MeasureSpec.getSize(h));
                super.onMeasure(w, MeasureSpec.makeMeasureSpec(cap, MeasureSpec.AT_MOST));
            }
        };
        editorWarning.addView(warning);
        if (beside) {
            // The cell keeps its width without a warning. Otherwise the buttons would move under a finger.
            LinearLayout cell = column();
            cell.addView(editorWarning,new LinearLayout.LayoutParams(-1,-2));
            foot.addView(cell,new LinearLayout.LayoutParams(aside,-2,3));
        } else foot.addView(editorWarning,new LinearLayout.LayoutParams(-1,-2));
        LinearLayout buttons = row();
        // Keep the unread indicator visible when the keyboard scrolls the editor header out of view.
        back = button("‹  Inbox",false,v -> showInbox());
        back.setContentDescription("Back to inbox");
        back.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        LinearLayout.LayoutParams gap = weighted();
        gap.rightMargin = dp(8);
        buttons.addView(back,gap);
        // Stop replaces the unavailable Send action after a direct radio loss.
        halt = button("Stop",false,v -> confirmStop());
        halt.setVisibility(View.GONE);
        buttons.addView(halt,weighted());
        sendShownAt = android.os.SystemClock.elapsedRealtime();
        action=button("Send message",true,v -> {
            if (Ux.justShown(sendShownAt, android.os.SystemClock.elapsedRealtime())) {
                toast("Send message has just appeared. Tap it again to send.");
                return;
            }
            String peer=Ux.address(app.recipient);
            if (peer == null) {
                recipient.setError("Use a 32-character LXMF delivery address"); return;
            }
            if (app.draft.trim().isEmpty() || app.draft.getBytes(StandardCharsets.UTF_8).length>2048) {
                body.setError("Write a message of up to 2048 bytes"); return;
            }
            hideKeyboard();
            String retry = app.reviewRetry(peer, app.draft);
            if (retry != null) {
                reviewRetry(peer, app.draft, retry);
                return;
            }
            String prompt = app.draftSendPrompt(peer, app.draft);
            if (prompt != null) {
                confirmDraftSend(peer, app.draft, prompt);
                return;
            }
            submitDraft(peer, app.draft);
        });
        buttons.addView(action,weighted());
        LinearLayout.LayoutParams place = beside ? new LinearLayout.LayoutParams(0,-2,4)
                : new LinearLayout.LayoutParams(-1,-2);
        place.topMargin = dp(8);
        if (!beside) place.rightMargin = aside;
        foot.addView(buttons,place);
        root.addView(foot,new LinearLayout.LayoutParams(-1,-2));
        if (editorPosition != null) restoreEditor(editorPosition);
    }

    private void submitDraft(String peer, String draft) {
        submitDraft(peer, draft, null);
    }

    private void submitDraft(String peer, String draft, String retryId) {
        if (app.listener != this || screen != 2 || !app.composing || isFinishing()) return;
        String why = app.send(peer, draft, retryId);
        if (why != null) {
            toast("Message not sent. " + why + " Your draft is kept.");
            changed("blocked");
        }
    }

    private void reviewRetry(String peer, String draft, String target) {
        if (sendDialog != null || app.unavailable(false) != null || app.listener != this) return;
        final String previous = app.draftRecipient.original();
        boolean retryable = target.matches("[0-9a-f]{64}");
        String message = "queued".equals(target)
                ? "This message is still queued. Wait for its status. Your draft is kept."
                : "Messenger cannot safely retry this message. Ask your contact whether it arrived. Your draft is kept.";
        if (retryable) {
            message = "Your contact may already have this message. Check with them first. "
                    + "Retry uses the same message ID to help prevent a second copy.\n\nRetry to\n"
                    + Ux.grouped(peer) + "?";
            if (app.draftRecipient.changed(peer))
                message = "This draft was addressed to\n" + Ux.grouped(previous) + ".\n\n" + message;
        }
        AlertDialog.Builder ask = new AlertDialog.Builder(this);
        LinearLayout content = reviewed(ask, retryable ? "Retry same message?" : "Message not sent", message);
        AlertDialog question = ask.create();
        addQuestionButton(content, retryable ? "Cancel" : "Back to draft", v -> question.cancel());
        final MessengerHost.CardRetry offer = retryable ? new MessengerHost.CardRetry(app, peer, draft, target) : null;
        if (retryable) addReconnectAction(content, "Retry", v -> {
            if (!showing(question, sendDialog) || app.listener != this || isFinishing()) return;
            question.dismiss();
            sendDialog = null;
            if (!TextUtils.equals(previous, app.draftRecipient.original()) || !offer.current(app)) {
                toast("Message status changed. Check your inbox.");
                return;
            }
            submitDraft(peer, draft, target);
        });
        draftRetry = offer;
        sendDialog = question;
        question.setOnDismissListener(d -> { if (d == sendDialog) sendDialog = null; });
        question.show();
    }

    private void confirmDraftSend(String peer, String draft, String prompt) {
        if (sendDialog != null || app.unavailable(false) != null || app.listener != this) return;
        String previous = app.draftRecipient.original();
        draftRetry = null;
        long shownAt = android.os.SystemClock.elapsedRealtime();
        sendDialog = new AlertDialog.Builder(this)
                .setTitle(app.draftRecipient.changed(peer) ? "Send to a different recipient?" : "Send again?")
                .setMessage(prompt)
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Send", (d, w) -> {
                    if (!showing(d, sendDialog)) return;
                    sendDialog = null;
                    if (Ux.justShown(shownAt, android.os.SystemClock.elapsedRealtime())) {
                        toast("Nothing was sent. Tap Send message again and read the question.");
                        return;
                    }
                    if (!TextUtils.equals(previous, app.draftRecipient.original())
                            || !peer.equals(Ux.address(app.recipient)) || !draft.equals(app.draft)) return;
                    // A late receipt can invalidate the warning even when neither field has changed.
                    if (!prompt.equals(app.draftSendPrompt(peer, draft))) {
                        toast("Send status changed. Check your inbox before sending again.");
                        return;
                    }
                    // Preserve the original recipient and retry warning on refusal.
                    submitDraft(peer, draft);
                }).show();
        sendDialog.setOnDismissListener(d -> { if (d == sendDialog) sendDialog = null; });
    }

    private void restoreEditor(Bundle pos) {
        ScrollView scroll = editorScroll;
        EditText field = pos.getInt("field") == 2 ? body : pos.getInt("field") == 1 ? recipient : null;
        if (field != null && !app.busy) {
            field.requestFocus();
            int n = field.length();
            field.setSelection(Math.min(n, Math.max(0, pos.getInt("start"))),
                    Math.min(n, Math.max(0, pos.getInt("end"))));
        }
        // Wait for text reflow, without asking Android to open the keyboard.
        scroll.post(() -> {
            if (editorScroll != scroll || app.listener != this) return;
            int y = pos.getInt("scroll");
            if (field != null && field.hasFocus()) {
                int offset = Math.min(pos.getInt("offset"), Math.max(0, scroll.getHeight() - field.getHeight()));
                y = field.getTop() - Math.max(0, offset);
            }
            scroll.scrollTo(0, y);
        });
    }

    private void refreshList() {
        JSONArray rows=app.inboxRows();
        if (rows == null) return;
        // The same rows gain, change or lose a badge as the engine learns what was saved.
        String key=app.marks+" "+rows;
        if (key.equals(rendered)) return;
        list.viewport.changed();
        latest.setVisibility(rows.length() == 0 ? View.GONE : View.VISIBLE);
        adapter.rows=rows;
        adapter.notifyDataSetChanged();
        action.setText(app.draft.isEmpty()?"New message":"Resume draft");
        // Keep the same message in view. If it was evicted, stay at the oldest available history.
        if (rows.length() > 0 && list.viewport.pending()) {
            if (app.anchor == null) list.setSelection(rows.length()-1);
            else {
                int at = position(rows, app.anchor);
                list.setSelectionFromTop(Math.max(0, at), at < 0 ? 0 : app.anchorTop);
            }
        }
        rendered=key;
    }

    private static int position(JSONArray rows, String id) {
        for (int i = 0; id != null && i < rows.length(); i++) {
            if (id.equals(rows.optJSONObject(i).optString("id"))) return i;
        }
        return -1;
    }

    private void closeCardRetry() {
        if (cardRetryDialog != null) cardRetryDialog.dismiss();
        cardRetryDialog = null;
        cardRetry = null;
    }

    private void reviewCardRetry(String peer, String text, String id) {
        if (cardRetryDialog != null || draftDialog != null || isFinishing() || app.state == null) return;
        MessengerHost.CardRetry offer = new MessengerHost.CardRetry(app, peer, text, id);
        if (!offer.current(app)) {
            toast("Check the message and connection before retrying.");
            return;
        }
        AlertDialog.Builder ask = new AlertDialog.Builder(this);
        LinearLayout content = reviewed(ask, "Retry same message?",
                "Your contact may already have this message. Check with them first. "
                + "Retry uses the same message ID to help prevent a second copy.");
        add(content, text("To", 14, MUTED, true), 16);
        TextView address = text(Ux.grouped(peer), 16, INK, false);
        address.setTextDirection(View.TEXT_DIRECTION_LTR);
        address.setTypeface(Typeface.MONOSPACE);
        add(content, address, 4);
        add(content, text("Original message", 14, MUTED, true), 16);
        TextView original = text(text, 16, INK, false);
        original.setBackground(shape(SENT, EDGE));
        original.setPadding(dp(12), dp(10), dp(12), dp(10));
        add(content, original, 4);
        AlertDialog question = ask.create();
        addQuestionButton(content, "Cancel", v -> question.cancel());
        addReconnectAction(content, "Retry", v -> {
            if (!showing(question, cardRetryDialog) || cardRetry != offer || app.listener != this
                    || screen != 1 || isFinishing()) return;
            closeCardRetry();
            String why = app.retryCard(offer);
            if (why != null) toast(why);
        });
        cardRetry = offer;
        cardRetryDialog = question;
        question.setOnDismissListener(d -> {
            if (d == cardRetryDialog) {
                cardRetryDialog = null;
                cardRetry = null;
            }
        });
        question.show();
    }

    private final class InboxAdapter extends BaseAdapter {
        JSONArray rows=new JSONArray();
        public int getCount() { return rows.length(); }
        public JSONObject getItem(int position) { return rows.optJSONObject(position); }
        public long getItemId(int position) { return position; }
        public View getView(int position,View recycled,ViewGroup parent) {
            JSONObject m=getItem(position);
            boolean out=m.optBoolean("outgoing");
            LinearLayout card=column();
            String messageId = m.optString("id");
            String peer = m.optString("peer");
            card.setTag(messageId);
            // Each rendered card owns its reply target. A delayed click can never
            // borrow a different message from a reused list position.
            if (this == adapter && parent == list) {
                card.setOnClickListener(v -> {
                    if (screen != 1 || this != adapter || app.listener != MainActivity.this) return;
                    JSONObject current = getItem(position);
                    if (v.getParent() != list || !v.isAttachedToWindow()
                            || list.getPositionForView(v) != position || current == null
                            || !Ux.sameRow(messageId, peer, current.optString("id"), current.optString("peer"))) {
                        toast("The list changed. Tap the message again.");
                        return;
                    }
                    String shown = m.optString("state");
                    String blocked = Ux.cardBlock(out, shown, current.optString("state"),
                            app.draft.isEmpty() && app.recipient.isEmpty(), m.has("retry_ts"));
                    if (blocked != null) {
                        toast(blocked);
                        return;
                    }
                    if (out && "unconfirmed".equals(shown)) {
                        // reviewCardRetry checks the exact ID, text and current session again.
                        reviewCardRetry(peer, m.optString("text"), messageId);
                        return;
                    }
                    showEditor(peer);
                });
                card.setFocusable(false);
            }
            card.setPadding(dp(14),dp(11),dp(14),dp(12));
            card.setBackground(shape(out ? SENT : CARD, EDGE));
            TextView label=text((out?"To  ":"From  ")+peer,13,out?MINT:MUTED,false);
            label.setTypeface(Typeface.MONOSPACE);
            card.addView(label);
            add(card,text(m.optString("text"),17,INK,false),6);
            String state=m.optString("state");
            String date = screen == SAVED ? DateFormat.format("MMM d, yyyy HH:mm",
                    new Date(m.optLong("timestamp") * 1000L)).toString() : when(m.optLong("timestamp"));
            String mark = app.mark(m);
            add(card,text(date+"   ·   "+Ux.rowStatus(state,mark),13,
                    mark!=null||state.equals("failed")||state.equals("unconfirmed")?ALERT:MUTED,false),8);
            return card;
        }
    }

    private static String when(long seconds) {
        return DateFormat.format("MMM d, HH:mm", new Date(seconds*1000L)).toString();
    }

    /** Send lies under these too. The list, its switch and the route question never outlive the editor or a pause. */
    private void closePeers() {
        if (peerDialog != null) peerDialog.dismiss();
        peerDialog = null;
        peerRows = null;
        peersChanged = null;
        listen = null;
        shownPeers.clear();
        if (routeDialog != null) routeDialog.dismiss();
        routeDialog = null;
        routeReview = null;
    }

    /**
     * Addresses heard in announcements, only while the user has turned listening on here. Opening the list or
     * refreshing it reads the last status and sends nothing. A row fills the address and never sends.
     */
    private void openPeers() {
        if (!canChooseSender() || peerDialog != null || senderDialog != null || changeDialog != null || routeDialog != null) return;
        LinearLayout content = column();
        content.setBackgroundColor(BG);
        content.setPadding(dp(20), dp(12), dp(20), dp(12));
        // Always as tall as the window allows, as Recent senders is. The switch and the buttons then never move.
        content.setMinimumHeight(getResources().getDisplayMetrics().heightPixels);
        TextView title = text("Discovered peers", 20, INK, true);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        add(content, title, 0);
        peerDialog = new AlertDialog.Builder(this).setView(content).create();
        AlertDialog opened = peerDialog;
        listen = button("", false, v -> switchListening(opened));
        listen.setSingleLine(false);
        add(content, listen, 8);
        peersChanged = text(Ux.SENDERS_CHANGED, 14, MINT, false);
        peersChanged.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(content, peersChanged, 4);
        ScrollView scroll = new ScrollView(this);
        scroll.setScrollbarFadingEnabled(false);
        peerRows = column();
        scroll.addView(peerRows);
        content.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout actions = row();
        actions.addView(button("Cancel", false, v -> {
            opened.cancel();
            guardSend();
        }), weighted());
        actions.addView(button("Refresh list", false, v -> {
            if (showing(opened, peerDialog) && canChooseSender()) listPeers();
        }), weighted());
        add(content, actions, 8);
        opened.setOnDismissListener(d -> {
            guardSend();
            if (d == peerDialog) {
                peerDialog = null;
                peerRows = null;
                peersChanged = null;
                listen = null;
                shownPeers.clear();
            }
        });
        listPeers();
        opened.show();
        refreshPeers("view");
    }

    /** The one way listening starts or ends. Off at every start, and never switched by a status. */
    private void switchListening(AlertDialog source) {
        if (!showing(source, peerDialog) || !canChooseSender()) return;
        // The list opens under a finger, and the label changes under one.
        if (Ux.justShown(peersShownAt, android.os.SystemClock.elapsedRealtime())) {
            toast("Listening is unchanged. Read the button, then tap again.");
            return;
        }
        String why = app.setDiscovery(!PeerList.listening(app.state));
        if (why != null) toast("Listening is unchanged. " + why);
    }

    /** Only opening the list, Refresh list and the user's own switch replace the rows. A status never does. */
    private void listPeers() {
        java.util.List<PeerList.Peer> peers = PeerList.peers(app.state);
        shownPeers.clear();
        shownPeers.addAll(PeerList.addresses(app.state));
        peersShownAt = android.os.SystemClock.elapsedRealtime();
        // Hidden, with its space kept.
        peersChanged.setVisibility(View.INVISIBLE);
        peerRows.removeAllViews();
        ((ScrollView) peerRows.getParent()).scrollTo(0, 0);
        add(peerRows, text(PeerList.ABOUT, 14, MUTED, false), 4);
        add(peerRows, text(peers == null || peers.isEmpty() ? PeerList.empty(app.state) : PeerList.summary(app.state),
                16, INK, false), 8);
        if (peers == null) return;
        AlertDialog source = peerDialog;
        // Each row keeps its own full address and the identity it was listed under, never a position.
        String session = app.state.optString("address");
        long epoch = app.identityConflictEpoch;
        for (PeerList.Peer peer : peers) {
            String address = peer.address;
            Button item = button(PeerList.row(peer), false, v -> {
                if (v.getParent() == peerRows) selectPeer(source, address, session, epoch);
            });
            item.setSingleLine(false);
            add(peerRows, item, 8);
        }
    }

    private boolean peerListed(String peer, String session, long epoch) {
        return session.equals(app.state.optString("address")) && epoch == app.identityConflictEpoch
                && PeerList.listed(app.state, peer);
    }

    private void selectPeer(AlertDialog source, String peer, String session, long epoch) {
        if (!showing(source, peerDialog) || !canChooseSender()) return;
        if (Ux.justShown(peersShownAt, android.os.SystemClock.elapsedRealtime())) {
            toast("The list has just appeared. Read it, then choose.");
            return;
        }
        // The rows can be older than what is heard now. Say so with the list still open.
        if (!peerListed(peer, session, epoch)) { toast(PeerList.GONE); return; }
        source.dismiss();
        guardSend();
        if (!app.draftRecipient.confirmPicker(app.recipient, app.draft, peer)) {
            fillPeer(peer, session, epoch);
            return;
        }
        // The question a recent sender gets, in the same field, so pause and a new editor close it the same way.
        String draft = app.draft, entered = app.recipient, previous = app.draftRecipient.original();
        long shownAt = android.os.SystemClock.elapsedRealtime();
        changeDialog = new AlertDialog.Builder(this).setTitle("Change draft recipient?")
                .setMessage("Keep this unsent message and address it to\n\n" + Ux.grouped(peer)
                        + "\n\nThis address was heard in an announcement and is not verified. "
                        + "Review the destination before tapping Send message.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Change recipient", (d, w) -> {
                    if (!showing(d, changeDialog)) return;
                    guardSend();
                    if (read(shownAt, "The address is unchanged.") && draft.equals(app.draft) && entered.equals(app.recipient)
                            && TextUtils.equals(previous, app.draftRecipient.original())) fillPeer(peer, session, epoch);
                }).show();
        changeDialog.setOnDismissListener(d -> {
            guardSend();
            if (d == changeDialog) changeDialog = null;
        });
    }

    private void fillPeer(String peer, String session, long epoch) {
        if (!canChooseSender()) return;
        if (!peerListed(peer, session, epoch)) {
            toast("That address is no longer in the list. Choose again.");
            return;
        }
        recipient.setText(peer);
        if (!app.draft.isEmpty()) app.draftRecipient.approve(peer);
        recipient.setSelection(recipient.length());
        reveal(review);
    }

    /** The route button and line belong to the whole address in the field, and never to this phone's own. */
    private void refreshRoute() {
        if (route == null) return;
        String peer = Ux.address(app.recipient);
        boolean other = peer != null && app.state != null && !peer.equals(app.state.optString("address"));
        String note = other ? app.routeNote(peer) : null, words = note == null ? "" : note;
        route.setVisibility(other ? View.VISIBLE : View.GONE);
        enable(route, other && app.unavailable(false) == null);
        routeLine.setVisibility(note == null ? View.GONE : View.VISIBLE);
        if (!TextUtils.equals(routeLine.getText(), words)) routeLine.setText(words);
    }

    /** Every event. The switch and the route line follow the status. The rows wait for Refresh list. */
    private void refreshPeers(String event) {
        refreshRoute();
        enable(discover, !app.busy && !app.stopping);
        if (routeDialog != null && !routeReview.current(app)) {
            routeDialog.dismiss();
            routeDialog = null;
            routeReview = null;
            toast("Route question closed. The address or the connection changed. Nothing was requested.");
        }
        if (event.equals("set_discovery") && app.peerNote != null) toast("Listening is unchanged. " + app.peerNote);
        if (peerDialog == null || !peerDialog.isShowing()) return;
        String label = PeerList.listening(app.state) ? "Listening: on. Tap to turn off" : "Listening: off. Tap to turn on";
        if (!TextUtils.equals(listen.getText(), label)) {
            listen.setText(label);
            peersShownAt = android.os.SystemClock.elapsedRealtime();
        }
        enable(listen, app.unavailable(false) == null);
        // The user's own switch empties the list, so its rows go at once. Anything else only says that it changed.
        if (event.equals("set_discovery") && app.peerNote == null) listPeers();
        else peersChanged.setVisibility(PeerList.addresses(app.state).equals(shownPeers) ? View.INVISIBLE : View.VISIBLE);
    }

    /** One question for one address. Its two answers are the only way a route is ever requested from here. */
    private void confirmRoute() {
        String peer = Ux.address(app.recipient);
        if (peer == null || !canChooseSender() || routeDialog != null || peerDialog != null || senderDialog != null
                || changeDialog != null || sendDialog != null) return;
        MessengerHost.RouteReview asked = new MessengerHost.RouteReview(app, peer);
        if (!asked.current(app)) {
            String why = app.unavailable(false);
            toast("Route not requested. " + (why != null ? why : "Check the address."));
            return;
        }
        AlertDialog.Builder ask = new AlertDialog.Builder(this);
        LinearLayout content = reviewed(ask, "Look up a route?", PeerList.question(peer));
        AlertDialog question = ask.create();
        addQuestionButton(content, "Cancel", v -> question.cancel());
        addReconnectAction(content, "Look up route", v -> requestRoute(question, asked, false));
        addReconnectAction(content, "Forget stored route and look up", v -> requestRoute(question, asked, true));
        routeReview = asked;
        routeDialog = question;
        question.setOnDismissListener(d -> {
            guardSend();
            if (d == routeDialog) {
                routeDialog = null;
                routeReview = null;
            }
        });
        question.show();
    }

    private void requestRoute(AlertDialog question, MessengerHost.RouteReview asked, boolean refresh) {
        if (!showing(question, routeDialog) || app.listener != this || screen != 2 || isFinishing()) return;
        question.dismiss();
        routeDialog = null;
        routeReview = null;
        guardSend();
        String why = app.requestRoute(asked, refresh);
        if (why != null) toast("Route not requested. " + why);
    }

    private void notices() {
        try (InputStream stream=getAssets().open("THIRD_PARTY.txt");
             java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream()) {
            byte[] buf=new byte[8192];
            int count;
            while ((count=stream.read(buf))!=-1) out.write(buf,0,count);
            noticesDialog = new AlertDialog.Builder(this).setTitle("Open-source notices")
                    .setMessage(out.toString("UTF-8")).setPositiveButton("Close",null).show();
        } catch (IOException e) { toast("Notices unavailable"); }
    }

    /** Scrolls a warning, with an arrow beside it while its text goes on below. The arrow is only drawn:
     * it takes no space, focus or touch, and moves nothing. */
    private class WarningScroll extends ScrollView {
        private final TextView warning;
        private final Paint ink = new Paint(Paint.ANTI_ALIAS_FLAG);

        WarningScroll(TextView warning) {
            super(MainActivity.this);
            this.warning = warning;
            ink.setColor(ALERT);
            setScrollbarFadingEnabled(false);
        }

        @Override protected void onLayout(boolean changed, int l, int t, int r, int b) {
            super.onLayout(changed, l, t, r, b);
            invalidate();  // A new warning can move its end without changing this view.
        }

        @Override public void onDrawForeground(Canvas canvas) {
            super.onDrawForeground(canvas);
            int end = getScrollY() + getHeight();
            if (warning.getVisibility() != View.VISIBLE || warning.getBottom() <= end) return;
            // Between the text and the scrollbar.
            float x = warning.getRight(), w = Math.max(dp(8), getWidth() - getVerticalScrollbarWidth() - x);
            float tip = end - dp(2), top = tip - w * 1.5f, neck = tip - w * .7f;
            Path arrow = new Path();
            arrow.moveTo(x + w * .35f, top);
            arrow.lineTo(x + w * .65f, top);
            arrow.lineTo(x + w * .65f, neck);
            arrow.lineTo(x + w, neck);
            arrow.lineTo(x + w / 2, tip);
            arrow.lineTo(x, neck);
            arrow.lineTo(x + w * .35f, neck);
            arrow.close();
            canvas.drawPath(arrow, ink);
        }
    }

    private void addError(LinearLayout area) {
        error = text("",15,ALERT,false);
        error.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(area,error,10);
        approve = button("Approve Wi-Fi network", false, v -> approveWifi());
        approve.setVisibility(View.GONE);
        add(area,approve,8);
    }
    private int dp(int x) { return Math.round(x*getResources().getDisplayMetrics().density); }
    private void toast(String s) { Toast.makeText(this,s,Toast.LENGTH_SHORT).show(); }
    private void hideKeyboard() {
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(root.getWindowToken(),0);
    }
    private GradientDrawable shape(int color,int border) {
        GradientDrawable s=new GradientDrawable();
        s.setColor(color); s.setCornerRadius(dp(13)); s.setStroke(dp(1),border);
        return s;
    }
    private LinearLayout column() {
        LinearLayout v=new LinearLayout(this);
        v.setOrientation(LinearLayout.VERTICAL);
        return v;
    }
    private LinearLayout row() {
        LinearLayout v=new LinearLayout(this);
        v.setGravity(Gravity.CENTER_VERTICAL);
        return v;
    }
    private LinearLayout.LayoutParams weighted() { return new LinearLayout.LayoutParams(0,-2,1); }
    private void add(LinearLayout parent,View v,int gap) {
        LinearLayout.LayoutParams spec=new LinearLayout.LayoutParams(-1,-2);
        spec.topMargin=dp(gap);
        parent.addView(v,spec);
    }
    private LinearLayout form() {
        ScrollView scroller=new ScrollView(this);
        scroller.setFillViewport(true);
        root.addView(scroller,new LinearLayout.LayoutParams(-1,-1));
        LinearLayout v=column();
        v.setPadding(gutter(),dp(18),gutter(),dp(32));
        scroller.addView(v);
        return v;
    }
    private boolean lowScreen() {
        android.content.res.Configuration now = getResources().getConfiguration();
        return Ux.lowScreen(now.screenWidthDp, now.screenHeightDp);
    }
    private int gutter() { return Math.max(dp(20),(getResources().getDisplayMetrics().widthPixels-dp(510))/2); }
    private EditText field(LinearLayout parent,String label,String hint,int max) {
        EditText e=new EditText(this);
        e.setId(View.generateViewId());
        e.setSaveEnabled(false);
        TextView title=text(label,14,MUTED,true);
        title.setLabelFor(e.getId());
        add(parent,title,18);
        e.setHint(hint);
        e.setHintTextColor(0xff97adbd);
        e.setSingleLine(true);
        e.setFilters(new InputFilter[]{new InputFilter.LengthFilter(max)});
        e.setTextColor(INK); e.setTextSize(16);
        e.setPadding(dp(14),dp(12),dp(14),dp(12));
        e.setMinHeight(dp(52));
        e.setBackground(shape(CARD,EDGE));
        add(parent,e,6);
        return e;
    }
    private TextView text(String s,int size,int color,boolean bold) {
        TextView t=new TextView(this);
        t.setText(s); t.setTextSize(size); t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }
    private Button button(String title,boolean primary,View.OnClickListener handler) {
        Button b=new Button(this);
        b.setText(title); b.setAllCaps(false);
        b.setTextSize(primary?17:14); b.setTextColor(primary?BG:INK);
        b.setMinWidth(0); b.setMinimumWidth(0);
        b.setMinHeight(dp(primary?52:48));
        b.setPadding(dp(4),dp(7),dp(4),dp(7));
        b.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x331ba88c),
                shape(primary?MINT:CARD,primary?MINT:EDGE),null));
        b.setOnClickListener(handler);
        return b;
    }
}
