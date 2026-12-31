package org.seaforged.rnode.messenger;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.os.SystemClock;
import android.text.InputType;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/**
 * "Leave a message": one reviewed deposit on a private mailbox node, or the local clearing of an earlier
 * unresolved one. Private build only. It does nothing without a Delegate and takes no text from the
 * ordinary editor. Every method runs on the main thread, except Approval's two, which any thread may call.
 */
public final class LeaveMessage {
    static final int SECONDS = 180;       // mailbox_submit accepts no longer approval.
    private static final int MAX_BYTES = 2048;  // messenger.MAX_TEXT

    /** The open profile and its route. A change of either, or a restored link, needs a new generation. */
    static final class Session {
        final String profile;
        final long generation;

        Session(String profile, long generation) {
            this.profile = profile;
            this.generation = generation;
        }

        private boolean same(Session other) {
            return other != null && profile.equals(other.profile) && generation == other.generation;
        }
    }

    /** One tap for one operation. Once allowed() has said no it never says yes again. */
    public static final class Approval {
        private final long until = SystemClock.elapsedRealtime() + SECONDS * 1000L;
        private volatile boolean revoked;

        // Revocation only. The engine asks this before it looks at its own deadline. An expiry reported here
        // would turn its no_receipt into cancelled.
        public boolean allowed() { return !revoked; }

        /** Time left, also counted during sleep. Nothing may start at zero or below. */
        public double seconds() { return (until - SystemClock.elapsedRealtime()) / 1000.0; }

        private void revoke() { revoked = true; }
    }

    /** Main thread, exactly once per started operation. null: the outcome could not be read. */
    interface Reply { void done(JSONObject value); }

    /**
     * Supplied by the caller. Each operation returns null once started, or a short reason if nothing was started
     * (then no reply follows). The replies are those of deposit() in linux/app.py.
     */
    interface Delegate {
        /** null unless a connected session is in the foreground. A running operation does not make it null. */
        Session session();

        /** Local lookup. {"status":"review","marker":null or 64 hex digits,"retryable":boolean}. */
        String inspect(Approval approval, Session session, String recipient, String node, Reply reply);

        /** One submission. {"status":SubmitResult.status,"handed_over":boolean}. */
        String leave(Approval approval, Session session, String recipient, String node, String text, Reply reply);

        /** Local clearing of exactly this marker. It must send nothing. {"status":"resolved"}. */
        String resolve(Approval approval, Session session, String recipient, String node, String marker, Reply reply);

        /** Read the original local message for this marker. It must send nothing. */
        String reviewRetry(Approval approval, Session session, String recipient, String node, String marker, Reply reply);

        /** One explicit retry of this marker's original encrypted envelope. No editor text is accepted. */
        String retry(Approval approval, Session session, String recipient, String node, String marker, Reply reply);

        /** Hold the fields in memory for this session's profile. why is told once on return, null for nothing to tell. */
        void keep(Session session, String[] values, String why);

        /** The fields held for the open session, once, or null. */
        MessengerHost.Typed kept();

        /** The user closed a result. Until then an outcome has to be kept, and shown again after a pause. */
        void seen();
    }

    private enum Action { INSPECT, LEAVE, RESOLVE, REVIEW_RETRY, RETRY }

    private final Activity owner;
    private final Delegate delegate;
    private final Session session;
    private AlertDialog dialog;
    private Approval approval;  // set while an operation runs
    private String recipient = "", node = "", text = "", marker;
    private String retryText, returned;
    private boolean retryable;
    private EditText[] inputs;  // while the form is shown
    private boolean started;  // a submission, retry or clearing began, so its outcome explains itself
    private boolean open = true;

    private LeaveMessage(Activity owner, Delegate delegate, Session session) {
        this.owner = owner;
        this.delegate = delegate;
        this.session = session;
    }

    static boolean available(Delegate delegate) { return delegate != null && delegate.session() != null; }

