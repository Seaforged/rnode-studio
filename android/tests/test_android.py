"""Offline host checks. No ADB, emulator, Bluetooth stack or real device is used."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ANDROID = HERE.parent
JAVA = ANDROID / "app/src/main/java/org/seaforged/rnode/messenger"


SHARED = ("BlePortTest", "UxTest", "MessengerHostTest", "SessionOwnershipTest", "WifiRouteTest",
          "LinkStatusTest", "WifiAccessTest", "MailboxTest", "DraftKeeperTest", "StaleStatusTest", "DraftCleanupTest",
          "MailboxFlowTest", "ExpiredSessionTest", "UnsavedHistoryTest", "PeerListTest", "DiscoveryTest")
# The Direct build: every suite that needs no background or mailbox opt-in, and the Direct refusals.
DIRECT = ("BlePortTest", "UxTest", "MessengerHostTest", "WifiRouteTest", "LinkStatusTest", "WifiAccessTest",
          "DraftKeeperTest", "StaleStatusTest", "DraftCleanupTest", "WordingTest", "DirectModeTest",
          "UnsavedHistoryTest", "PeerListTest", "DiscoveryTest")


class AndroidChecks(unittest.TestCase):
    def java(self, direct, suites, extra=None):
        """Compile the production classes for one build mode, as Gradle does, and run its suites."""
        source = [JAVA / "BlePort.java", JAVA / "Ux.java", JAVA / "MailboxText.java", JAVA / "MessengerHost.java",
                  JAVA / "SessionService.java", JAVA / "WifiRoute.java", JAVA / "WifiAccess.java",
                  JAVA / "DraftKeeper.java", JAVA / "PeerList.java"]
        source.extend(sorted((HERE / "java").rglob("*.java")))
        with tempfile.TemporaryDirectory() as temp:
            # Stands in for the class Gradle generates from -PstudioMode. javac folds the constant in.
            config = Path(temp) / "BuildConfig.java"
            config.write_text("package org.seaforged.rnode.messenger;\npublic final class BuildConfig {\n"
                              "    public static final boolean DIRECT = %s;\n}\n" % str(direct).lower())
            for name, code in (extra or {}).items():
                source.append(Path(temp) / name)
                source[-1].write_bytes(code.encode("utf-8"))
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", temp, str(config), *source],
                           check=True, timeout=90)
            for suite in suites:
                with self.subTest(suite=suite, direct=direct):
                    subprocess.run(["java", "-ea", "-cp", temp,
                                    "org.seaforged.rnode.messenger." + suite],
                                   check=True, timeout=90)

    def test_java_private(self):
        self.java(False, SHARED + ("WordingTest",))

    def test_java_direct(self):
        self.java(True, DIRECT)

    def test_recent_senders(self):
        # The Activity's own handlers, cut from its source and run with stand-in widgets. Not a device test.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")

        def cut(start, end):
            self.assertEqual(source.count(start), 1, start)
            return source[source.index(start):source.index(end, source.index(start))]
        code = (HERE / "handlers/RecentSenders.java.in").read_text(encoding="utf-8")
        for name, part in (("GUARD", cut("private static boolean showing(", "\n    /** True once")),
                           ("SENDERS", cut("private ArrayList<JSONObject> recentRows()", "    private void compose()")),
                           ("PAUSE", cut("if (senderDialog != null) senderDialog.dismiss();\n        senderDialog = null;",
                                         "        if (pickerDialog != null)"))):
            self.assertEqual(code.count("EXTRACTED_" + name), 1)
            code = code.replace("EXTRACTED_" + name, part.replace("android.content.DialogInterface", "DialogInterface"))
        for direct in (True, False):
            self.java(direct, ("RecentSenders",), {"RecentSenders.java": code})
        # An editor that is replaced takes its list and its question with it.
        left = cut("if (next != screen) {", "root.removeAllViews();")
        for field in ("senderDialog", "changeDialog"):
            self.assertIn("if (%s != null) %s.dismiss();" % (field, field), left)

    def test_discovered_peers(self):
        # The Discovered peers list and the route question: the Activity's own handlers over the real host, with
        # stand-in widgets and a scripted engine that returns synthetic contract snapshots. Not a device or radio test.
        code = self.fill("DiscoveredPeers.java.in", lambda cut: (
            ("GUARD", cut("    private static boolean showing(", "    /** True once, for a tap")),
            ("SENDERS", cut("    private ArrayList<JSONObject> recentRows()", "    private void compose()")),
            ("ACTION", cut("    private void addReconnectAction(", "    /** Resume a waiting retry on the one")),
            ("PEERS", cut("    /** Send lies under these too.", "    private void notices() {")),
            ("LEAVE", cut("        closePeers();\n        main.removeCallbacks(tick);", "        main.removeCallbacks(tick);")),
            ("PAUSE", cut("        if (senderDialog != null) senderDialog.dismiss();\n        senderDialog = null;",
                          "        if (pickerDialog != null)")),
            ("CHANGED", cut("        if (discover != null) refreshPeers(event);", "        if (halt != null) {")),
            ("STOP", cut("        if (app.stopping) closePeers();", "        if (senderPanel != null) {"))))
        code = code.replace("android.content.DialogInterface", "DialogInterface")
        for direct in (True, False):
            self.java(direct, ("DiscoveredPeers",), {"DiscoveredPeers.java": code})
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        host = (JAVA / "MessengerHost.java").read_text(encoding="utf-8")
        peers = source[source.index("    /** Send lies under these too."):source.index("    private void notices() {")]
        # An editor that is replaced takes the list, its switch and the route question with it.
        self.assertIn("closePeers();", source[source.index("if (next != screen) {"):source.index("root.removeAllViews();")])
        # One caller each, both behind a reviewed tap. No status, tick or row asks the engine for either.
        for call, sender in (("app.setDiscovery(", "private void switchListening("), ("app.requestRoute(", "private void requestRoute(")):
            self.assertEqual(source.count(call), 1, call)
            self.assertGreater(source.index(call), source.index(sender))
        for call in ('dispatch("set_discovery"', 'dispatch("request_peer_path"'):
            self.assertEqual(host.count(call), 1, call)
        self.assertEqual(source.count("openPeers()"), 2)
        self.assertEqual(source.count("confirmRoute()"), 2)
        # Choosing an address or looking up its route never submits, announces or retries, and stores no contact.
        for word in ("submitDraft(", "app.send(", "app.announce(", "resend", "Python", "callAttr", "SharedPreferences", "File"):
            self.assertNotIn(word, peers, word)
            self.assertNotIn(word, (JAVA / "PeerList.java").read_text(encoding="utf-8"), word)

    def test_mailbox_recipient(self):
        # The Private mailbox panel, cut from the Activity and run with stand-in widgets. Not a device test.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        code = (HERE / "handlers/MailboxRecipient.java.in").read_text(encoding="utf-8")
        for name, start, end in (
                ("PANEL", "    private final class MailboxPanel {", "    private void showRadioDetails()"),
                ("CHANGED", "        if (mailboxPanel != null) {\n            if (!mailboxPanel.current())",
                 "        if (!BuildConfig.DIRECT && mailboxPanel == null")):
            self.assertEqual((source.count(start), code.count("EXTRACTED_" + name)), (1, 1), name)
            part = source[source.index(start):source.index(end, source.index(start))]
            code = code.replace("EXTRACTED_" + name, part.replace("MainActivity.this", "MailboxRecipient.this")
                                .replace("android.content.DialogInterface", "DialogInterface"))
        # What onPause does to an open panel.
        away = re.findall(r"if \(mailboxPanel != null\) mailboxPanel\.(\w+\(.*?\);)", source)
        self.assertEqual((len(away), code.count("EXTRACTED_AWAY")), (1, 1))
        self.java(False, ("MailboxRecipient",), {"MailboxRecipient.java": code.replace("EXTRACTED_AWAY", away[0])})

    def test_leave_message(self):
        # The Private sender component, whole. Only its android widget imports give way to stand-ins. Not a device test.
        source = (ANDROID / "app/src/privateMode/java/org/seaforged/rnode/messenger/LeaveMessage.java").read_text(
            encoding="utf-8")
        source = re.sub(r"(?m)^import android\.(?!os\.).*\n", "", source)
        files = {"LeaveMessage.java": source,
                 "LeaveMessageTest.java": (HERE / "handlers/LeaveMessageTest.java.in").read_text(encoding="utf-8")}
        # The same component behind its real adapter and the real host, around leaving and returning.
        files["DepositAction.java"] = (ANDROID / "app/src/privateMode/java/org/seaforged/rnode/messenger/"
                                       "DepositAction.java").read_text(encoding="utf-8")
        files["DepositFlow.java"] = (HERE / "handlers/DepositFlow.java.in").read_text(encoding="utf-8")
        self.java(False, ("LeaveMessageTest", "DepositFlow"), files)

    def test_activity_source(self):
        # The Activity never runs on the host, so this reads its source. A dialog shown without being kept
        # cannot be dismissed on pause or stop: it outlives a rotation and a visit to Android settings.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        # The stamp wait: lit while working, and its last line spoken, on the preparation screen only.
        wait = source[source.index("if (screen == 3) {"):source.index("// The past, kept apart")]
        self.assertIn('boolean working = app.statusError == null && !app.stopping && Ux.stampWorking(s.optString("stamp"));', wait)
        # The hold itself is the host's rule, tested in LinkStatusTest. It is re-read on every tick and dropped on pause.
        self.assertIn("stamp.setKeepScreenOn(app.stampHold());", wait)
        self.assertIn("working && !silent ? View.ACCESSIBILITY_LIVE_REGION_NONE", wait)
        # A count with no status behind it is replaced, never shown as progress. The rule is the host's.
        self.assertIn("boolean silent = app.stampSilent(resumedAt);", wait)
        self.assertLess(wait.index('if (app.statusError != null) note = "Stamp status unavailable.";'),
                        wait.index("else if (silent) note = Ux.STAMP_SILENT;"))
        self.assertIn("resumedAt = android.os.SystemClock.elapsedRealtime();",
                      source[source.index("protected void onResume()"):source.index("protected void onPause()")])
        self.assertEqual(source.count("setKeepScreenOn("), 4)
        # The mailbox hold is the host's rule, tested in MailboxFlowTest. Re-read on every event and dropped on pause.
        self.assertIn("root.setKeepScreenOn(app.mailboxHold());", source)
        self.assertIn("root.setKeepScreenOn(false);", source[source.index("protected void onPause()"):source.index("protected void onSaveInstanceState(")])
        self.assertIn("if (screen == 3 || waitingSince >= 0 || shownCurrent != app.linkCurrent()) changed(\"link\");", source)
        self.assertIn("if (stamp != null) stamp.setKeepScreenOn(false);",
                      source[source.index("protected void onPause()"):source.index("super.onPause()")])
        self.assertEqual(re.findall(r"(?m)^\s*new AlertDialog\.Builder\(.*$", source), [])
        self.assertIn('showDraftDialog(new AlertDialog.Builder(this).setTitle("You have a draft")', source)
        editor = source[source.index("private void showEditor("):source.index("private ArrayList<JSONObject> recentRows(")]
        self.assertIn("if (taken(d)) showEditor(app.recipient)", editor)
        self.assertLess(editor.index("if (!taken(d)"), editor.index('app.draft=""'))
        # An inbox row opens the editor only for the message the finger came down on.
        inbox = source[source.index("private void inbox()"):source.index("private void jumpToEnd()")]
        self.assertIn("list.getPositionForView(v) == pos) v.performClick();", inbox)
        cards = source[source.index("private final class InboxAdapter"):source.index("private static String when(")]
        self.assertIn('String messageId = m.optString("id");', cards)
        self.assertIn('String peer = m.optString("peer");', cards)
        self.assertIn("if (this == adapter && parent == list)", cards)
        tap = cards[cards.index("card.setOnClickListener"):cards.index("card.setFocusable(false);")]
        self.assertIn("v.getParent() != list || !v.isAttachedToWindow()", tap)
        self.assertIn("list.getPositionForView(v) != position || current == null", tap)
        self.assertLess(tap.index('!Ux.sameRow(messageId, peer, current.optString("id"), current.optString("peer"))'),
                        tap.index("showEditor(peer);"))
        self.assertNotIn("uptimeMillis()", tap)
        self.assertEqual(source.count("showEditor(adapter.getItem("), 0)
        pause = source[source.index("protected void onPause()"):source.index("super.onPause()")]
        self.assertIn("pickerDialog = null;", pause)
        picker = source[source.index("private void picker()"):source.index("app.paired = devices.get(which);")]
        self.assertIn("!showing(dialog, pickerDialog) || app.listener != this || isFinishing()", picker)
        self.assertIn("pickerDialog = null;", picker)
        # A notice that Bluetooth or Nearby devices is off goes once the paired boards can be listed again.
        self.assertLess(picker.index("if (devices.isEmpty()) {"), picker.index('corrected("ble");'))
        self.assertLess(picker.index('corrected("ble");'), picker.index("pickerDialog = new AlertDialog.Builder(this)"))
        stop = source[source.index("protected void onStop()"):source.index("super.onStop()")]
        pause = source[source.index("protected void onPause()"):source.index("super.onPause()")]
        for field in ("senderDialog", "changeDialog"):
            self.assertIn("%s = new AlertDialog.Builder(this)" % field, source)
            self.assertIn("if (%s != null) %s.dismiss();" % (field, field), pause)
            self.assertIn("%s = null;" % field, pause)
        for field in ("checklistDialog", "pickerDialog", "noticesDialog"):
            self.assertIn("%s = new AlertDialog.Builder(this)" % field, source)
            self.assertIn("if (%s != null) %s.dismiss();" % (field, field), stop)
        # The Bluetooth start dialog names the selected board, as the Wi-Fi one names the connection.
        consent = source[source.index("private void chooseReconnect("):source.index("private void approveWifi()")]
        self.assertIn('String network = ble ? "This starts the radio on " + app.pairedLabel + ".\\n\\n"\n', consent)
        self.assertIn('String message = network + "Start the radio once', consent)

    def test_process_end(self):
        # Source guard only. Whether Android ends the process and restores the Activity needs a phone.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        create = source[source.index("protected void onCreate("):source.index("protected void onResume()")]
        save = source[source.index("protected void onSaveInstanceState("):source.index("public void onBackPressed()")]
        self.assertRegex(create, r'if \(b != null && b\.getBoolean\("session"\)\)\s+app\.closedEarly\('
                                 r'b\.getBoolean\("radio"\), b\.getBoolean\("draft"\), b\.getBoolean\("sent"\),\s+'
                                 r'b\.getBoolean\("starting"\), b\.getBoolean\("stopped"\), b\.getBoolean\("storage"\)\);')
        # A new task has no Bundle. The mark is read then too, and only an explicit close removes it.
        self.assertLess(create.index("app.closedEarly("), create.index("app.restoreRisk();"))
        self.assertEqual(source.count("app.closed();"), 1)
        self.assertRegex(source, r"private void exitProcess\(\) \{\s+app\.closed\(\);\s+finishAndRemoveTask\(\);")
        self.assertLess(save.index('state.putBoolean("session", true);'), save.index("if (screen == SAVED"))
        self.assertIn("boolean[] open = app.openSession();", save)
        # Flags only. No message, address or board is written to the saved state.
        self.assertNotRegex(save, r"put(?:String|CharSequence|Serializable|Parcelable)")
        form = source[source.index("private void setup()"):source.index("private void chooseReconnect(")]
        self.assertIn("else if (app.error != null) reveal(error);", form)
        # The engine's own words for a failed start that left no radio on. New words there fall back to the warning.
        engine = (ANDROID / "app/src/main/python/radio_runtime.py").read_text(encoding="utf-8")
        wording = (JAVA / "Ux.java").read_text(encoding="utf-8")
        for words in ("No radio settings were sent.", "No radio start command was sent.", "Radio standby confirmed."):
            self.assertIn('result["error"] += " %s"' % words, engine)
            self.assertIn('failure.endsWith(" %s")' % words, wording)
        self.assertIn('UserError("Radio already active. ', engine)
        # The engine's words for history that was not saved or verified. New words there would lose the warning.
        history = (ANDROID.parent / "messenger/messenger.py").read_text(encoding="utf-8")
        for words in ("Stopped with unsaved history.", "Stopped with unverified history.", "Cannot save history.",
                      "History could not be verified."):
            # Storage failures also use structured status and shutdown replies.
            # test_delivery_edges.py checks the actual returned fields and text.
            self.assertIn('"%s ' % words, history)
            self.assertIn('problem.startsWith("%s")' % words, wording)
        reading = source[source.index("private void savedMessages()"):source.index("private final class SavedList")]
        self.assertLess(reading.index("if (app.savedIncomplete()) {"), reading.index("if (app.saved.length() == 0) {"))

    def test_process_end_flow(self):
        # The Activity's own save and restore statements around the real host. Android's part is simulated.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        start = source.index("super.onSaveInstanceState(state);") + len("super.onSaveInstanceState(state);")
        save = source[start:source.index("if (screen == SAVED", start)]
        restore = re.search(r'if \(b != null && b\.getBoolean\("session"\)\).*?;(?:\s+app\.restoreRisk\(\);)?', source, re.S).group()
        close = source[source.index("private void exitProcess() {"):]
        close = close[close.index("{") + 1:close.index("finishAndRemoveTask();")]
        code = (HERE / "handlers/ProcessEnd.java.in").read_text(encoding="utf-8")
        code = code.replace("SAVE_STATEMENTS", save).replace("RESTORE_STATEMENT", restore).replace("EXIT_STATEMENTS", close)
        self.java(True, ("ProcessEnd",), {"ProcessEnd.java": code})

    def test_unsaved_rows(self):
        # Source guard only. The rules are the host's, run in UnsavedHistoryTest. How a card looks needs a phone.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        self.assertIn("app.statusError != null ? app.statusIssue() : app.error;", source)
        listing = source[source.index("private void refreshList()"):source.index("private static int position(")]
        self.assertIn("JSONArray rows=app.inboxRows();", listing)
        # The same rows are drawn again when their mark has to go.
        self.assertIn('String key=app.marks+" "+rows;', listing)
        card = source[source.index("private final class InboxAdapter"):source.index("private static String when(")]
        self.assertIn("String mark = app.mark(m);", card)
        self.assertIn("Ux.rowStatus(state,mark)", card)
        stop = source[source.index("private void confirmStop()"):source.index("private boolean keepDraft(")]
        self.assertIn("app.stopHistory()", stop)
        # Recent senders and every send rule stay on the last accepted status.
        senders = source[source.index("private ArrayList<JSONObject> recentRows()"):source.index("private void openSenders()")]
        self.assertIn('app.state.optJSONArray("messages")', senders)

    def test_start_interrupted(self):
        # The Activity's own pause and stop statements around the real host and port. Android's part is simulated.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        pause = source[source.index("protected void onPause()"):source.index("super.onPause()")]
        pause = pause[pause.index("if (app.listener == this) {"):pause.index("if (reconnectDialog != null)")]
        stop = source[source.index("protected void onStop()"):source.index("super.onStop()")]
        stop = stop[stop.index("if (permit != null) permit.setChecked(false);"):]
        code = (HERE / "handlers/StartInterrupted.java.in").read_text(encoding="utf-8")
        code = code.replace("PAUSE_STATEMENTS", pause).replace("STOP_STATEMENTS", stop)
        self.java(True, ("StartInterrupted",), {"StartInterrupted.java": code})

    def test_recovery_reveal(self):
        # Exercise the real positioning callback against measured and synthetic viewports.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        form = source[source.index("private void setup()"):source.index("private void chooseReconnect(")]
        self.assertRegex(form, r"if \(app\.setupIssue != null\)[^}]*reveal\(error\);\s*}"
                               r" else if \(app\.hasClosureNotice\(\)\) revealClosure\(form\);\s*"
                               r"else if \(app\.error != null\) reveal\(error\);")
        # A start that ends on the same form has its reason brought into view, once.
        self.assertRegex(source, r"if \(!built && !app\.busy && app\.error != null && app\.error != noticed\)\s+"
                                 r"placeNotice\(\(LinearLayout\) error\.getParent\(\), false\);\s+}?\s*"
                                 r"noticed = app\.busy \? null : app\.error;")
        start = source.index("private boolean closurePlaced;")
        callback = source[start:source.index("private void setup()", start)].replace("MainActivity.this", "RecoveryReveal.this")
        code = (HERE / "handlers/RecoveryReveal.java.in").read_text(encoding="utf-8")
        self.java(True, ("RecoveryReveal",), {"RecoveryReveal.java": code.replace("EXTRACTED_CALLBACK", callback)})

    def fill(self, template, parts):
        """Put the Activity's own statements, each from a start up to an end, into a test template."""
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")

        def cut(start, end):
            self.assertEqual(source.count(start), 1, start)
            return source[source.index(start):source.index(end, source.index(start))]
        code = (HERE / "handlers" / template).read_text(encoding="utf-8")
        for name, part in parts(cut):
            self.assertEqual(code.count("EXTRACTED_" + name + "\n"), 1, name)
            code = code.replace("EXTRACTED_" + name + "\n", part + "\n")
        return code

    def short_screen(self):
        code = self.fill("ShortScreen.java.in", lambda cut: (("ERROR", cut("    private void addError(", "    private int dp(")),
                           ("SCROLL", cut("    private class WarningScroll", "    private void addError(")),
                           ("FOOT", cut("        boolean beside = lowScreen();", "        if (editorPosition != null)")),
                           ("SWAP", cut("        if (halt != null) {", "        if (reconnect != null) {")),
                           ("HEADER", cut("        // Leave the messages and Stop control", "        list = new InboxList();")),
                           ("HEAD", cut("        LinearLayout head=column();", "        // The Direct build has neither"))))
        return code.replace("MainActivity.this", "ShortScreen.this")

    def test_short_screen(self):
        # The Activity's own layout and Send statements with stand-in widgets, fitted to S20 bounds. Not a device test.
        self.java(True, ("ShortScreen",), {"ShortScreen.java": self.short_screen()})

    def saved_edge(self):
        # The Saved messages page, list and cards with a stand-in ListView. It measures lines and draws no letters.
        code = self.fill("SavedEdge.java.in", lambda cut: (
            ("PAGE", cut("    private void savedMessages() {", "    /** A change of font and orientation")),
            ("LIST", cut("    private final class SavedList", "    private void inbox()")),
            ("CARD", cut("            card.setPadding(dp(14),dp(11),dp(14),dp(12));", "        }\n    }\n\n    private static String when(")),
            ("SAVE", cut("        if (screen == SAVED && history != null && history.readingOlder()) {",
                         "        if (screen != 2 || !app.composing"))))
        for owner in ("android.view.ViewTreeObserver", "android.widget.AbsListView"):
            code = code.replace(owner, owner.split(".")[-1])
        code = code.replace("MainActivity.this", "SavedEdge.this")
        return {"ShortScreen.java": self.short_screen(), "SavedEdge.java": code}

    def test_saved_edge(self):
        self.java(True, ("SavedEdge",), self.saved_edge())

    def test_attended_recovery(self):
        # Leaving, returning and fast taps around an unconfirmed message. The Activity's own statements over the real host.
        code = self.fill("AttendedRecovery.java.in", lambda cut: (
            ("RESUME", cut("        app.listener = this;\n", "    }\n\n    @Override protected void onPause()")),
            ("PAUSE", cut("        main.removeCallbacks(tick);", "        super.onPause();")),
            ("CLOSE", cut("        String announceIssue = app.unavailable(true);", "        if (app.stopping && !app.busy) {")),
            ("LINK", cut("        boolean reconnecting = app.mode != MessengerHost.TCP", "        if (lost) {\n            String steps;")),
            ("UNSENT", cut("        if (sendDialog != null && (screen != 2", "        if (sendIssue != null && !lost")),
            ("SWAP", cut("        if (halt != null) {", "        if (reconnect != null) {")),
            ("LIST", cut("        list = new InboxList();", "        rendered=null;")),
            ("BAR", cut("        latest = button(", "    /** ListView can move the last card").rstrip()[:-1]),
            ("SEND", cut("        // Stop replaces the unavailable Send action", "        LinearLayout.LayoutParams place = beside")),
            ("SAVE", cut("        Bundle pos = new Bundle();", "    @Override public void onBackPressed()").rstrip()[:-1]),
            ("WIFI", cut("    private void approveWifi() {", "    private void picker()")),
            ("ACTION", cut("    private void addReconnectAction(", "    /** Resume a waiting retry on the one")),
            ("VIEWPORT", cut("    private final class InboxList", "    private void keepRunning(boolean on)")),
            ("GUARD", cut("    private static boolean showing(", "    /** True once, for a tap")),
            ("DIALOG", cut("    private void showDraftDialog(AlertDialog.Builder ask", "    /**\n     * True for a tap in the dialog")
                + cut("    private boolean taken(", "    private void confirmStop()")
                + cut("    private void confirmStop()", "    /** One manual choice for a draft kept")),
            ("VIEWS", cut("    private void showInbox() {", "    /** Work from the current verified")),
            ("SUBMIT", cut("    private void submitDraft(String peer, String draft) {", "    private void restoreEditor(")),
            ("RESTORE", cut("    private void restoreEditor(", "    private void refreshList()")),
            ("CARDS", cut("    private void refreshList() {", "    private static String when("))))
        for name in ("android.content.DialogInterface", "android.view.ViewTreeObserver", "android.os.SystemClock"):
            code = code.replace(name, name.split(".")[-1])
        code = code.replace("import SystemClock;", "import android.os.SystemClock;").replace("MainActivity.this", "AttendedRecovery.this")
        saved = self.saved_edge()
        for direct in (True, False):
            self.java(direct, ("AttendedRecovery",), dict(saved, **{"AttendedRecovery.java": code}))

    def test_stale_taps(self):
        # Source guard only. Cancel closes a dialog at once and its field is cleared later, so a tap queued
        # behind Cancel passes a check of the field alone. Whether Android queues one needs a device.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        guard = source[source.index("private static boolean showing("):source.index("private boolean taken(")]
        self.assertIn("return tapped == open && open.isShowing();", guard)
        # Every draft choice goes through taken(): Keep, Discard, Stop, Resume, Remove and Back to inbox.
        taken = source[source.index("private boolean taken("):source.index("private void confirmStop()")]
        self.assertLess(taken.index("if (!showing(dialog, draftDialog) || app.listener != this || isFinishing()) return false;"),
                        taken.index("draftDialog = null;"))
        self.assertNotRegex(source, r"\w+ != draftDialog")
        for field, act, start, end in (
                ("announceDialog", "app.announce()", "private void confirmAnnounce()", "private final class MailboxPanel"),
                ("sendDialog", "submitDraft(peer, draft);", "private void confirmDraftSend(", "private void restoreEditor("),
                ("changeDialog", "fillSender(peer);", "changeDialog = new AlertDialog.Builder(this)", "private void fillSender("),
                ("pickerDialog", "app.paired = devices.get(which);", "pickerDialog = new AlertDialog.Builder(this)",
                 "public void onRequestPermissionsResult(")):
            with self.subTest(dialog=field):
                handler = source[source.index(start):source.index(end)]
                self.assertRegex(handler, r"showing\(\w+, %s\)" % field)
                self.assertLess(handler.index(", %s)" % field), handler.index(act))
                self.assertEqual(handler.count(act), 1)
                # The field alone no longer admits a tap anywhere.
                self.assertNotRegex(source, r"\w+ != %s\b" % field)
        # The editor's retry question: one reviewed ID, closed by any change, and never followed by a silent new send.
        retry = source[source.index("private void reviewRetry("):source.index("private void confirmDraftSend(")]
        self.assertLess(retry.index("showing(question, sendDialog)"), retry.index("!offer.current(app)"))
        self.assertLess(retry.index("!offer.current(app)"), retry.index("submitDraft(peer, draft, target);"))
        self.assertLess(retry.index("draftRetry = offer;"), retry.index("sendDialog = question;"))
        self.assertIn("String retry = app.reviewRetry(peer, app.draft);", source)
        self.assertNotIn("String retry = app.retryTarget(", source)
        asked = source[source.index("private void confirmDraftSend("):source.index("private void restoreEditor(")]
        self.assertLess(asked.index("draftRetry = null;"), asked.index("sendDialog = new"))
        self.assertRegex(source, r"if \(sendDialog != null && draftRetry != null && !draftRetry\.current\(app\)\) \{\s+sendDialog\.dismiss\(\);")
        rows = source[source.index("private void refreshSenders("):source.index("private void compose(")]
        self.assertLess(rows.index("AlertDialog source = senderDialog;"),
                        rows.index("if (v.getParent() == senderList) selectSender(source, peer);"))
        self.assertLess(rows.index("if (!showing(source, senderDialog) || !canChooseSender()) return;"),
                        rows.index("source.dismiss();"))
        self.assertIn("app.listener == this && app.foreground && !isFinishing() && screen == 2", rows)
        for guard in ("draft.equals(app.draft)", "entered.equals(app.recipient)",
                      "TextUtils.equals(previous, app.draftRecipient.original())"):
            self.assertLess(rows.index(guard), rows.rindex("fillSender(peer);"))
        self.assertLess(rows.index("if (!canChooseSender()) return;"), rows.index("recipient.setText(peer);"))
        # The three scrolled dialogs check the same thing in their own handlers.
        for text in ("!reconnectDialog.isShowing()", "question != wifiDialog || !question.isShowing()",
                     "question != backgroundDialog || !question.isShowing()"):
            self.assertIn(text, source)

    def test_background_dialog(self):
        # Source guard only, for a consent the Private build alone shows.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        ask = source[source.index("private void chooseBackgroundRetry()"):source.index("backgroundDialog = question;")]
        self.assertNotRegex(ask, r"\.set(?:Positive|Negative|Neutral)Button\(")
        self.assertIn('LinearLayout content = reviewed(ask, "Reconnect while away?",', ask)
        self.assertLess(ask.index('addQuestionButton(content, "Cancel", v -> question.cancel());'),
                        ask.index('addReconnectAction(content, "Allow background retries", v -> {'))
        self.assertLess(ask.index("question != backgroundDialog || !question.isShowing() || app.listener != this || isFinishing()"),
                        ask.index("app.enableBackgroundRetry()"))
        self.assertEqual(ask.count("app.enableBackgroundRetry()"), 1)

    def test_reconnect_dialog(self):
        # Source guard only. Measure the actual hit areas in both orientations on Android.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        consent = source[source.index("private void chooseReconnect("):source.index("private void approveWifi()")]
        self.assertNotRegex(consent, r"\.set(?:Positive|Negative|Neutral)Button\(")
        for token in ("ScrollView review = new ScrollView(this)", "LinearLayout content = column()",
                      "add(content, title,", "add(content, text(message,", "review.addView(content,",
                      ".setView(review)", "action.setSingleLine(false)", "action.setEllipsize(null)",
                      "action.setMinimumHeight(dp(48))", "add(content, action,"):
            self.assertIn(token, consent)
        self.assertIn('addQuestionButton(content, "Cancel", v -> question.cancel());', consent)
        self.assertEqual(consent.count("start.onClick("), 2)
        for label, choice in (("Connect once", "NEGATIVE"), ("Allow reconnect", "POSITIVE")):
            self.assertRegex(consent, r'addReconnectAction\(content, "' + label + r'", v -> \{\s*'
                             r'start\.onClick\(question, AlertDialog\.BUTTON_' + choice + r'\);\s*question\.dismiss\(\);')
        self.assertEqual(consent.count("app.startRadio("), 1)
        self.assertIn("which == AlertDialog.BUTTON_POSITIVE", consent)
        self.assertLess(consent.index("!reconnectDialog.isShowing()"), consent.index("app.approveShownWifi(route)"))
        self.assertLess(consent.index("app.approveShownWifi(route)"), consent.index("app.startRadio("))
        self.assertNotIn("app.approveWifi(", source)

    def test_wifi_resume_dialog(self):
        # Source guard only. The dialog itself, its scrolling and its hit areas need a device.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        ask = source[source.index("private void approveWifi()"):source.index("private LinearLayout reviewed(")]
        body = source[source.index("private LinearLayout reviewed("):source.index("private void picker()")]
        self.assertNotRegex(ask, r"\.set(?:Positive|Negative|Neutral)Button\(")
        for token in ("ScrollView review = new ScrollView(this)", "LinearLayout content = column()",
                      "add(content, title, 0);", "add(content, text(message, 16, INK, false), 12);",
                      "review.addView(content,", "ask.setView(review);", "return content;"):
            self.assertIn(token, body)
        # The connection is the first thing in the text, and Cancel the first action.
        self.assertIn('reviewed(ask, "Use this Wi-Fi network?", offer.label\n', ask)
        self.assertLess(ask.index('addQuestionButton(content, "Cancel", v -> question.cancel());'),
                        ask.index('addReconnectAction(content, "Approve", v -> {'))
        self.assertLess(ask.index("question != wifiDialog || !question.isShowing() || app.listener != this || isFinishing()"),
                        ask.index("String refused = WifiRoute.stale(offer, app.wifiResume());"))
        # The text of the dialog is checked against Android again at the tap, before the host is asked.
        self.assertLess(ask.index("String refused = WifiRoute.stale(offer, app.wifiResume());"),
                        ask.index("if (refused == null) refused = app.approveShownWifi(offer);"))
        self.assertEqual(ask.count("app.approveShownWifi("), 1)
        # A refusal that passes with the next status leaves the dialog for another tap. Every other answer closes it.
        self.assertRegex(ask, r"if \(refused == null\) refused = app\.approveShownWifi\(offer\);\s*(?://[^\n]*\s*)*"
                              r"if \(MessengerHost\.WIFI_WAIT\.equals\(refused\)\) \{ toast\(refused\); return; \}\s*"
                              r"wifiDialog = null;\s*question\.dismiss\(\);\s*if \(refused != null\) toast\(refused\);")
        self.assertEqual(ask.count("question.dismiss();"), 1)
        self.assertLess(ask.index("wifiShown = offer;"), ask.index("question.show();"))
        # An open approval goes when it no longer shows what Android reports, and says why each time.
        # WifiRouteTest has the rule and its reasons.
        closing = source[source.index("String stale = wifiDialog == null ? null : WifiRoute.stale(wifiShown, resume);"):
                         source.index("if (lost) {")]
        self.assertRegex(closing, r"if \(stale != null\) \{\s*wifiDialog\.dismiss\(\);\s*wifiDialog = null;\s*toast\(stale\);\s*\}")
        self.assertNotIn("resume.names(wifiShown)", source)
        self.assertRegex(source[source.index("protected void onPause()"):source.index("super.onPause()")],
                         r"if \(wifiDialog != null\) \{\s*wifiDialog\.dismiss\(\);\s*wifiDialog = null;")

    def test_boot(self):
        # RNS is a process singleton and redirects stdout on shutdown. Run the
        # test in a clean process and check an explicit success marker.
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([sys.executable, "-IB", str(HERE / "boot_check.py"), temp],
                           check=True, timeout=60)
            self.assertEqual((Path(temp) / "result").read_text(), "ok")

    def test_stop_choices(self):
        # The Stop question's own statements over the real host and draft store. Dialogs are stand-ins.
        code = self.fill("StopChoices.java.in", lambda cut: (
            ("ASKED", cut("        if (stopReview != null && !stopReview.current(app)) {\n            closeDraftDialog();\n            toast(\"Message history", "        if (app.stopping && !app.busy) {")),
            ("REVIEWED", cut("    private LinearLayout reviewed(", "    private void picker()")),
            ("ACTION", cut("    private void addReconnectAction(", "    /** Resume a waiting retry on the one")),
            ("DIALOG", cut("    private void showDraftDialog(AlertDialog.Builder ask", "    /** One manual choice for a draft kept"))))
        code = code.replace("android.content.DialogInterface", "DialogInterface")
        self.java(True, ("StopChoices",), {"ShortScreen.java": self.short_screen(), "StopChoices.java": code})

    def test_stop_draft_dialog(self):
        # Cancel must stay outside the scroll view. Long actions still follow the warning.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        stop = source[source.index("private void confirmStop()"):source.index("private boolean keepDraft(")]
        plain, draft = stop.split("LinearLayout content = reviewed(ask, title, message);")
        self.assertIn('.setNegativeButton("Cancel",null)', plain)
        self.assertIn('if (taken(d) && read(shownAt, "Nothing was stopped.")) app.stop(described, () -> true);', plain)
        self.assertEqual(re.findall(r"\.set(Positive|Negative|Neutral)Button\(", draft), ["Negative"])
        self.assertIn('AlertDialog question = ask.setNegativeButton("Cancel", null).create();', draft)
        self.assertNotIn('addQuestionButton(content, "Cancel"', draft)
        self.assertLess(draft.index('addReconnectAction(content, "Keep draft and stop"'),
                        draft.index('addReconnectAction(content, "Discard draft and stop"'))
        self.assertIn('if (consent != null) addReconnectAction(content, "Keep draft and stop", v -> {', stop)
        for act in ("app.stop(described, () -> keepDraft(consent));", "app.stop(described, () -> true);\n        });"):
            self.assertRegex(stop, r"if \(!taken\(question\)\) return;\s*question\.dismiss\(\);\s*" + re.escape(act))
        self.assertEqual(stop.count("taken("), 3)
        self.assertIn("showDraftDialog(question, consent);", stop)
        shown = source[source.index("private void showDraftDialog(AlertDialog open,"):source.index("private void closeDraftDialog()")]
        self.assertLess(shown.index("draftDialog = open;"), shown.index("open.show();"))
        self.assertIn("if (d == draftDialog) { draftDialog = null; asked = null; stopReview = null; }", shown)
        self.assertIn("stopReview = described;", stop)
        self.assertIn("if (stopReview != null && !stopReview.current(app))", source)
        take = source[source.index("private boolean taken("):source.index("private void confirmStop()")]
        self.assertLess(take.index("!stopReview.current(app)"), take.index("draftDialog = null;"))
        # Destructive or sending answers that open under a finger ignore the second tap of a double tap.
        for note in ("Nothing was stopped.", "Announce not requested.", "Your draft is kept.", "The recipient is unchanged."):
            self.assertEqual(source.count('read(shownAt, "%s")' % note), 1, note)

    def test_kept_draft_scrolls_with_actions(self):
        # Source guard for Samsung landscape. Reachability needs the physical layout check.
        source = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
        kept = source[source.index("private void keptDraft()"):source.index("private void showInbox()")]
        order = [kept.index(part) for part in (
            'reviewed(ask, "Kept draft", Ux.keptDraft(offer.kind, offer.why))',
            'addQuestionButton(content, "Close", v -> question.cancel());',
            'if (ready) addReconnectAction(content, "Resume", v -> {',
            'drafts.resume(app, offer)',
            'addReconnectAction(content, ready ? "Discard kept draft" : "Remove kept draft"',
            'drafts.discard(app, offer)',
            'showDraftDialog(question, offer);')]
        self.assertEqual(order, sorted(order))
        for start, end in ((2, 3), (4, 5)):
            self.assertRegex(kept[order[start]:order[end]],
                             r"if \(!taken\(question\)\) return;\s*question\.dismiss\(\);")
        self.assertNotIn("app.send(", kept)

    def test_wifi_route(self):
        # Real KISS probes over loopback sockets, routed by a fake phone. No outside network.
        subprocess.run([sys.executable, "-IB", str(HERE / "route_check.py")], check=True, timeout=120)

    def test_offline_preparation(self):
        with tempfile.TemporaryDirectory() as temp:
            for stage in ("first", "cached", "cancel", "failed-start", "unsaved"):
                subprocess.run([sys.executable, "-IB", str(HERE / "prepare_check.py"), temp, stage],
                               check=True, timeout=40)
                self.assertEqual((Path(temp) / stage).read_text(), "ok")


if __name__ == "__main__":
    unittest.main()
