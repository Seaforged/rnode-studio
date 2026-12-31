package org.seaforged.rnode.messenger;

import org.json.JSONObject;

/** Own one visible Private sender review. No state comes from the Direct editor. */
final class DepositAction implements MainActivity.SenderPanel, LeaveMessage.Delegate {
    private final MainActivity owner;
    private final MessengerHost host;
    private LeaveMessage panel;
    private long outcome = -1;

    private DepositAction(MainActivity owner, MessengerHost host) {
        this.owner = owner;
        this.host = host;
    }

    static MainActivity.SenderPanel open(MainActivity owner, MessengerHost host) {
        DepositAction action = new DepositAction(owner, host);
        action.panel = LeaveMessage.open(owner, action);
        return action.panel == null ? null : action;
    }

    @Override public boolean isOpen() { return panel.isOpen(); }
    @Override public void changed() { panel.changed(); }
    @Override public void close() { panel.close(); }

    @Override public LeaveMessage.Session session() {
        JSONObject state = host.state;
        // The serial worker cannot poll during a stamp. It checks the live
        // radio and route separately. Recheck the displayed link at each tap.
        if (host.listener != owner || owner.isFinishing() || !host.foreground || host.stopping
                || host.restartRequired || host.statusError != null || host.composing || state == null
                || !state.optBoolean("connected") || state.optBoolean("offline")
                || state.optBoolean("reconnecting") || host.wifiGone()) return null;
        return new LeaveMessage.Session(state.optString("address"), state.optLong("reconnects"));
    }

    private String start(String command, LeaveMessage.Approval approval, LeaveMessage.Session session,
                         String recipient, String node, String text, String marker, LeaveMessage.Reply reply) {
        return host.deposit(owner, session.generation, command, session.profile, recipient, node,
                text, marker, approval::allowed, approval.seconds(), value -> {
                    if ("leave".equals(command) && !LeaveMessage.unsent(value) && host.typedMessage != null) {
                        // Interrupted while this ran. A text that may have been submitted is not offered again.
                        host.typedMessage.values[2] = "";
                    }
                    if (!"inspect".equals(command) && !"review_retry".equals(command)) {
                        // If the dialog was closed while the worker finished,
                        // keep only its safe summary for the next foreground UI.
                        outcome = ++host.mailboxOutcome;
                        host.mailboxNote = "leave".equals(command) ? LeaveMessage.summary(value)
                                : "retry".equals(command) ? LeaveMessage.retried(value) : LeaveMessage.cleared(value);
                    }
                    reply.done(value);
                });
    }

    @Override public String inspect(LeaveMessage.Approval approval, LeaveMessage.Session session,
                                    String recipient, String node, LeaveMessage.Reply reply) {
        return start("inspect", approval, session, recipient, node, "", "", reply);
    }

    @Override public String leave(LeaveMessage.Approval approval, LeaveMessage.Session session,
                                  String recipient, String node, String text, LeaveMessage.Reply reply) {
        return start("leave", approval, session, recipient, node, text, "", reply);
    }

    @Override public String resolve(LeaveMessage.Approval approval, LeaveMessage.Session session,
                                    String recipient, String node, String marker, LeaveMessage.Reply reply) {
        return start("resolve", approval, session, recipient, node, "", marker, reply);
    }

    @Override public String reviewRetry(LeaveMessage.Approval approval, LeaveMessage.Session session,
                                       String recipient, String node, String marker, LeaveMessage.Reply reply) {
        return start("review_retry", approval, session, recipient, node, "", marker, reply);
    }

    @Override public String retry(LeaveMessage.Approval approval, LeaveMessage.Session session,
                                 String recipient, String node, String marker, LeaveMessage.Reply reply) {
        return start("retry", approval, session, recipient, node, "", marker, reply);
    }

    @Override public void keep(LeaveMessage.Session session, String[] values, String why) {
        host.typedMessage = new MessengerHost.Typed(session.profile, values, why);
    }

    @Override public MessengerHost.Typed kept() {
        MessengerHost.Typed kept = MessengerHost.Typed.of(host.typedMessage, session().profile);
        host.typedMessage = null;
        return kept;
    }

    @Override public void seen() {
        if (outcome >= 0) host.acknowledgeMailbox(owner, outcome);
    }
}