    /** Opens the editor, with fields kept from an interruption, and requests nothing. null if unavailable. */
    static LeaveMessage open(Activity owner, Delegate delegate) {
        Session session = delegate == null ? null : delegate.session();
        if (session == null) return null;
        LeaveMessage made = new LeaveMessage(owner, delegate, session);
        MessengerHost.Typed kept = delegate.kept();
        if (kept != null) {
            made.recipient = kept.values[0];
            made.node = kept.values[1];
            made.text = kept.values[2];
            made.returned = kept.why;
        }
        made.form(null);
        return made;
    }

    boolean isOpen() { return open; }

    /** Call for every session event: a changed profile, route or link ends the review and its approval. */
    void changed() { if (open && !current()) interrupt("the connection changed"); }

    /** Call on pause and on Stop, before the session goes. It cannot recall what was handed over. */
    void close() { if (open) interrupt("you left the screen"); }

    /** Typed fields survive. The review and its approval do not. */
    private void interrupt(String why) {
        keep(started ? null : why);
        end();
    }

    private void keep(String why) {
        String[] now = inputs == null ? new String[]{recipient, node, text} : new String[]{inputs[0].getText().toString(),
                inputs[1].getText().toString(), inputs[2].getText().toString()};
        if (!(now[0] + now[1] + now[2]).isEmpty()) delegate.keep(session, now, why);
    }

    /** Cancel after the form goes back on one step, not on what was typed. */
    private void cancelled() {
        keep(null);
        end();
    }

    private void end() {
        open = false;
        if (approval != null) approval.revoke();
        approval = null;
        if (dialog != null) dialog.dismiss();
        dialog = null;
    }

    private boolean current() { return open && session.same(delegate.session()); }

    // ---- screens ----

    private void form(String problem) {
        retryable = false;
        retryText = null;
        LinearLayout area = column();
        if (returned != null) line(area, MailboxText.closed(returned));
        returned = null;
        line(area, "Write a new message for a private test mailbox. The recipient has to fetch it. This is separate from "
                + "Send message and never uses your draft. Leave the text empty to check only for an earlier attempt.\n\n"
                + "Cancel here discards this text. If you leave this screen, it stays in memory until Messenger closes, "
                + "and needs a new review.");
        EditText to = field(area, "Recipient’s delivery address", recipient, true);
        EditText relay = field(area, "Mailbox operator’s node address", node, true);
        EditText body = field(area, "Message", text, false);
        AlertDialog form = show("Leave a message", area, "Review", null, "Cancel", this::end);
        inputs = new EditText[]{to, relay, body};
        if (problem != null) refuse(body, problem);
        form.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            if (form != dialog) return;
            String peer = Ux.address(to.getText().toString()), keeper = Ux.address(relay.getText().toString());
            if (!MailboxText.valid(session.profile, peer, keeper)) {
                refuse(peer == null || peer.equals(session.profile) ? to : relay,
                        "Use a distinct 32-digit hexadecimal address");
                return;
            }
            String typed = body.getText().toString();
            if (typed.indexOf('\0') >= 0 || !StandardCharsets.UTF_8.newEncoder().canEncode(typed)) {
                refuse(body, "This text has a character that cannot be sent");
                return;
            }
            if (bytes(typed) > MAX_BYTES) {
                refuse(body, "Use at most " + MAX_BYTES + " bytes. This is " + bytes(typed) + ".");
                return;
            }
            recipient = peer;
            node = keeper;
            text = typed;
            start(Action.INSPECT);
        });
    }

    private void review() {
        LinearLayout area = addresses();
        line(area, "Message (" + bytes(text) + " bytes)\n" + text);
        line(area, "The operator can see the recipient, the time and the size. The operator decides how long the node "
                + "keeps the message. It can expire before the recipient fetches it.\n\n"
                + "This phone first saves the original text and envelope, encrypted. It removes them if the node "
                + "acknowledges this first attempt or rejects it, or if nothing was handed over. Otherwise the original "
                + "and a warning stay until you clear it. A later retry never removes them.\n\n"
                + "Submit once allows one attempt, for up to three minutes. Keep Messenger open. Leaving, Stop or a "
                + "changed connection ends it. A message already handed over cannot be recalled.\n\n"
                + "The node’s answer cannot confirm storage or delivery.");
        confirm("Review message", area, "This is a private lab test. The recipient agreed to use this node, and I "
                + "checked both addresses with their owners.", "Submit once", Action.LEAVE);
    }

    private void earlier() {
        if (retryable) {
            LinearLayout area = addresses();
            line(area, "The earlier attempt is unconfirmed. The node may hold a copy. This phone kept the original "
                    + "encrypted message for an explicit retry. Review its original text before choosing whether to retry.\n\n"
                    + "Clearing removes both the warning and the saved original. A newly composed message may be a duplicate.");
            AlertDialog choices = show("Earlier attempt", area, "Review retry", "Clear warning", this::clearReview,
                    "Cancel", this::cancelled);
            choices.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
                if (choices == dialog) start(Action.REVIEW_RETRY);
            });
            return;
        }
        clearReview();
    }

    private void clearReview() {
        LinearLayout area = addresses();
        line(area, "An earlier attempt to this recipient and node is unresolved. The node or the recipient may have a copy."
                + (retryable ? "" : " This phone has no original it can read, so this attempt cannot be retried.")
                + "\n\nClearing removes both the warning and any saved original from this phone. This message can then no "
                + "longer be retried. It sends nothing and cannot recall a copy.\n\nAsk the recipient first if you can. "
                + "If they are offline, you can cancel and leave the warning here until they answer.");
        confirm("Earlier attempt", area, "I understand that the recipient may or may not have this message, and that a new "
                + "message may be a duplicate.",
                "Clear warning", Action.RESOLVE);
    }

    private void retryReview() {
        LinearLayout area = addresses();
        line(area, "Original message (" + bytes(retryText) + " bytes)\n" + retryText);
        line(area, "The recipient may already have this message. This retries the original encrypted envelope and "
                + "message ID once, for up to three minutes. Keep Messenger open. Leaving, Stop or a changed connection "
                + "ends this attempt. A copy already handed over cannot be recalled.\n\n"
                + "A node that remembers this message ID can acknowledge the retry without storing it again, even if its "
                + "copy has expired. The node’s answer cannot confirm storage or delivery.\n\n"
                + "The original stays on this phone, whatever the node answers, until you clear the warning.");
        confirm("Review original message", area, "I reviewed the original text and both addresses. I want to retry "
                + "this same message once, knowing the recipient may already have it.", "Retry same message", Action.RETRY);
    }

    /** The step forward stays off until the box is ticked, so a second tap on Review cannot take it. */
    private void confirm(String title, LinearLayout area, String consent, String go, Action action) {
        CheckBox agree = new CheckBox(owner);
        agree.setText(consent);
        agree.setSaveEnabled(false);
        area.addView(agree);
        AlertDialog review = show(title, area, go, action == Action.RETRY ? this::earlier : () -> form(null),
                "Cancel", this::cancelled);
        Button step = review.getButton(AlertDialog.BUTTON_POSITIVE);
        step.setEnabled(false);
        agree.setOnCheckedChangeListener((v, on) -> step.setEnabled(on));
        step.setOnClickListener(v -> { if (review == dialog && agree.isChecked()) start(action); });
    }

    private void start(Action action) {
        if (!current()) { changed(); return; }
        Approval mine = approval = new Approval();
        boolean sends = action == Action.LEAVE || action == Action.RETRY;
        started = sends || action == Action.RESOLVE;
        say(action == Action.LEAVE ? "Submitting once" : action == Action.RETRY ? "Retrying original message"
                        : action == Action.RESOLVE ? "Clearing the warning" : "Checking this phone",
                sends ? "This can take up to three minutes. Keep Messenger open. Cancel stops further steps "
                        + "but cannot recall a message already handed over." : "Nothing is sent.",
                "Cancel", () -> cancel(action));
        Reply reply = value -> { if (mine == approval) answered(action, value); };
        String why = action == Action.LEAVE ? delegate.leave(mine, session, recipient, node, text, reply)
                : action == Action.RESOLVE ? delegate.resolve(mine, session, recipient, node, marker, reply)
                : action == Action.REVIEW_RETRY ? delegate.reviewRetry(mine, session, recipient, node, marker, reply)
                : action == Action.RETRY ? delegate.retry(mine, session, recipient, node, marker, reply)
                : delegate.inspect(mine, session, recipient, node, reply);
        if (why != null && mine == approval) {
            spend();
            result("Not started. Nothing was submitted" + (action == Action.RESOLVE ? " or cleared. " : ". ") + why);
        }
    }

    /** What already happened is still worth knowing, so the answer to a cancelled operation is shown. */
    private void cancel(Action action) {
        approval.revoke();
        if (action == Action.INSPECT || action == Action.REVIEW_RETRY) cancelled();
        else say("Cancelling", "No further step will start. Waiting for the outcome.", "Close", this::cancelled);
    }

    private void spend() {
        approval.revoke();
        approval = null;
    }

    private void answered(Action action, JSONObject value) {
        boolean cancelled = !approval.allowed();
        spend();
        if (action == Action.LEAVE && !unsent(value)) text = "";
        if (action == Action.LEAVE || action == Action.RETRY || action == Action.RESOLVE) {
            result(action == Action.RESOLVE ? cleared(value) : action == Action.RETRY ? retried(value) : summary(value));
            return;
        }
        if (cancelled || !current()) { interrupt("the connection changed"); return; }
        if (action == Action.REVIEW_RETRY) {
            Object original = value == null ? null : value.opt("text");
            if (value == null || !"retry_review".equals(value.opt("status")) || !marker.equals(value.opt("marker"))
                    || !(original instanceof String)) {
                result("Could not read the original message. Nothing was retried. Check storage and review again.");
                return;
            }
            String restored = (String) original;
            if (restored.trim().isEmpty() || restored.indexOf('\0') >= 0
                    || !StandardCharsets.UTF_8.newEncoder().canEncode(restored) || bytes(restored) > MAX_BYTES) {
                result("Could not read the original message. Nothing was retried. Check storage and review again.");
                return;
            }
            retryText = restored;
            retryReview();
            return;
        }
        Object found = value == null || !"review".equals(value.opt("status")) ? null : value.opt("marker");
        marker = found instanceof String && ((String) found).matches("[0-9a-f]{64}") ? (String) found : null;
        retryable = marker != null && Boolean.TRUE.equals(value.opt("retryable"));
        if (marker != null) earlier();
        // Only an explicit null says there is none. Anything else proves nothing and must not lead to a review.
        else if (found != JSONObject.NULL) result("Could not check for an earlier attempt. Nothing was submitted. Check storage.");
        else if (text.trim().isEmpty()) form("No earlier attempt found. Write a message to continue.");
        else review();
    }

    private void result(String words) {
        say("Mailbox result", words, "Close", () -> {
            // A text that was not submitted is offered again. Anything else is finished.
            if (text.isEmpty()) end();
            else cancelled();
            delegate.seen();
        });
    }

    // ---- what an answer proves ----

    private static final String UNKNOWN = "The node may hold a copy. Ask the recipient before you send this again.";
    private static final String KEPT = " This phone keeps an earlier-attempt warning until you clear it.";

    /** The engine's own word that nothing was handed over. A missing or contradictory answer is not that. */
    static boolean unsent(JSONObject value) {
        String status = value == null ? "" : value.optString("status");
        return !status.isEmpty() && Boolean.FALSE.equals(value.opt("handed_over"))
                && !status.equals("accepted") && !status.equals("transferred") && !status.equals("no_receipt");
    }

    /** The outcome of leave(), the first attempt. It never claims storage or delivery. */
    static String summary(JSONObject value) {
        Object handed = value == null ? null : value.opt("handed_over");
        String status = value == null ? "" : value.optString("status");
        if (Boolean.TRUE.equals(handed)) {
            switch (status) {
                case "accepted":
                    return "Accepted: the node acknowledged the message. Storage and delivery to the recipient are "
                            + "unconfirmed. Ask the recipient before you send this again.";
                case "transferred":
                    return "Transferred: the node received all the data but did not acknowledge the message. Storage and "
                            + "delivery to the recipient are unconfirmed. " + UNKNOWN + KEPT;
                case "no_receipt":
                    return "No receipt: the message was handed over, but no acknowledgment came back. " + UNKNOWN + KEPT;
                case "rejected":
                    return "Rejected: the node received the message and refused its stamp. Nothing is sent again. "
                            + "Ask the operator.";
                case "storage_failed":
                    return "Outcome unknown: the message was handed over, but this phone could not update its record. "
                            + UNKNOWN + " Check storage.";
                default:
                    return "Outcome unknown: the message was at least partly handed over. " + UNKNOWN + KEPT;
            }
        }
        // A missing or contradictory answer is never read as nothing sent.
        if (!unsent(value)) {
            return "Outcome unknown. " + UNKNOWN + " Open Leave a message to check for an earlier attempt.";
        }
        return "Not submitted: the message was not handed over. " + refusal(status);
    }

    /** Why nothing left the phone in this attempt. */
    private static String refusal(String status) {
        String why;
        switch (status) {
            case "insufficient_time": why = "Too little time was left to wait for an acknowledgment. Start a new review."; break;
            case "unresolved": why = "An earlier attempt or an unconfirmed direct message is unresolved. Ask the recipient first."; break;
            case "cancelled": why = "The approval ended first."; break;
            case "expired": why = "The three minutes ran out. Start a new review."; break;
            case "busy": why = "Another mailbox operation is running."; break;
            case "too_large": why = "The message is too large for this node."; break;
            case "refused": why = "The node declined the transfer. Ask the operator."; break;
            case "unsupported_cost": why = "The node or the recipient asks for a larger stamp than this phone will compute."; break;
            case "stamp_failed": why = "The message stamp could not be prepared."; break;
            case "storage_failed": why = "Check this phone’s storage."; break;
            default: why = "Check the connection. Ask the recipient and the operator to announce, then start a new review.";
        }
        return why;
    }

    private static final String CHECK = " Open Leave a message to check for the earlier attempt.";

    /** The outcome of retry(). No answer to a retry removes the saved original. Only resolve() does. */
    static String retried(JSONObject value) {
        Object handed = value == null ? null : value.opt("handed_over");
        String status = value == null ? "" : value.optString("status");
        // A missing or contradictory answer proves nothing, not even what this phone still holds.
        if (status.isEmpty() || !(Boolean.TRUE.equals(handed) || unsent(value))) {
            return "Retry outcome unknown. The node may hold a copy." + CHECK;
        }
        // These can mean that this phone could not read or find its record.
        boolean unread = status.equals("unavailable") || status.equals("storage_failed") || status.equals("invalid_grant")
                || status.equals("error");
        String held = unread ? CHECK : " The original message is still on this phone, with its warning, until you clear it.";
        if (!(Boolean) handed) {
            return "Not retried: this retry was not handed over. The earlier attempt may still have reached the node. "
                    + refusal(status) + held;
        }
        switch (status) {
            case "accepted":
                return "Retry acknowledged: the node received this retry. It may acknowledge a repeated message without "
                        + "storing it, so this does not prove storage or delivery." + held + " Ask the recipient when you can.";
            case "transferred":
                return "Retry transferred: the node received all the data but did not acknowledge it. Storage and delivery "
                        + "are unconfirmed." + held;
            case "no_receipt":
                return "No receipt for this retry: it was handed over, but no acknowledgment came back. The node may hold "
                        + "a copy." + held;
            case "rejected":
                return "Retry rejected: the node received this retry and refused its stamp. The earlier attempt may still "
                        + "have reached the node. Ask the operator." + held;
            default:
                return "Retry outcome unknown: it was at least partly handed over. The node may hold a copy." + held
                        + (status.equals("storage_failed") ? " Check this phone’s storage." : "");
        }
    }

    /** The outcome of resolve(). */
    static String cleared(JSONObject value) {
        if (value != null && "resolved".equals(value.opt("status"))) {
            return "Warning cleared on this phone, with any saved original. Nothing was sent.";
        }
        // The engine reports a handoff field only when it refused before it touched the record.
        if (value != null && Boolean.FALSE.equals(value.opt("handed_over"))) {
            return "Warning not cleared. Nothing was removed or sent. Review it again.";
        }
        return "Could not confirm that the warning was cleared. Nothing was sent. Check for an earlier attempt again.";
    }

    // ---- widgets ----

    private void say(String title, String words, String end, Runnable onEnd) {
        LinearLayout area = column();
        line(area, words);
        show(title, area, null, null, end, onEnd);
    }

    private AlertDialog show(String title, LinearLayout area, String go, Runnable back, String end, Runnable onEnd) {
        return show(title, area, go, back == null ? null : "Back", back, end, onEnd);
    }

    private AlertDialog show(String title, LinearLayout area, String go, String middle, Runnable back,
                             String end, Runnable onEnd) {
        // Reserve space for the native title and stacked footer. A long body
        // remains scrollable when the visible window or keyboard changes.
        ScrollView scroll = new ScrollView(owner) {
            private final Rect visible = new Rect();

            @Override protected void onMeasure(int widthSpec, int heightSpec) {
                getWindowVisibleDisplayFrame(visible);
                int available = visible.height();
                if (available <= 0) available = owner.getResources().getDisplayMetrics().heightPixels;
                int cap = Math.max(0, available * 55 / 100);
                if (MeasureSpec.getMode(heightSpec) != MeasureSpec.UNSPECIFIED)
                    cap = Math.min(cap, MeasureSpec.getSize(heightSpec));
                super.onMeasure(widthSpec, MeasureSpec.makeMeasureSpec(cap, MeasureSpec.AT_MOST));
            }
        };
        scroll.addView(area);
        AlertDialog next = new AlertDialog.Builder(owner).setTitle(title).setView(scroll)
                .setPositiveButton(go, null)
                .setNeutralButton(middle, (d, w) -> { if (d == dialog && back != null) back.run(); })
                .setNegativeButton(end, (d, w) -> { if (d == dialog) onEnd.run(); }).create();
        next.setOnCancelListener(d -> { if (d == dialog) onEnd.run(); });
        next.setCanceledOnTouchOutside(false);
        AlertDialog last = dialog;
        dialog = next;
        inputs = null;
        if (last != null) last.dismiss();
        next.show();
        return next;
    }

    private LinearLayout addresses() {
        LinearLayout area = column();
        line(area, "Recipient\n" + Ux.grouped(recipient) + "\n\nMailbox operator’s node\n" + Ux.grouped(node)
                + "\n\nYour address\n" + Ux.grouped(session.profile));
        return area;
    }

    private int dp(int x) { return Math.round(x * owner.getResources().getDisplayMetrics().density); }

    private LinearLayout column() {
        LinearLayout area = new LinearLayout(owner);
        area.setOrientation(LinearLayout.VERTICAL);
        area.setPadding(dp(19), dp(10), dp(19), dp(16));
        return area;
    }

    private TextView line(LinearLayout area, String words) {
        TextView shown = new TextView(owner);
        shown.setText(words);
        shown.setTextSize(15);
        shown.setPadding(0, dp(8), 0, dp(8));
        area.addView(shown);
        return shown;
    }

    private EditText field(LinearLayout area, String label, String value, boolean address) {
        EditText input = new EditText(owner);
        input.setId(View.generateViewId());
        line(area, label).setLabelFor(input.getId());
        // No saved view state, autofill or keyboard learning. No length filter: it could shorten a paste unseen.
        input.setSaveEnabled(false);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setInputType(InputType.TYPE_CLASS_TEXT | (address ? InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                : InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES));
        input.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        if (address) input.setTypeface(Typeface.MONOSPACE);
        input.setText(value);
        area.addView(input);
        return input;
    }

    private static void refuse(EditText input, String why) {
        input.setError(why);
        input.requestFocus();
    }

    private static int bytes(String value) { return value.getBytes(StandardCharsets.UTF_8).length; }
}
